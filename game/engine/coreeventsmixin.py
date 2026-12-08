# Build: 8
"""GameEngine _CoreEventsMixin — battle-end subscriptions, event log, leaderboards."""
from game.engine._shared import *  # noqa: F401,F403
from game.engine._shared import _m, _log, _ach_module
from game.constants import SCORE_SUBMIT_WIN_INTERVAL


class _CoreEventsMixin:
    def subscribe_first_purchase(self, cb) -> None:
        """Register a no-arg callable to fire once on the player's first
        successful forge purchase. Used by the App layer to trigger the
        Play In-App Review prompt without dragging pyjnius into engine."""
        if cb not in self._on_first_purchase_subscribers:
            self._on_first_purchase_subscribers.append(cb)

    def _maybe_emit_first_purchase(self) -> None:
        """Forge methods call this after a successful purchase. Idempotent:
        only the first call (when the flag is still False) fires
        subscribers and flips the flag. Subsequent purchases are no-ops."""
        if self._review_shown_after_first_purchase:
            return
        self._review_shown_after_first_purchase = True
        for cb in list(self._on_first_purchase_subscribers):
            try:
                cb()
            except Exception as exc:
                _log.warning("[engine] first-purchase subscriber failed: %s", exc)

    def _on_battle_end_scripts(self, result, participants, skipped):
        # A battle resolved by battle_next_turn / battle_skip only QUEUES its
        # on_battle_end scripts; idle_tick runs them on the next tick. Run
        # inline, a script's start_arena_battle resolved a whole nested
        # battle inside the outer battle's call: the arena then read the
        # nested battle's phase/gold from battle_mgr.state and showed the
        # wrong outcome. Several battles between two ticks coalesce into one
        # on_battle_end run. Direct _emit_battle_end calls still run inline.
        #
        # A battle that ends while an on_battle_end run is in progress (a
        # script's start_arena_battle) must not queue another run: otherwise
        # every flush starts a battle that re-queues the next flush and the
        # scripts farm on their own once per idle tick.
        if self._on_battle_end_running:
            return
        if self._battle_resolving:
            self._battle_end_scripts_pending = True
            return
        self._run_battle_end_scripts()

    def _flush_battle_end_scripts(self):
        """Run the on_battle_end scripts queued by resolved battles."""
        if self._battle_end_scripts_pending:
            self._battle_end_scripts_pending = False
            self._run_battle_end_scripts()

    def _run_battle_end_scripts(self):
        # Squad scripts are a level-gated feature (FEATURE_UNLOCKS). The
        # seeded example programs ship enabled, so without this gate they
        # silently bench/activate a low-level player's squad behind a tab
        # the player cannot even open.
        if not self.is_unlocked("scripts"):
            return
        # Re-entrancy guard: a script reacting to on_battle_end can call
        # start_arena_battle, which (via builtins._start_arena_battle's
        # battle_skip) resolves the new battle synchronously and fires
        # _emit_battle_end again from inside our own callback. Without this
        # guard, a "farm to X gold" pattern would recurse straight into a
        # RecursionError instead of farming one battle per natural Arena tick.
        # With the guard, scripted battles fire-and-forget: the inner battle
        # still resolves (gold/wins/loss recorded), but its on_battle_end
        # event is swallowed (neither run inline nor queued for the next
        # idle_tick, see _on_battle_end_scripts), so we don't pile programs
        # on top of each other.
        if self._on_battle_end_running:
            return
        self._on_battle_end_running = True
        try:
            self.scripts.on_battle_end(self)
        except Exception as e:
            _log.exception("[ENGINE] scripts.on_battle_end failed: %s", e)
        finally:
            self._on_battle_end_running = False

    @staticmethod
    def _on_battle_end_stamina_fatigue(result, participants, skipped):
        for f in participants:
            if f.alive:
                f.apply_battle_fought()
        for f in skipped:
            if f.alive:
                f.apply_battle_skipped()

    def subscribe_battle_end(self, callback):
        """Register callback(result, participants, skipped) fired once per arena battle end.

        skipped = roster fighters that did not participate (benched, on
        expedition, dead, or simply not chosen for this fight).
        """
        self._battle_end_subscribers.append(callback)

    def _emit_battle_end(self, result):
        # New battle cycle: every fighter may take one scripted rest again
        # (rest_fighter). Cleared before the subscribers run so an
        # on_battle_end script's rest counts toward the cycle just opened.
        self._rested_since_battle.clear()
        participants = list(result.player_fighters)
        participant_ids = {id(f) for f in participants}
        skipped = [f for f in self.fighters if id(f) not in participant_ids]
        # A battle just happened: the out-of-battle rest timer starts over.
        self._idle_rest_elapsed = 0.0
        for cb in self._battle_end_subscribers:
            cb(result, participants, skipped)

    def _log_event(self, event_type: str, **data):
        """Append an event to the unified event log."""
        import time as _time
        self.event_log.append({
            "t": int(_time.time()),
            "type": event_type,
            **data,
        })
        if len(self.event_log) > EVENT_LOG_MAX:
            self.event_log = self.event_log[-EVENT_LOG_MAX:]

    # total_wins at the last leaderboard submission (any entry point).
    _scores_submitted_at_wins = 0

    def maybe_submit_scores(self):
        """Submit scores once SCORE_SUBMIT_WIN_INTERVAL more wins have piled
        up since the last submission. Returns True if it submitted.

        A victory adds the whole wave size to the win counters, so a
        `wins % N == 0` check only fired when the running sum happened to
        land on a multiple — with mixed wave sizes it could skip many
        battles in a row.
        """
        if (self.total_wins - self._scores_submitted_at_wins
                < SCORE_SUBMIT_WIN_INTERVAL):
            return False
        self.submit_scores()
        return True

    def submit_scores(self):
        """Submit all leaderboard scores from current engine state."""
        self._scores_submitted_at_wins = self.total_wins
        from game.leaderboard import leaderboard_manager
        leaderboard_manager.submit_all(
            best_tier=max(self.best_record_tier, self.arena_tier),
            # Lifetime kills, not the per-run counters (reset on roguelike
            # reset), which turned the TOTAL_KILLS board into "best single
            # run". total_wins counts battles, not kills.
            total_kills=self.total_kills,
            strongest_gladiator_kills=self.best_record_kills,
        )
