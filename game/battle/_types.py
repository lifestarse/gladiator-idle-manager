# Build: 5
"""Battle type definitions (enums, state dataclasses)."""
from ._shared import *  # noqa: F401,F403


class BattlePhase(Enum):
    IDLE = auto()
    STARTING = auto()
    TURN_PLAYER = auto()
    VICTORY = auto()
    DEFEAT = auto()
    BOSS_INTRO = auto()


class BattleEvent:
    """Single event in the battle log (for animation)."""
    def __init__(self, event_type, attacker="", defender="", damage=0,
                 message="", is_kill=False, is_crit=False, is_boss=False,
                 is_dodge=False, skill_type="", attacker_uid=None,
                 defender_uid=None):
        self.event_type = event_type
        self.attacker = attacker
        self.defender = defender
        # id() of the attacking / defending unit object. Names are display
        # text and repeat (a wave rolls several copies of one template, a
        # renamed fighter can take any name), so the UI locates the unit's
        # card — and decides which side it is on — by identity, not name.
        self.attacker_uid = attacker_uid
        self.defender_uid = defender_uid
        self.damage = damage
        self.message = message
        self.is_kill = is_kill
        self.is_crit = is_crit
        self.is_boss = is_boss
        self.is_dodge = is_dodge
        # For event_type=="skill" only: which skill type fired. Used by
        # _skill_activation_phase to collapse identical skill activations
        # from many fighters in one turn into a single summary event —
        # otherwise 1000 fighters all rallying on turn 1 emits 1000
        # near-identical lines and buries actual combat events under them.
        self.skill_type = skill_type


class EnemyStatusTracker:
    """Tracks status effect state for a single enemy during battle.

    The enemy's ATK/DEF are DERIVED for the duration of the fight:
    `original_*` is the snapshot taken at battle start, and every in-fight
    modifier (berserk bonus, weaken/frostbite ATK debuff, corruption DEF
    debuff) is stored here as a fraction. `apply_stats` is the single place
    that writes enemy.attack / enemy.defense from those, so two modifiers
    can't overwrite each other (berserk used to wipe an active weaken every
    turn), and `restore_stats` hands the base values back when the fight
    ends — a surviving enemy carries over into revenge with its real stats,
    not with this fight's berserk stacks or debuffs baked in.
    """
    def __init__(self, original_attack, original_defense=0):
        self.status_buildup = {}  # dynamic: populated on first hit per enchantment
        self.active_effects = []  # list of active status effect dicts
        self.original_attack = original_attack
        self.original_defense = original_defense
        self.skip_next_turn = False  # paralyze flag
        self.modifier_state = {}    # boss modifier per-fight state
        # Boss berserk, additive on original ATK. Scaled down per target by
        # that fighter's status_resist_pct (effective_attack(bonus_scale) via
        # BossModifierHandler.on_boss_attack_pre), so any future writer of
        # this field is resisted the same way.
        self.atk_bonus_pct = 0.0
        self.atk_debuff_pct = 0.0   # weaken / frostbite, 0 when expired
        self.def_debuff_pct = 0.0   # corruption, 0 when expired

    def effective_attack(self, bonus_scale=1.0):
        """ATK from base + active modifiers. `bonus_scale` shrinks only the
        atk_bonus_pct part (a target's status resistance); debuffs apply on
        top as usual. The one formula apply_stats and the resist path share."""
        attack = self.original_attack + int(
            self.original_attack * self.atk_bonus_pct * bonus_scale)
        if self.atk_debuff_pct:
            attack = int(attack * (1 - self.atk_debuff_pct))
        return attack

    def apply_stats(self, enemy):
        """Write the enemy's effective ATK/DEF from base + active modifiers."""
        enemy.attack = self.effective_attack()
        defense = self.original_defense
        if self.def_debuff_pct:
            defense = int(defense * (1 - self.def_debuff_pct))
        enemy.defense = defense

    def restore_stats(self, enemy):
        """Hand the battle-start ATK/DEF back (end of fight)."""
        enemy.attack = self.original_attack
        enemy.defense = self.original_defense


