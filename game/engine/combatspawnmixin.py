# Build: 5
"""GameEngine _CombatSpawnMixin — enemy staging: spawn, boss, arena preview."""
from game.engine._shared import *  # noqa: F401,F403
from game.engine._shared import _m, _log, _ach_module


class _CombatSpawnMixin:
    def _spawn_enemy(self):
        if self._revenge_common:
            self.preview_enemies = self._revenge_common
            self.current_enemy = self._revenge_common[0]
            return
        num = max(1, sum(1 for f in self.fighters if f.available))
        tier = self.arena_tier
        normals = data_loader.normals_by_tier.get(tier)
        enemies = []
        for _ in range(num):
            if normals:
                template = random.choice(normals)
                enemies.append(Enemy.from_template(template, tier))
            else:
                enemies.append(Enemy(tier=tier))
        self.preview_enemies = enemies
        self.current_enemy = enemies[0] if enemies else None

    def has_staged_boss(self):
        """True iff a LIVE boss is staged as the next opponent.

        A staged boss owns the arena preview, so the common-preview re-roll
        paths (refresh_arena_preview, stop_auto_battle, scripted battles)
        must leave it alone. A boss that was already beaten does not count:
        after a victory outside the arena screen (scripted battle_skip) the
        dead boss stays in current_enemy, and treating it as staged made
        every later auto-battle fight that corpse — instant boss "victory",
        arena_tier + 1 and bosses_killed + 1 per call.
        """
        cur = self.current_enemy
        return (cur is not None and getattr(cur, 'is_boss', False)
                and cur.hp > 0)

    def refresh_arena_preview(self):
        """Re-roll the common-arena enemy preview to match available fighter count.

        Called after roster composition changes (bench toggle) so the next
        fight's enemy count tracks the active pool. No-op during a battle,
        when a boss is staged, or when revenge enemies are queued (those
        carry their own count).
        """
        if getattr(self, 'battle_active', False):
            return
        if self.preview_is_stage_owned():
            return
        self._spawn_enemy()

    def preview_is_stage_owned(self):
        """True when the arena preview belongs to a stage that must not be
        re-rolled: a living staged boss, or queued revenge enemies (they
        carry their own count)."""
        if self.has_staged_boss():
            return True
        return bool(self._revenge_common or self._revenge_boss)

    def spawn_boss_enemy(self):
        """Spawn a boss-tier enemy as current_enemy (no battle start)."""
        if self._revenge_boss:
            self.preview_enemies = self._revenge_boss
            self.current_enemy = self._revenge_boss[0]
            return
        bosses = data_loader.bosses_by_tier.get(self.arena_tier)
        if bosses:
            template = random.choice(bosses)
            boss = Boss.from_template(template, self.arena_tier)
        else:
            boss = Boss(self.arena_tier)
        BossModifierHandler(data_loader.boss_modifiers).assign_modifiers(boss, self.arena_tier)
        self.preview_enemies = [boss]
        self.current_enemy = boss
