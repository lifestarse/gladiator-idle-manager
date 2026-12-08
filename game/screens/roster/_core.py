# Build: 8
"""RosterScreen core — lifecycle + small methods."""
from ._screen_imports import *  # noqa: F401,F403
from ._screen_imports import _roster_callbacks, _perk_callbacks  # underscore names skipped by `import *`
from .hiremixin import _HireMixin
from .injuriesmixin import _InjuriesMixin
from .fighterdetailmixin import _FighterDetailMixin
from .perksmixin import _PerksMixin
from .fighterbuildmixin import _FighterBuildMixin
from .equipmentbuildmixin import _EquipmentBuildMixin
from .actionsbuildmixin import _ActionsBuildMixin
from .skillsmixin import _SkillsMixin
from .classdetailmixin import _ClassDetailMixin


class RosterScreen(BaseScreen, _HireMixin, _InjuriesMixin, _FighterDetailMixin, _PerksMixin, _FighterBuildMixin, _EquipmentBuildMixin, _ActionsBuildMixin, _SkillsMixin, _ClassDetailMixin):
    gladiators_data = ListProperty()

    graveyard_text = StringProperty("")

    hire_cost_text = StringProperty("")

    hire_enabled = StringProperty("true")

    heal_all_text = StringProperty("")

    heal_all_enabled = StringProperty("false")

    has_injuries = StringProperty("false")

    detail_index = NumericProperty(-1)

    roster_view = StringProperty("list")  # "list", "detail", "hire", "class_detail"

    roster_tab = StringProperty("active")  # "active" (in formation) or "bench" (benched + dead)

    tab_active_text = StringProperty("")
    tab_bench_text = StringProperty("")

    perk_view = BooleanProperty(False)

    # Sub-page markers that live beside roster_view (see _reset_subviews).
    _injuries_list_idx = -1

    _injury_detail = None  # (injury_id, fighter_idx) while its page is open

    _class_detail_id = None

    _entered_with_detail = False

    _pending_state = None

    def get_nav_state(self):
        """Snapshot current view for navigation stack."""
        return {
            'roster_view': self.roster_view,
            'detail_index': self.detail_index,
            'perk_view': self.perk_view,
        }

    def restore_nav_state(self, state):
        """Restore view from navigation stack — on_enter will use this."""
        self._pending_state = state

    def _reset_subviews(self):
        """Close every sub-page marker: perk tree, injuries list/detail, class detail.

        They sit beside roster_view, and on_back_pressed and the KV
        perk/detail swap read them first. Every entry to the list or to a
        page calls this, so a page left any other way than Back (NavBar,
        heal-all, dismiss) cannot keep steering Back or show its stale
        content over the next fighter's detail.
        """
        self.perk_view = False
        self._injuries_list_idx = -1
        self._injury_detail = None
        self._class_detail_id = None

    def on_enter(self):
        _roster_callbacks['show_detail'] = self.show_fighter_detail
        _roster_callbacks['dismiss'] = self.dismiss
        # Perk tree RV dispatch (tier toggle + unlock) — module-level dict
        # so the viewclass pool doesn't need a back-ref to this screen.
        _perk_callbacks['toggle_tier'] = self._on_perk_tier_toggle
        _perk_callbacks['unlock'] = self._on_perk_unlock
        state = self._pending_state
        self._pending_state = None
        self._entered_with_detail = False
        self._reset_subviews()
        # `_return_to_list` flag means this entry is a RETURN from forge
        # back to a detail view the user was already on (auto-equip flow).
        # Back should unwind to the list instead of skipping to whatever
        # is below Roster in the nav history.
        return_to_list = state.get('_return_to_list', False) if state else False
        if state:
            idx = state.get('detail_index', -1)
            view = state.get('roster_view', 'list')
            if view == "skills" and idx >= 0:
                self._entered_with_detail = not return_to_list
                self._show_skills_view(idx)
                return
            if idx >= 0:
                self._entered_with_detail = not return_to_list
                self.show_fighter_detail(idx)
                if state.get('perk_view'):
                    self._show_perk_tree(idx)
                return
            if view == "hire":
                self._entered_with_detail = not return_to_list
                self.roster_view = "hire"
                self.detail_index = -1
                self._show_hire_view()
                return
        self.close_detail()

    def refresh(self):
        """BaseScreen per-tick entry point."""
        self.refresh_roster()

    def refresh_roster(self):
        engine = App.get_running_app().engine
        # _roster_key below is complete; a per-tick wipe would defeat it.
        self._update_top_bar(invalidate_caches=False)
        deaths = engine.total_deaths
        self.graveyard_text = t("fallen", n=deaths) if deaths > 0 else ""
        hire_cost = engine.hire_cost
        hire_affordable = engine.gold >= hire_cost
        heal_cost = engine.heal_all_injuries_cost()
        heal_affordable = engine.gold >= heal_cost
        # Fast path: skip when nothing the list shows has changed. The key
        # covers every field a roster row renders (RosterCardView), the sort
        # order (attack), the tab counters and the hire / heal-all buttons.
        roster_key = tuple(
            (f.name, f.fighter_class, f.level, f.hp, f.max_hp, f.alive,
             f.injury_count, f.on_expedition, f.is_active, f.attack,
             f.unused_points, f.perk_points, f.stamina, f.fatigue,
             i == engine.active_fighter_idx)
            for i, f in enumerate(engine.fighters)
        )
        full_key = (roster_key, hire_cost, hire_affordable, heal_cost,
                    heal_affordable, self.roster_tab, get_language())
        if not self._needs_rebuild(self, '_roster_key', full_key):
            return

        def _in_active_tab(f):
            return f.alive and f.is_active
        active_count = sum(1 for f in engine.fighters if _in_active_tab(f))
        bench_count = len(engine.fighters) - active_count
        self.tab_active_text = t("tab_active", n=active_count)
        self.tab_bench_text = t("tab_bench", n=bench_count)

        if self.roster_tab == "active":
            visible = [(i, f) for i, f in enumerate(engine.fighters) if _in_active_tab(f)]
        else:
            visible = [(i, f) for i, f in enumerate(engine.fighters) if not _in_active_tab(f)]
        # Sort: living before dead, then by combat power (attack) desc.
        visible.sort(key=lambda pair: (not pair[1].alive, -pair[1].attack))

        self.gladiators_data = [
            {
                "name": f.name, "level": f.level,
                "fighter_class": f.fighter_class,
                "fighter_class_name": f.class_name,
                "str": f.strength, "agi": f.agility, "vit": f.vitality,
                "unused_points": f.unused_points,
                "atk": f.attack, "def": f.defense, "hp": f.max_hp,
                "current_hp": f.hp,
                "crit": f.crit_chance, "dodge": f.dodge_chance,
                "cost": f.upgrade_cost,
                "index": i, "active": i == engine.active_fighter_idx,
                "alive": f.alive, "injuries": f.injury_count, "kills": f.kills,
                "perk_points": f.perk_points,
                "death_chance": f.death_chance,
                "on_expedition": f.on_expedition,
                "is_active": f.is_active,
                "stamina": f.stamina,
                "fatigue": f.fatigue,
                "exhausted": f.is_exhausted,
                "weapon": f.equipment.get("weapon"),
                "armor": f.equipment.get("armor"),
                "accessory": f.equipment.get("accessory"),
                "relic": f.equipment.get("relic"),
            }
            for i, f in visible
        ]
        self.hire_cost_text = t("recruit_btn", cost=fmt_num(hire_cost))
        self.hire_enabled = "true" if hire_affordable else "false"
        has_injuries = heal_cost > 0
        can_afford = heal_affordable and has_injuries
        self.heal_all_text = t("heal_all_injuries_cost", cost=fmt_num(heal_cost)) if has_injuries else t("heal_all_injuries")
        self.heal_all_enabled = "true" if can_afford else "false"
        self.has_injuries = "true" if has_injuries else "false"
        refresh_roster_grid(self)

    def set_roster_tab(self, tab):
        if tab not in ("active", "bench") or self.roster_tab == tab:
            return
        self.roster_tab = tab
        self.refresh_roster()

    _CLASS_COLORS = {
        "mercenary": ACCENT_GREEN, "assassin": ACCENT_RED, "tank": ACCENT_BLUE,
        "berserker": ACCENT_RED, "retiarius": ACCENT_CYAN, "medicus": ACCENT_PURPLE,
    }

    def dismiss(self, index):
        engine = App.get_running_app().engine
        # The roster list is shared with the async script worker.
        with engine.state_lock:
            engine.dismiss_dead(index)
        self.refresh_roster()

    def on_back_pressed(self):
        if self._injury_detail:
            self._back_from_injury()
            return True
        if self._injuries_list_idx >= 0:
            self.show_fighter_detail(self._injuries_list_idx)
            return True
        if self.perk_view:
            self.perk_view = False
            self.show_fighter_detail(self.detail_index)
            return True
        if self.roster_view == "skills":
            self.show_fighter_detail(self.detail_index)
            return True
        if self.roster_view == "class_detail":
            self._back_to_hire()
            return True
        if self.roster_view != "list":
            if self._entered_with_detail:
                # Entered roster directly into detail from another screen — go back there
                self.close_detail()
                return False  # let go_back() pop history → previous screen
            self.close_detail()
            return True
        return False
