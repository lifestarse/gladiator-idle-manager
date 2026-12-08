# Build: 6
"""BattleManager core — orchestrates turns and mixin phases."""
from ._shared import *  # noqa: F401,F403
from ._shared import _fn
from ._types import (BattlePhase, BattleEvent, EnemyStatusTracker,
                      SkillState, BattleState)
from ._enchantments import (_init_enemy_status, _trigger_enchantment,
                             _process_status_ticks)
from ._resolve import _resolve_attack
from ._manager_player_attack import _PlayerAttackPhaseMixin
from ._manager_enemy_attack import _EnemyAttackPhaseMixin
from ._manager_support import _SupportPhasesMixin
from ._manager_skills import _SkillsMixin
from ._manager_stats import _StatsMixin


class BattleManager(_PlayerAttackPhaseMixin, _EnemyAttackPhaseMixin, _SupportPhasesMixin, _SkillsMixin, _StatsMixin):
    # Absolute ceiling for skip mode. The practical guard against a
    # dodge/heal lock is the stalemate detector in do_full_battle
    # (SKIP_BATTLE_STALEMATE_TURNS); a fight that keeps making progress has
    # no artificial cap below this.
    MAX_SKIP_BATTLE_TURNS = 1_000_000

    def __init__(self, engine):
        self.engine = engine
        self.state = BattleState()
        self._mod_handler = None

    def start_auto_battle(self):
        fighters = [f for f in self.engine.fighters
                    if f.available]
        if not fighters:
            return [BattleEvent("message", message=t("battle_no_fighters"))]

        from game.models import Enemy
        from game.data_loader import data_loader
        import random as _rand
        # Use all preview enemies (already pre-spawned to match fighter count).
        # A dead unit is never a valid opponent: a preview left over from a
        # finished fight (e.g. an ON_BATTLE_END script starting the next
        # battle before the arena re-spawned) would otherwise carry a killed
        # boss in and turn a common fight into a free "boss" win.
        enemies = [e for e in self.engine.preview_enemies if e.hp > 0]
        boss_revenge = any(getattr(e, 'is_boss', False) for e in enemies)
        # Fallback: if preview is empty or count mismatch, fill up
        num_enemies = max(1, len(fighters))
        tier = self.engine.arena_tier
        normals = data_loader.normals_by_tier.get(tier)
        while len(enemies) < num_enemies:
            if normals:
                template = _rand.choice(normals)
                enemies.append(Enemy.from_template(template, tier))
            else:
                enemies.append(Enemy(tier=tier))

        self.state = BattleState()
        self.state.player_fighters = fighters
        self.state.enemies = enemies
        self.state.phase = BattlePhase.STARTING
        # A boss can land in the auto-battle path (revenge carry-over, or a
        # script staging spawn_boss + start_arena_battle). The fight must
        # count as a boss fight regardless of entry path: otherwise victory
        # skips arena_tier+1 / bosses_killed, defeat routes the surviving
        # boss into _revenge_common, and boss modifiers never tick.
        self.state.is_boss_fight = boss_revenge
        for f in fighters:
            skill = getattr(f, 'get_active_skill', lambda: None)()
            if skill:
                self.state.skill_states[id(f)] = SkillState(skill)
        for e in enemies:
            _init_enemy_status(self.state, e)
        if any(getattr(e, 'modifiers', None) for e in enemies):
            self._init_mod_handler()

        events = []
        if boss_revenge:
            events.append(BattleEvent("message", message=t("boss_revenge")))
        events.append(BattleEvent("message", message=t("battle_start", n=len(fighters), m=len(enemies))))
        return events

    def start_boss_fight(self):
        fighters = [f for f in self.engine.fighters
                    if f.available]
        if not fighters:
            return [BattleEvent("message", message=t("battle_no_fighters"))]

        boss = self.engine.current_enemy
        if not self.engine.has_staged_boss():
            # UI normally guarantees spawn_boss_enemy() was called first, but
            # the preview can hold something else: nothing yet, a common wave
            # re-rolled by a script, or the boss a scripted battle already
            # killed. Fighting any of those as the boss would be an instant /
            # cheap "boss victory" (arena_tier + 1), so stage a live one.
            self.engine.spawn_boss_enemy()
            boss = self.engine.current_enemy
            if boss is None:
                return [BattleEvent("message", message=t("battle_no_fighters"))]

        self.state = BattleState()
        self.state.player_fighters = fighters
        self.state.enemies = [boss]
        self.state.phase = BattlePhase.BOSS_INTRO
        self.state.is_boss_fight = True
        for f in fighters:
            skill = getattr(f, 'get_active_skill', lambda: None)()
            if skill:
                self.state.skill_states[id(f)] = SkillState(skill)
        _init_enemy_status(self.state, boss)
        if getattr(boss, 'modifiers', None):
            self._init_mod_handler()

        mod_names = ""
        if getattr(boss, 'modifiers', None):
            from game.data_loader import data_loader
            names = [data_loader.boss_modifiers.get(m, {}).get("name", m) for m in boss.modifiers]
            mod_names = f"\n[{', '.join(names)}]"
        return [BattleEvent("boss_intro",
                            message=t("battle_boss_appears", name=boss.name, hp=_fn(boss.hp), mods=mod_names),
                            is_boss=True)]

    def _build_result(self):
        """Snapshot current battle state as a BattleResult."""
        s = self.state
        if s.phase == BattlePhase.VICTORY:
            outcome = "victory"
        elif s.phase == BattlePhase.DEFEAT:
            outcome = "defeat"
        else:
            outcome = "ongoing"
        return BattleResult(
            outcome=outcome,
            is_boss=s.is_boss_fight,
            gold_earned=s.gold_earned,
            enemies_killed=sum(1 for e in s.enemies if e.hp <= 0),
            survivors=[e for e in s.enemies if e.hp > 0],
            turn_number=s.turn_number,
            player_fighters=list(s.player_fighters),
            enemies=list(s.enemies),
        )

    def do_turn(self):
        """Execute one turn. Returns (events, result).

        events: list[BattleEvent] for animation.
        result: BattleResult describing current outcome (ongoing/victory/defeat).
        """
        events = self._do_turn_events()
        return events, self._build_result()

    def _do_turn_events(self):
        """Internal: run one turn, return events only.

        Kept separate so do_turn can wrap with the result snapshot.
        """
        s = self.state
        events = []

        if s.phase in (BattlePhase.IDLE, BattlePhase.VICTORY, BattlePhase.DEFEAT):
            return events

        if s.phase in (BattlePhase.STARTING, BattlePhase.BOSS_INTRO):
            s.phase = BattlePhase.TURN_PLAYER
            s.turn_number = 1
            events.append(BattleEvent("message", message=t("battle_turn", n=s.turn_number)))
            return events

        # --- Status effect ticks (DOT/debuffs) ---
        if self._status_tick_phase(events):
            return events

        # --- Active skills fire ---
        self._skill_activation_phase(events)

        # --- All fighters attack ---
        if self._player_attack_phase(events):
            return events

        # --- All enemies attack ---
        if self._enemy_attack_phase(events):
            return events

        # --- Tick down skill buff durations ---
        self._tick_skill_buffs()

        s.turn_number += 1
        events.append(BattleEvent("message", message=t("battle_turn", n=s.turn_number)))
        return events

    def _progress_marks(self):
        """(total enemy HP, total standing-fighter HP) — a fight is making
        progress while either side keeps reaching a new low."""
        s = self.state
        enemy_hp = sum(e.hp for e in s.enemies if e.hp > 0)
        fighter_hp = sum(f.hp for f in s.player_fighters
                         if f.alive and f.hp > 0)
        return enemy_hp, fighter_hp

    def do_full_battle(self):
        """Run entire battle instantly (skip mode). Returns (events, result).

        Runs on the caller's thread under engine.state_lock (the Skip button
        calls it from the Kivy main thread), so a dodge/regen lock must end
        fast: once neither side's total HP has reached a new low for
        SKIP_BATTLE_STALEMATE_TURNS turns, the fight is a stalemate and is
        forced to a defeat — the same outcome the 1M-turn ceiling gave, minus
        the minutes-long freeze and millions of accumulated events.
        """
        all_events = []
        start_turn = self.state.turn_number
        best_enemy_hp, best_fighter_hp = self._progress_marks()
        last_progress_turn = start_turn
        while self.state.phase not in (BattlePhase.VICTORY, BattlePhase.DEFEAT,
                                        BattlePhase.IDLE):
            events = self._do_turn_events()
            all_events.extend(events)
            turn = self.state.turn_number
            enemy_hp, fighter_hp = self._progress_marks()
            if enemy_hp < best_enemy_hp or fighter_hp < best_fighter_hp:
                best_enemy_hp = min(best_enemy_hp, enemy_hp)
                best_fighter_hp = min(best_fighter_hp, fighter_hp)
                last_progress_turn = turn
            stalled = turn - last_progress_turn > SKIP_BATTLE_STALEMATE_TURNS
            if stalled or turn - start_turn > self.MAX_SKIP_BATTLE_TURNS:
                # Stuck-loop safety: force-terminate by KO'ing every still-
                # standing fighter through handle_fighter_death (same path the
                # natural defeat uses), so injuries/permadeaths are applied
                # consistently. Previously this branch just stamped DEFEAT on
                # the phase and returned — fighters who still had HP > 0 kept
                # their pristine state and the user saw "some of my 1000
                # fighters walked away uninjured from a total defeat".
                self._force_defeat_cleanup(all_events)
                break
        return all_events, self._build_result()

    @property
    def is_active(self):
        return self.state.phase not in (BattlePhase.IDLE, BattlePhase.VICTORY,
                                         BattlePhase.DEFEAT)

    def cancel(self):
        """Abort the current battle: drop phase to IDLE without victory/defeat
        processing.

        Hard-cancel semantics:
            - No gold / kill / death awarded for this battle.
            - No log entry written (the script that called us is expected
              to issue its own log_event if it wants one).
            - Fighter HP stays at whatever it currently is — partial damage
              already taken is NOT rolled back.
            - Enemy preview is left in place so the UI doesn't blank.

        Idempotent: if no battle is active, this is a no-op.

        Intended caller: ``GameEngine.stop_auto_battle`` from a squad script
        that needs to bail out (e.g. detected the wrong roster composition).
        Not meant for general gameplay flow — victory/defeat handling lives
        in the regular turn machinery in ``do_turn`` / ``do_full_battle``.
        """
        if not self.is_active:
            return False
        self.state.phase = BattlePhase.IDLE
        # Partial damage stays (see above), but this fight's berserk stacks
        # and debuffs must not follow the enemies into the next battle.
        self._restore_enemy_base_stats()
        return True
