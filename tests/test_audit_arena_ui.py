# Build: 1
"""Arena / More / App audit regressions that need the screen modules
(imports Kivy UI; exits 102 where no window can be created).

Driven through the mixin functions with a stand-in `self`, so no widget
tree is built.
"""
from types import SimpleNamespace

import pytest

from game.battle import BattlePhase
from game.battle._types import BattleEvent, BattleState
from game.models import Enemy, Fighter


@pytest.fixture
def flow(monkeypatch):
    import game.screens.arena.battleflowmixin as mod
    monkeypatch.setattr(mod, "_play_hit_sound", lambda: None)
    return mod


def _recorder():
    calls = []
    fake = SimpleNamespace(
        _ticker=lambda *a: None,
        _show_boss_banner=lambda *a: None,
        _set_sprite_frame=lambda *a, **k: None,
        _spawn_damage=lambda uid, is_player, *a, **k: calls.append(("dmg", uid, is_player)),
        _flash_damage=lambda uid, is_player: calls.append(("flash", uid, is_player)),
    )
    fake._find_unit_view = lambda uid, is_player: calls.append(("find", uid, is_player))
    return fake, calls


def test_enemy_attacker_is_looked_up_on_the_enemy_side(flow, engine):
    """ev.is_boss is the fight type; the attacker's side comes from the
    battle's player roster, by identity. (`engine` wires the class data.)"""
    fighter = Fighter(name="Twin", fighter_class="mercenary")
    enemy = Enemy(tier=1)
    enemy.name = "Twin"  # same display name as the fighter
    state = BattleState()
    state.player_fighters = [fighter]
    state.enemies = [enemy]
    ev = BattleEvent("attack", attacker=enemy.name, defender=fighter.name,
                     damage=5, attacker_uid=id(enemy), defender_uid=id(fighter))
    fake, calls = _recorder()
    flow._BattleFlowMixin._display_events(fake, [ev], state)
    assert ("find", id(enemy), False) in calls
    assert ("dmg", id(fighter), True) in calls
    assert ("flash", id(fighter), True) in calls


def test_battle_end_reads_the_captured_state(flow, monkeypatch):
    """A scripted battle may replace battle_mgr.state inside the turn; the
    arena must react to its own (captured) battle."""
    outer = BattleState()
    outer.phase = BattlePhase.VICTORY
    outer.is_boss_fight = True
    outer.gold_earned = 30
    scripted = BattleState()
    scripted.phase = BattlePhase.DEFEAT
    engine = SimpleNamespace(
        battle_mgr=SimpleNamespace(state=scripted), arena_tier=3,
        spawn_boss_enemy=lambda: None, _spawn_enemy=lambda: None,
        should_show_interstitial=lambda: False,
        maybe_submit_scores=lambda: False,
    )
    shown = []
    fake = SimpleNamespace(
        name="arena", arena_mode="boss", is_fighting=True,
        _battle_end_time=0, _pending_tier_up=None,
        _victory_flash=lambda: None,
        _defeat_flash=lambda: shown.append("defeat"),
        _spawn_float=lambda *a: None,
        _show_tier_up_popup=lambda tier, gold: shown.append(("tier", tier, gold)),
        _show_victory_banner=lambda *a: shown.append("banner"),
        _auto_turn=lambda dt: None,
    )
    monkeypatch.setattr(flow.App, "get_running_app",
                        staticmethod(lambda: SimpleNamespace(
                            sm=SimpleNamespace(current="arena"))))
    flow._BattleFlowMixin._check_battle_end(fake, engine, outer)
    assert shown == [("tier", 3, 30)]
    assert fake.is_fighting is False


def test_heal_button_is_reused_for_the_same_callback(monkeypatch):
    import game.screens.arena.healmixin as mod

    class Host(mod._HealMixin):
        def _heal_all_outside(self):
            pass

    built = []
    host = Host()
    btn = SimpleNamespace(parent=object())
    host._build_heal_btn = lambda fl, cb: built.append(cb) or btn
    hb = SimpleNamespace(clear_widgets=lambda: None, add_widget=lambda w: None)
    engine = SimpleNamespace(get_hp_heal_cost=lambda fl: 0, gold=0)
    host._refresh_heal_btn(hb, [], engine, host._heal_all_outside)
    host._refresh_heal_btn(hb, [], engine, host._heal_all_outside)
    assert len(built) == 1


def test_cloud_autosync_gate(monkeypatch):
    from game.app._core import GladiatorIdleApp
    import game.app._core as core
    mgr = SimpleNamespace(is_connected=True, autosync_uploads=False)
    monkeypatch.setattr(core, "cloud_save_manager", mgr)
    app = SimpleNamespace(engine=SimpleNamespace(_load_failed=False))
    app.local_state_uploadable = lambda: GladiatorIdleApp.local_state_uploadable(app)
    gate = lambda: GladiatorIdleApp._cloud_autosync_allowed(app)
    assert not gate()                 # signed in is not consent
    mgr.autosync_uploads = True
    assert gate()
    app.engine._load_failed = True    # stand-in state after a failed load
    assert not gate()
