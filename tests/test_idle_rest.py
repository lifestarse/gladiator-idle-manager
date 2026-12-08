# Build: 1
"""Out-of-battle rest (engine._idle_rest).

Skipped-battle recovery only reaches fighters who sat out someone else's
battle. A squad that always fights together tires together, hits fatigue
100 at once, and then no battle can start — so without a recovery path that
does not need a battle, the arena would stay locked forever.
"""
from game.constants import (FATIGUE_MAX, FATIGUE_RECOVERY_PER_REST,
                            IDLE_REST_INTERVAL_SEC, STAMINA_MAX)


def _exhausted_squad(engine, n=2):
    engine.gold = 10**9
    while len(engine.fighters) < n:
        engine.hire_gladiator("mercenary")
    for f in engine.fighters:
        f.stamina = 0
        f.fatigue = FATIGUE_MAX
    return engine.fighters


def test_fully_exhausted_squad_recovers_while_the_arena_is_idle(engine):
    squad = _exhausted_squad(engine)
    assert not any(f.available for f in squad)

    engine.idle_tick(IDLE_REST_INTERVAL_SEC)

    for f in squad:
        assert f.fatigue == FATIGUE_MAX - FATIGUE_RECOVERY_PER_REST
        assert f.available, "one idle rest must make the squad fightable"


def test_idle_rest_waits_for_the_full_interval(engine):
    squad = _exhausted_squad(engine)
    engine.idle_tick(IDLE_REST_INTERVAL_SEC / 2)
    assert all(f.fatigue == FATIGUE_MAX for f in squad)
    engine.idle_tick(IDLE_REST_INTERVAL_SEC / 2)
    assert all(f.fatigue < FATIGUE_MAX for f in squad)


def test_a_battle_end_restarts_the_rest_timer(engine):
    squad = _exhausted_squad(engine)
    engine.idle_tick(IDLE_REST_INTERVAL_SEC - 1)

    class _R:
        player_fighters = []
    engine._emit_battle_end(_R())
    fatigue_after_battle = [f.fatigue for f in squad]

    engine.idle_tick(IDLE_REST_INTERVAL_SEC - 1)
    assert [f.fatigue for f in squad] == fatigue_after_battle


def test_idle_rest_does_not_progress_injury_auto_heal(engine):
    """Injury auto-heal stays tied to skipped battles; idle time alone must
    not replace the paid healing in the roster."""
    (f,) = _exhausted_squad(engine, n=1)
    f.fatigue = 0
    f.stamina = STAMINA_MAX
    f.injuries = [{"id": "x", "heal_progress": 0}]

    engine.idle_tick(IDLE_REST_INTERVAL_SEC)

    assert f.injuries == [{"id": "x", "heal_progress": 0}]