class SkillState:
    """Tracks per-fighter active skill cooldown and transient flags for one battle."""
    def __init__(self, skill_def):
        self.skill_def = skill_def
        self.cooldown_remaining = 0       # 0 = ready to fire
        self.guaranteed_crit = False      # Shadowstep: force next crit
        self.dodge_next_attack = False    # Shadowstep: auto-dodge next hit
        self.extra_attacks = 0            # Frenzy: remaining bonus swings this turn
        self.extra_attack_mult = 1.0      # Frenzy: damage multiplier for bonus swings


class FighterFightStacks:
    """Per-fight counters behind the stacking perks of one fighter.

    kills       — kills credited to the fighter (atk_per_kill);
    hits_taken  — enemy hits that landed on it (def_per_hit_taken).

    Kept apart from BattleState.fighter_stat_cache on purpose: the snapshot
    is dropped whenever an injury changes the fighter's stats, the stacks
    must survive that. A new BattleState per fight resets them.
    """
    __slots__ = ("kills", "hits_taken")

    def __init__(self):
        self.kills = 0
        self.hits_taken = 0


class BattleState:
    """Tracks state of an ongoing battle."""

    def __init__(self):
        self.phase = BattlePhase.IDLE
        self.turn_number = 0
        self.player_fighters = []
        self.enemies = []
        self.current_enemy_idx = 0
        self.events = []
        self.is_boss_fight = False
        self.gold_earned = 0
        self.enemy_status: dict = {}
        # Active skill system
        self.skill_states: dict = {}    # id(fighter) -> SkillState
        self.team_buffs: list = []      # active team-wide buffs [{type, value, turns_left}]
        # Lazy snapshot of fighter combat stats (attack/defense/max_hp/crit/
        # dodge/crit_mult/damage_reduction) keyed by id(fighter). Fighter
        # stats are the result of heavy property chains (equipment loops +
        # perk lookups); they're invariant during a battle except when an
        # injury is added via handle_fighter_death, which invalidates the
        # entry. Biggest win is in boss fights: same 1000 fighters attack
        # the same boss for 40+ turns, previously recomputing stats every
        # single attack. The one in-place change: 'attack' / 'defense' move
        # with the fight's stacks (_StatsMixin._apply_fight_stacks).
        self.fighter_stat_cache: dict = {}
        # Scalar running total of team atk_bonus_pct. Previously recomputed
        # via sum(genexpr) on every single player attack — in a 1000-fighter
        # battle where every merc rallies, that's 1M iterations/turn burning
        # ~50% of battle CPU. Maintained incrementally by _execute_skill
        # (buff add) and _tick_skill_buffs (expiry).
        self.team_atk_bonus_pct: float = 0.0
        self.team_shield = None         # Shield Wall: {reduction_pct, turns_left} or None
        self.enemy_stuns: dict = {}     # id(enemy) -> stun_turns_remaining
        # Post-stun immunity (bosses only): id(enemy) -> turns_remaining.
        # Set when a boss's stun decrements to 0; ticked down each turn in
        # _tick_skill_buffs. Anti-permastun guard — without it, stacked
        # retiarii would lock any boss indefinitely.
        self.enemy_stun_immunity: dict = {}
        # id(fighter) -> FighterFightStacks. Created lazily, only for
        # fighters carrying atk_per_kill / def_per_hit_taken.
        self.fighter_stacks: dict = {}

    @property
    def current_enemy(self):
        if 0 <= self.current_enemy_idx < len(self.enemies):
            e = self.enemies[self.current_enemy_idx]
            if e.hp > 0:
                return e
        return None

    def next_alive_enemy(self):
        for i in range(len(self.enemies)):
            idx = (self.current_enemy_idx + 1 + i) % len(self.enemies)
            if self.enemies[idx].hp > 0:
                self.current_enemy_idx = idx
                return True
        return False

    def any_fighters_alive(self):
        return any(f.alive and f.hp > 0 for f in self.player_fighters)

    def any_enemies_alive(self):
        return any(e.hp > 0 for e in self.enemies)
