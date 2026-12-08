# Build: 2
"""Battle determinism — with a fixed random.seed, a battle resolution
must match across runs. Guards against subtle side-effect-ordering bugs.
"""
import random


def _run_battle(seed):
    """Construct a minimal engine, hire 1 fighter, spawn an enemy, resolve."""
    import tempfile, os
    from game.engine import GameEngine

    tmp = tempfile.NamedTemporaryFile(delete=False, suffix='.json').name
    try:
        eng = GameEngine(save_path=tmp)
        random.seed(seed)
        eng.gold = 99999
        initial_fighters = list(eng.fighters)
        if not initial_fighters:
            eng.hire_gladiator("mercenary")
        # Just run battle_next_turn a handful of times.
        eng.start_auto_battle()
        outcomes = []
        for _ in range(20):
            if not eng.battle_active:
                break
            eng.battle_next_turn()
            outcomes.append((
                getattr(eng.battle_mgr, "is_active", False),
                eng.wins,
                eng.gold,
            ))
        return outcomes
    finally:
        try:
            os.unlink(tmp)
            os.unlink(tmp + ".bak")
        except OSError:
            pass


# Enough seeds that "every trace identical" can only mean the battle ignores
# the seeded RNG; any single pair may legitimately coincide on a short fight.
DIVERGENCE_SEEDS = range(5)


def test_battle_deterministic_same_seed():
    out1 = _run_battle(42)
    out2 = _run_battle(42)
    assert out1, "battle produced no turns — nothing was compared"
    assert out1 == out2, "Battle diverged with identical seed"


def test_battle_outcome_depends_on_seed():
    """The flip side of determinism: if the battle stops drawing from the
    seeded RNG (an unseeded Random() instance, a hardcoded roll), every seed
    yields the same trace and the same-seed test above passes vacuously."""
    traces = {tuple(_run_battle(seed)) for seed in DIVERGENCE_SEEDS}
    assert len(traces) > 1, "every seed produced the same battle trace"
