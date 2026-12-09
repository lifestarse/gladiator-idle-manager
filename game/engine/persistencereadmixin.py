# Build: 22
"""GameEngine _PersistenceReadMixin — extracted from monolithic engine.py."""
from game.engine._shared import *  # noqa: F401,F403
from game.engine._shared import _m, _log, _ach_module, _SAVE_MIGRATIONS, CURRENT_SAVE_VERSION
from game.engine.persistencerecovery import load_with_fallback
from game.data_loader.translationmixin import BASE_DATA_LANG

# What a downloaded data_<lang>.json can throw at the translation overlay: a
# section of the wrong type (AttributeError, TypeError), a structure the
# overlay does not match (KeyError, IndexError, ValueError), or a file the
# device refuses to read (OSError).
TRANSLATION_OVERLAY_FAULTS = (AttributeError, TypeError, KeyError, IndexError,
                              ValueError, OSError)

# What a save dict that parsed as JSON but is structurally wrong (tampered,
# half-migrated, written by a future build) can throw while being applied:
# wrong types (AttributeError, TypeError), missing/odd keys and indexes
# (KeyError, IndexError, ValueError), absurd numbers such as int(inf)
# (ArithmeticError → OverflowError).
SAVE_APPLY_FAULTS = (AttributeError, TypeError, KeyError, IndexError,
                     ValueError, ArithmeticError)


