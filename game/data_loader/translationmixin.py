# Build: 4
"""DataLoader _TranslationMixin — overlays translated text onto loaded data."""
import os

from ._shared import _data_dir, _log


# Language of the bundled data/*.json text.
BASE_DATA_LANG = "en"


class _TranslationMixin:
    # Language the loaded text is currently in: BASE_DATA_LANG right after
    # load_all, the overlay's language after apply_translations, None while
    # an overlay is half-applied (or died half-way) — unknown, so the next
    # switch_language reloads.
    _data_lang = BASE_DATA_LANG

    def switch_language(self, lang_code, reload=False):
        """Bring the loaded data text to `lang_code`. True if data changed.

        The one way to change data language. apply_translations alone only
        overlays: it cannot take translated text back to English, so going
        from one overlay to another (or back to English) needs a fresh read
        of the bundled files first. `reload` forces that read even when the
        language already matches — a pack that just landed on disk.
        Callers re-wire models (GameEngine._wire_data) when this returns True.
        """
        if not reload and lang_code == self._data_lang:
            return False
        if reload or self._data_lang != BASE_DATA_LANG:
            self._loaded = False
            self.load_all()
        if lang_code != BASE_DATA_LANG:
            self.apply_translations(lang_code)
        return True

    def apply_translations(self, lang_code):
        """Overlay translated name/desc from data/languages/data_{lang}.json.

        Merges translated text into already-loaded data dicts in-place, so it
        assumes the data is English; use switch_language to change language.
        Falls back to original English if translation file is missing.
        """
        if lang_code == BASE_DATA_LANG:
            return
        # Bundled first, then downloaded packs — only English ships in the APK,
        # so for every other language this resolves into the packs directory.
        # A missing file is the normal state for a language the player has not
        # downloaded: the data stays English and the UI says so.
        try:
            from game.remote_content.packs import resolve
            path = resolve(f"data_{lang_code}.json")
        except Exception as exc:  # noqa: BLE001 - fall back to the bundled path
            _log.warning("[DataLoader] pack lookup failed (%s)", exc)
            path = os.path.join(_data_dir(), "languages", f"data_{lang_code}.json")
        tr = self._read_json(path) if path else None
        if not tr:
            _log.info("[DataLoader] No translation file for '%s'", lang_code)
            return
        self._data_lang = None  # mixed until the overlay below completes

        def _apply_to_list(items, section_tr, skip=()):
            for item in items:
                item_tr = section_tr.get(item.get("id", ""))
                if item_tr:
                    # "special_effect" is the per-item passive flavour line.
                    # It was already present on all 20 relics and already
                    # translated in every pack, but absent from this tuple —
                    # so those strings were loaded and then never used.
                    for field in ("name", "desc", "description", "title",
                                  "text", "special_effect"):
                        if field in skip:
                            continue
                        if field in item_tr:
                            item[field] = item_tr[field]

        def _apply_to_dict(data, section_tr):
            for key, item in data.items():
                item_tr = section_tr.get(key)
                if item_tr and isinstance(item, dict):
                    for field in ("name", "desc", "description"):
                        if field in item_tr:
                            item[field] = item_tr[field]

        # Equipment — item NAMES stay English by explicit request
        # (descriptions still get translated for flavor). Users prefer
        # seeing "Blade of Ruin", not "Клинок Погибели", so the same
        # label shows up in forge, inventory, fighter card, and log.
        _apply_to_list(self._weapons,     tr.get("weapons", {}),     skip=("name",))
        _apply_to_list(self._armor,       tr.get("armor", {}),       skip=("name",))
        _apply_to_list(self._accessories, tr.get("accessories", {}), skip=("name",))
        _apply_to_list(self._relics,      tr.get("relics", {}),      skip=("name",))
        _apply_to_list(self._achievements, tr.get("achievements", {}))
        _apply_to_list(self._enemies, tr.get("enemies", {}), skip=("name",))
        _apply_to_list(self._injuries, tr.get("injuries", {}))
        _apply_to_list(self._expeditions, tr.get("expeditions", {}))
        _apply_to_list(self._lore, tr.get("lore", {}))
        _apply_to_dict(self._enchantments, tr.get("enchantments", {}))
        _apply_to_dict(self._boss_modifiers, tr.get("boss_modifiers", {}))
        _apply_to_dict(self._mutators, tr.get("mutators", {}))

        classes_tr = tr.get("classes", {})
        for cls_id, cls_data in self._fighter_classes.items():
            cls_tr = classes_tr.get(cls_id)
            if not cls_tr:
                continue
            for field in ("name", "desc", "description"):
                if field in cls_tr:
                    cls_data[field] = cls_tr[field]
            pa_tr = cls_tr.get("passive_ability", {})
            pa = cls_data.get("passive_ability", {})
            for field in ("name", "description"):
                if field in pa_tr:
                    pa[field] = pa_tr[field]
            as_tr = cls_tr.get("active_skill", {})
            ask = cls_data.get("active_skill", {})
            for field in ("name", "description"):
                if field in as_tr:
                    ask[field] = as_tr[field]
            perks_tr = cls_tr.get("perks", {})
            for perk in cls_data.get("perk_tree", []):
                perk_tr = perks_tr.get(perk.get("id", ""))
                if perk_tr:
                    for field in ("name", "description"):
                        if field in perk_tr:
                            perk[field] = perk_tr[field]

        self._data_lang = lang_code
        _log.info("[DataLoader] Translations applied for '%s'", lang_code)
