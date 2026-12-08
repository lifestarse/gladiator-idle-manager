# Build: 8
"""GameEngine _CoreLifecycleMixin — roguelike reset, idle tick, dirty flags."""
from game.engine._shared import *  # noqa: F401,F403
from game.engine._shared import _m, _log, _ach_module


class _CoreLifecycleMixin:
    def roguelike_reset(self):
        """Full run reset on permadeath. Persistent stats survive."""
        self._reset_run_state()

        # Reset battle
        self.battle_mgr = BattleManager(self)

        # Spawn fresh enemy
        self._spawn_enemy()

        self._mark_dirty()
        self.save()

    def _reset_run_state(self):
        """Close the current run: fold it into the records, then wipe every
        run-scoped field (gold, inventory, roster, tier, ...). No I/O and no
        enemy spawn — shared by roguelike_reset() and by load(), which ends
        a run that was saved already lost (see _applysave_roster)."""
        if self.arena_tier > self.best_record_tier:
            self.best_record_tier = self.arena_tier
        if self.run_kills > self.best_record_kills:
            self.best_record_kills = self.run_kills
        self.total_runs += 1

        # Full wipe including inventory
        self.gold = STARTING_GOLD
        self.inventory = []
        self.shards = default_shards()
        self.fighters = []
        self.active_fighter_idx = 0
        self.arena_tier = 1
        self.wins = 0
        self.expedition_log = []
        self.run_number += 1
        self.run_kills = 0
        self.run_max_tier = 1
        self.active_mutators = []
        self.run_start_time = time.time()
        self._reset_transient_battle_state()

    def _reset_transient_battle_state(self):
        """Drop the in-memory battle leftovers that are never saved.

        Called from __init__, from the run reset and at the start of every
        save apply: a save loaded into a live engine (cloud download) must
        not inherit the previous state's revenge wave, deferred permadeath
        reset or queued battle-end scripts.
        """
        self.current_enemy: Enemy | None = None  # first preview enemy
        self.preview_enemies: list[Enemy] = []
        self._revenge_common: list[Enemy] = []  # survivors from lost common fight
        self._revenge_boss: list[Enemy] = []    # survivor boss from lost boss fight
        # All fighters died; the arena shows the defeat popup, then calls
        # execute_pending_reset(). Persisted as "pending_reset" so closing
        # the app on that popup cannot skip the reset (see load()).
        self._pending_reset = False
        # Gold forfeited by the last flee (stop_auto_battle). Read by the
        # arena to report the cost.
        self.last_flee_forfeit = 0
        self._current_battle_messages: list[str] = []
        # on_battle_end scripts owed by a resolved battle; run by idle_tick.
        self._battle_end_scripts_pending = False

    # Effectively unlimited — previous 1500-line head+tail truncation dropped
    # the middle of long battles. The detail view uses a RecycleView so even
    # 100k lines render fine (only visible rows are instantiated).
    MAX_BATTLE_LOG_LINES = 1_000_000

    BATTLE_LOG_HEAD = 500_000

    BATTLE_LOG_TAIL = 499_999

    @property
    def battle_active(self):
        return self.battle_mgr.is_active

    @property
    def pending_reset(self):
        return self._pending_reset

    def execute_pending_reset(self):
        """Called by UI after showing defeat. Performs roguelike reset.

        The flag is not re-derived from "anyone alive?": hiring is free
        while the whole roster is dead, so that check would turn a free
        hire into a permadeath bypass. Paths that legitimately undo the
        defeat (diamond revive, loading another save) clear the flag.
        """
        self._pending_reset = False
        self.roguelike_reset()

    def _mark_dirty(self):
        """Flag state as changed — defers achievement check + UI refresh to next tick."""
        self._ach_dirty = True
        self._ui_dirty = True

    def idle_tick(self, dt):
        # state_lock: exclude the async script worker for the whole tick —
        # expeditions/achievements/scripts all mutate engine state.
        with self.state_lock:
            # on_battle_end scripts of battles resolved since the last tick
            # (deferred out of the battle call stack, see _post_battle_check).
            self._flush_battle_end_scripts()
            exp_results = self.check_expeditions()
            # Batch: evaluate achievements at most once per idle tick
            if self._ach_dirty:
                self._ach_dirty = False
                self.check_achievements()
            self._idle_rest(dt)
            # Squad scripts on_tick trigger (per-program interval gates
            # inside). Level-gated like the battle-end trigger.
            if self.is_unlocked("scripts"):
                try:
                    self.scripts.on_tick(self, dt)
                except Exception as e:
                    _log.exception("[ENGINE] scripts.on_tick failed: %s", e)
            return exp_results

    def _idle_rest(self, dt):
        """Out-of-battle recovery: one rest step per IDLE_REST_INTERVAL_SEC
        with no arena battle running or ending (_emit_battle_end resets the
        timer). Skipped-battle recovery alone cannot revive a squad that is
        exhausted as a whole: no one can fight, so no battle ever ends.
        """
        if self.battle_mgr.is_active:
            self._idle_rest_elapsed = 0.0
            return
        self._idle_rest_elapsed += dt
        if self._idle_rest_elapsed < IDLE_REST_INTERVAL_SEC:
            return
        self._idle_rest_elapsed = 0.0
        rested = False
        for f in self.fighters:
            if f.alive and f.recover_stamina_fatigue():
                rested = True
        if rested:
            self._mark_dirty()

    _save_async_pending = None        # (data_dict, on_done, generation) | None

    # Save snapshot ordering (see _snapshot_for_write / _write_save_to_disk):
    # last generation handed out, and the newest one that reached disk.
    _save_generation = 0
    _save_written_generation = 0

    _save_async_worker = None         # threading.Thread | None
