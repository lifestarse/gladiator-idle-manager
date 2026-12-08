# Build: 15
"""GameEngine _PersistenceWriteMixin — save-to-disk + async save worker."""
import shutil
import threading

from game.engine._shared import *  # noqa: F401,F403
from game.engine._shared import _m, _log, _ach_module, _SAVE_MIGRATIONS, CURRENT_SAVE_VERSION


class _PersistenceWriteMixin:
    def _write_save_to_disk(self, data, generation=None):
        """Serialize `data` and atomically replace the save file. I/O only;
        may be called from a background thread via save_async().

        Durability contract:
          * The primary file NEVER disappears. The backup is a COPY of the
            primary — earlier builds MOVED it (os.replace primary→.bak)
            before the final publish, leaving a kill-window with no primary
            on disk; load() then reported a fresh install and the player
            lost everything (persistencerecovery.py now also covers saves
            stranded by old builds).
          * The tmp file is flushed + fsync'd before the atomic os.replace,
            so a power cut cannot publish an empty/truncated primary.
          * A failed .bak copy is non-fatal (Windows lock contention): we
            lose one rotation cycle's backup, never the save itself.
          * os.replace (not os.rename) for the final step: on Windows
            os.rename raises WinError 183 when the target exists.
          * One writer at a time (_save_write_lock): synchronous save() on
            the main thread, save() from the script worker and the
            save_async worker all share the single ".tmp" path. Two
            interleaved writers used to truncate/write that file from
            offset 0 each, publish a mixed JSON as the primary and then
            copy the broken primary over the good ".bak".
          * Never older over newer: `generation` (from _snapshot_for_write)
            orders snapshots by build time. The save worker can pick up a
            snapshot, then wait on _save_write_lock while the main thread
            writes a newer one; that stale write is skipped. None (direct
            callers with a hand-built dict) always writes.
        """
        save_path = self.SAVE_PATH
        tmp_path = save_path + ".tmp"
        with self._save_write_lock:
            if (generation is not None
                    and generation < self._save_written_generation):
                _log.debug("[ENGINE] skip stale save snapshot #%d (disk has #%d)",
                           generation, self._save_written_generation)
                return
            # encoding='utf-8' for symmetry with the read side (see
            # persistencerecovery.try_read_save for why that side needs it).
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(data, f)
                f.flush()
                os.fsync(f.fileno())
            if os.path.exists(save_path):
                backup_path = save_path + ".bak"
                try:
                    shutil.copyfile(save_path, backup_path)
                except OSError as exc:
                    _log.debug("[ENGINE] backup rotation failed (non-fatal): %s", exc)
            os.replace(tmp_path, save_path)
            if generation is not None:
                self._save_written_generation = generation

    def _snapshot_for_write(self):
        """Build a save snapshot and stamp it with its write generation.

        Both happen under state_lock, so generation order is the order the
        snapshots were taken in, whichever thread took them (RLock: the
        script worker calls save() while already holding it).
        """
        with self.state_lock:
            data = self._build_save_data()
            self._save_generation += 1
            return data, self._save_generation

    def _notify_save_issue(self, key):
        """Queue a user-visible toast for a save problem (App._idle_tick
        drains pending_notifications into show_toast).

        Once per key per session: a full disk would otherwise re-toast on
        every 30s autosave. May be called from the save worker thread —
        list.append is atomic under the GIL, and the worst race outcome is
        one duplicate toast.
        """
        notified = getattr(self, "_save_issues_notified", None)
        if notified is None:
            self._save_issues_notified = notified = set()
        if key in notified:
            return
        notified.add(key)
        self.pending_notifications.append(t(key))

    def save(self):
        # Don't overwrite real save with fresh-start data after failed load
        if getattr(self, '_load_failed', False):
            _log.warning("[ENGINE] save() BLOCKED — load had failed")
            self._notify_save_issue("save_blocked_toast")
            return {}
        # NOTE: _migrate_all_items is NOT called here. It replaces items in
        # inventory/equipment with fresh dicts (dict(template) + preserved
        # upgrade_level/enchantment). That detaches any open UI reference
        # (e.g. the forge upgrade button holds `w=item` in its closure) —
        # subsequent in-place upgrades then mutate a stale detached dict
        # while save() writes the new dict from inventory, losing the
        # latest change. Migration only happens on load().
        data, generation = self._snapshot_for_write()
        if threading.current_thread() is not threading.main_thread():
            # Off the main thread (the async script worker firing buy/equip
            # actions, which call save() under state_lock): hand the snapshot
            # to the coalescing save worker instead of fsync'ing here. A sync
            # write from this thread would hold state_lock — and so stall
            # the main thread's idle_tick — for the whole disk round-trip,
            # once per action in a farm loop.
            self._queue_async_write(data, generation=generation)
            return data
        try:
            self._write_save_to_disk(data, generation)
        except (OSError, TypeError, ValueError) as e:
            # Surface instead of crashing the caller — on_pause() runs
            # this, and an exception there kills the app mid-backgrounding.
            # The snapshot is still returned (cloud upload paths can use
            # it), but the user must learn the local write did not land.
            _log.exception("[ENGINE] save() failed: %s", e)
            self._notify_save_issue("save_failed_toast")
        return data

    def save_async(self, on_done=None):
        """Save without blocking the main thread; returns the snapshot.

        Snapshot assembly (fighter.to_dict, list copies) still runs on the
        caller's thread to avoid races with gameplay mutation, but the
        expensive bit — JSON serialization + atomic file write — runs on a
        daemon worker thread.

        Coalescing (_queue_async_write): if the user triggers save_async()
        rapidly (e.g. bulk IAP purchases), only the newest snapshot (by
        generation) is persisted. Older pending snapshots are
        dropped before they hit disk — no point writing state that's
        already stale, and it prevents the file-access collisions we saw
        when each call spawned its own thread.

        `on_done(ok)` (optional) is invoked on the worker thread when the
        write this particular call was queued for completes. If the call
        was coalesced away by a later save_async(), the callback still
        fires, with the outcome of the merged (latest) write.

        Returns the snapshot dict that was queued (so a cloud upload can
        ship exactly what was written locally), or None when saving is
        blocked after a failed load.
        """
        if getattr(self, '_load_failed', False):
            self._notify_save_issue("save_blocked_toast")
            return None
        data, generation = self._snapshot_for_write()
        self._queue_async_write(data, on_done, generation)
        return data

    def _queue_async_write(self, data, on_done=None, generation=None):
        """Put `data` in the save worker's pending slot (see save_async).

        Coalescing keeps the newer of the pending and incoming snapshots by
        `generation`: a snapshot taken earlier on another thread can reach
        this slot after a newer one, and must not replace it.
        """
        # Created in GameEngine.__init__ (not lazily): a lazy init racing
        # between threads could hand out two locks and start two workers.
        with self._save_async_lock:
            # Chain callbacks if a save is already pending so every caller
            # hears back when their coalesced write lands.
            if self._save_async_pending is not None:
                prev_data, prev_cb, prev_gen = self._save_async_pending
                if (prev_gen is not None and generation is not None
                        and prev_gen > generation):
                    data, generation = prev_data, prev_gen
                if prev_cb is not None and on_done is not None:
                    chained_prev = prev_cb
                    chained_new = on_done
                    def _both(ok, a=chained_prev, b=chained_new):
                        try: a(ok)
                        except Exception as e: _log.warning("[ENGINE] save cb: %s", e)
                        try: b(ok)
                        except Exception as e: _log.warning("[ENGINE] save cb: %s", e)
                    on_done = _both
                elif prev_cb is not None and on_done is None:
                    on_done = prev_cb
            self._save_async_pending = (data, on_done, generation)

            worker = self._save_async_worker
            if worker is None or not worker.is_alive():
                self._save_async_worker = threading.Thread(
                    target=self._save_async_loop, daemon=True)
                self._save_async_worker.start()

    def _save_async_loop(self):
        """Worker: drains the pending slot until empty. Idle-exits so we
        don't keep a thread around forever when the user isn't saving."""
        while True:
            with self._save_async_lock:
                pending = self._save_async_pending
                self._save_async_pending = None
                if pending is None:
                    # No more work; clear worker handle so the next
                    # save_async spawns a fresh thread.
                    self._save_async_worker = None
                    return

            data, cb, generation = pending
            ok = False
            try:
                self._write_save_to_disk(data, generation)
                ok = True
            except Exception as e:
                _log.warning("[ENGINE] save_async failed: %s", e)
                self._notify_save_issue("save_failed_toast")

            if cb is not None:
                try:
                    cb(ok)
                except Exception as e:
                    _log.warning("[ENGINE] save_async on_done failed: %s", e)