class _PersistenceReadMixin:
    def load(self, data=None):
        """Load from disk (data=None) or apply an external save dict (cloud).

        Returns True if the save was applied (or there was none to apply:
        fresh install), False if it could not be — saves then stay blocked
        where that protects a real save (see the two paths below).
        """
        if data is None:
            return self._load_from_disk()
        return self._load_external(data)

    def _load_from_disk(self):
        # Candidate fallback (primary → .tmp → .bak) + quarantine of an
        # unusable primary live in persistencerecovery. A missing primary
        # is NOT a fresh install if .tmp/.bak still hold the player's
        # progress — old builds' backup rotation could crash in exactly
        # that state. A primary that parses but fails to apply falls back
        # the same way instead of leaving a half-applied hybrid behind.
        applied, first_launch, load_failed = load_with_fallback(
            self.SAVE_PATH, self._apply_save_data, SAVE_APPLY_FAULTS)
        self._is_first_launch = first_launch
        if load_failed:
            # Broken primary is still in place — save() must not
            # overwrite it (surfaced to the user as save_blocked_toast).
            self._load_failed = True
        if not applied:
            self._start_fresh_game()
        return applied or not load_failed

    def _load_external(self, data):
        """Apply a save handed in from outside (cloud download).

        On failure the engine rolls back to the state it had before the
        call, so the player keeps a coherent game instead of a mix of both
        saves. Saves stay blocked for the session anyway: the on-disk save
        was never touched and must not be overwritten by a load the player
        believes succeeded. A successful apply clears an earlier block.
        """
        previous_saved_at = self.last_saved_at
        previous = self._build_save_data()
        try:
            self._apply_save_data(data)
        except SAVE_APPLY_FAULTS as e:
            _log.exception("[ENGINE] CRITICAL: external save failed to apply: %s", e)
        else:
            # A fully applied external save IS the state now — whatever
            # blocked saving before (an unreadable local file, an earlier
            # failed cloud apply) no longer guards anything worth keeping.
            self._load_failed = False
            return True
        self._load_failed = True
        try:
            self._apply_save_data(previous)
        except SAVE_APPLY_FAULTS as e:
            _log.exception("[ENGINE] rollback after failed load failed: %s", e)
            self._start_fresh_game()
        # _build_save_data stamped "now"; the state still descends from
        # the save it was last really written to.
        self.last_saved_at = previous_saved_at
        return False

    def _start_fresh_game(self):
        """Brand-new game state: every saved field at its default, one
        starter fighter, the run timer started now."""
        self._apply_save_data({})
        self.run_start_time = time.time()

    def _apply_save_data(self, data):
        # A background script mutates engine state from its worker thread
        # and lives on the ScriptManager this apply replaces — stop it first.
        self._stop_background_script()
        with self.state_lock:
            self._reset_transient_battle_state()
            data = self._applysave_migrate(data)
            self._applysave_run_state(data)
            self._applysave_persistent_state(data)
            self._applysave_clamped_settings(data)
            self._applysave_counters(data)
            self._applysave_language(data)
            self._applysave_roster(data)
            self._applysave_scripts(data)

            self.battle_mgr = BattleManager(self)
            self.check_expeditions()
            self._spawn_enemy()

    def _stop_background_script(self):
        """Cancel a running on-demand script and wait (bounded) for it to end.

        Its state lives on the current ScriptManager; once _applysave_scripts
        swaps in a new one, the old worker would keep mutating the engine
        while the new manager reports nothing running (Stop does nothing,
        Run starts a second interpreter).
        """
        scripts = getattr(self, "scripts", None)
        if scripts is None or not scripts.cancel_async():
            return
        if not scripts.join_async(SCRIPT_CANCEL_JOIN_TIMEOUT):
            _log.warning(
                "[ENGINE] background script still running %.1fs after cancel",
                SCRIPT_CANCEL_JOIN_TIMEOUT)

    def _applysave_migrate(self, data):
        # Schema migration: absent version = pre-versioning (v0).
        # Run registered migrations sequentially until we reach the current
        # schema. Keeps old saves loadable after format changes.
        version = data.get("schema_version", 0)
        if not isinstance(version, int) or version < 0:
            # Tampered/garbled stamp: walk the whole chain from the start —
            # every migration tolerates an already-migrated shape.
            version = 0
        if version > CURRENT_SAVE_VERSION:
            # Player downgraded the client (or save is from a future build).
            # We can't migrate backwards; fall through to .get() defaults and
            # warn so the user sees why some fields reset.
            _log.warning(
                "[ENGINE] save schema_version=%d newer than supported %d; "
                "loading with best-effort defaults.",
                version, CURRENT_SAVE_VERSION,
            )
        # verify_migration_chain() guarantees a step for every version below
        # CURRENT_SAVE_VERSION, so the walk never stops half-way.
        while version < CURRENT_SAVE_VERSION:
            data = _SAVE_MIGRATIONS[version](data)
            version += 1
        return data

    def _applysave_run_state(self, data):
        self.last_saved_at = data.get("saved_at", 0.0)
        # Frozen copy: last_saved_at is re-stamped by every snapshot, so
        # only this still says "how fresh was the save we started from"
        # when cloud auto-sync compares it with the cloud's saved_at.
        self.loaded_saved_at = self.last_saved_at
        self.gold = data.get("gold", STARTING_GOLD)
        self.active_fighter_idx = data.get("active_fighter_idx", 0)
        self.arena_tier = data.get("arena_tier", 1)
        self.wins = data.get("wins", 0)
        self.total_wins = data.get("total_wins", 0)
        # Saves from before the wins/kills split stored the kill count in
        # total_wins — carry it over so the TOTAL_KILLS board keeps its score.
        self.total_kills = data.get("total_kills", self.total_wins)
        self.total_deaths = data.get("total_deaths", 0)
        self.graveyard = data.get("graveyard", [])
        self.expedition_log = data.get("expedition_log", [])
        self.battle_log = data.get("battle_log", [])
        self.event_log = data.get("event_log", [])
        self.total_gold_earned = data.get("total_gold_earned", 0.0)

        # Run tracking
        self.run_number = data.get("run_number", 1)
        self.run_kills = data.get("run_kills", 0)
        self.run_max_tier = data.get("run_max_tier", 1)

    def _applysave_persistent_state(self, data):
        self.best_record_tier = data.get("best_record_tier", 0)
        self.best_record_kills = data.get("best_record_kills", 0)
        self.total_runs = data.get("total_runs", 0)
        self.diamonds = data.get("diamonds", 0)
        self.achievements_unlocked = data.get("achievements_unlocked", [])
        self.bosses_killed = data.get("bosses_killed", 0)
        self.story_chapter = data.get("story_chapter", 0)
        self.quests_completed = data.get("quests_completed", [])
        self.tutorial_shown = data.get("tutorial_shown", [])
        self.extra_expedition_slots = data.get("extra_expedition_slots", 0)
        self.fastest_t15_time = data.get("fastest_t15_time", 0)
        self.run_start_time = data.get("run_start_time", 0.0)
        self.ads_removed = data.get("ads_removed", False)
        # Old saves default to False; on next purchase they'll fire the
        # In-App Review prompt (one-time). If the player already bought
        # things before this code shipped, they get one extra prompt.
        self._review_shown_after_first_purchase = data.get(
            "review_shown_after_first_purchase", False)
        self.active_mutators = data.get("active_mutators", [])

    def _applysave_clamped_settings(self, data):
        # Clamp to [0,1] — guard against tampered/corrupt saves writing
        # arbitrary floats that would saturate audio backends.
        try:
            vol = float(data.get("sound_volume", 1.0))
        except (TypeError, ValueError):
            vol = 1.0
        self.sound_volume = max(0.0, min(1.0, vol))
        # Snap to the allowed multiplier set — guard against tampered saves
        # writing arbitrary values that would race the battle Clock.
        try:
            speed = int(data.get("battle_speed", 1))
        except (TypeError, ValueError):
            speed = 1
        self.battle_speed = speed if speed in BATTLE_SPEED_OPTIONS else 1
        # Player account level. Saves written before the level system shipped
        # have no key and start at level 1 — features gate back on until the
        # player earns them (deliberate: "everyone from scratch").
        try:
            lvl = int(data.get("player_level", 1))
        except (TypeError, ValueError):
            lvl = 1
        self.player_level = max(1, min(PLAYER_MAX_LEVEL, lvl))
        try:
            pxp = int(data.get("player_xp", 0))
        except (TypeError, ValueError):
            pxp = 0
        self.player_xp = max(0, pxp)
        self.pending_level_ups = []
        # The level is a milestone the player reached and is kept; the XP
        # remainder is re-fitted to the current curve (a no-op unless the
        # curve changed under the save).
        self._roll_over_player_xp()

    def _applysave_counters(self, data):
        self.total_enchantments_applied = data.get("total_enchantments_applied", 0)
        self.total_enchantment_procs = data.get("total_enchantment_procs", 0)
        self.total_gold_spent_equipment = data.get("total_gold_spent_equipment", 0)
        self.total_injuries_healed = data.get("total_injuries_healed", 0)
        self.total_expeditions_completed = data.get("total_expeditions_completed", 0)
        self.completed_expedition_ids = data.get("completed_expedition_ids", [])
        self.cloud_sync_enabled = data.get("cloud_sync_enabled", False)
        self.lore_unlocked = data.get("lore_unlocked", [])

    def _applysave_language(self, data):
        saved_lang = data.get("language")
        if saved_lang:
            set_language(saved_lang)
        lang = saved_lang or get_language()
        # Bring data-level text (achievements, expeditions, etc.) to the
        # save's language, then re-wire so models see it. switch_language,
        # not a bare overlay: load(data=...) also runs in a live app (cloud
        # adopt), where the data may already be in ANOTHER language — an
        # English save adopted over Russian data must reload, or the game
        # text stays Russian until restart.
        #
        # The pack file is downloaded content, so its shape is not this
        # build's to guarantee. Anything raising here would reach load()'s
        # blanket handler and QUARANTINE a healthy save — the price of a bad
        # pack must be English game text, never the player's run. Same reason
        # the font lookup in localization._apply_language_font is guarded.
        try:
            changed = data_loader.switch_language(lang)
        except TRANSLATION_OVERLAY_FAULTS as exc:
            _log.warning(
                "[ENGINE] translation overlay for %r failed, keeping "
                "English game text: %s", lang, exc)
            # Reload clean English: the failed overlay may have stopped
            # half-way through the data.
            changed = data_loader.switch_language(BASE_DATA_LANG)
        if changed:
            self._wire_data()

    def _applysave_roster(self, data):
        self.inventory = data.get("inventory", [])
        shards_raw = data.get("shards", {})
        self.shards = default_shards()
        if isinstance(shards_raw, dict) and shards_raw:
            try:
                self.shards = {int(k): v for k, v in shards_raw.items()}
            except (ValueError, TypeError):
                _log.warning("[ENGINE] Corrupted shard keys, resetting to defaults")
        elif shards_raw:
            # Tampered saves can store anything here (list, string, …); an
            # exception escaping _apply_save_data would make load() wipe the
            # whole state and quarantine the save, so degrade to defaults.
            _log.warning(
                "[ENGINE] Corrupted shards (%s), resetting to defaults",
                type(shards_raw).__name__)
        fighters_data = data.get("fighters", [])
        self.fighters = [Fighter.from_dict(fd) for fd in fighters_data]
        # Refresh all items from JSON templates (updates stats from data files)
        self._migrate_all_items()
        # hp is stored state bounded by a computed max_hp: re-apply the bound
        # now that class data, constants and item templates are current.
        for f in self.fighters:
            f.cap_hp()
        # A run saved after its last fighter died (defeat popup not yet
        # confirmed, or a build that did not persist the flag): finish the
        # permadeath reset now. Handing out a fresh fighter on top of the
        # lost run's gold/tier/inventory turned "close the app on the
        # defeat screen" into a permadeath bypass.
        run_lost = bool(data.get("pending_reset")) or (
            self.fighters and not any(f.alive for f in self.fighters))
        if run_lost:
            _log.info("[ENGINE] save holds a lost run — completing the reset")
            self._reset_run_state()
        if not self.fighters:
            # Brand-new game or a finished reset: the free starter fighter.
            self.fighters = [Fighter(name="Vorn", fighter_class="mercenary")]

    def _applysave_scripts(self, data):
        # Squad scripting — load programs + persistent globals (missing key → empty).
        # Legacy saves without "scripts" get the built-in example seeded once.
        try:
            from game.scripting import ScriptManager
            self.scripts = ScriptManager.from_dict(data.get("scripts"))
        except Exception as e:
            _log.warning("[ENGINE] failed to load scripts, starting fresh: %s", e)
            from game.scripting import ScriptManager
            self.scripts = ScriptManager()
        self.scripts.seed_examples_if_needed()
