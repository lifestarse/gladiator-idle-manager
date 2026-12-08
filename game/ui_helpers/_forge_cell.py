# Build: 8
"""ForgeCardView — forge grid cell (RecycleView viewclass)."""
from ._imports import *  # noqa: F401,F403
from ._item_cell import ITEM_INFO_CARD_H, ItemInfoCardMixin
from ._layouts import _bind_long_tap

_FORGE_ICON_SIZE = dp(44)
_FORGE_BUY_BTN_H = dp(32)
_FORGE_ROW_SPACING = dp(4)
# Row height: info card + spacing + buy button, with a little slack. Must
# match the default_size of forge_rv in kv/forge_screen.kv.
_FORGE_CELL_H = dp(114)


class ForgeCardView(ItemInfoCardMixin, RecycleDataViewBehavior, BoxLayout):
    """RecycleView viewclass for forge shop cards."""

    def __init__(self, **kwargs):
        kwargs.setdefault('orientation', 'vertical')
        kwargs.setdefault('size_hint_y', None)
        kwargs.setdefault('height', _FORGE_CELL_H)
        kwargs.setdefault('spacing', _FORGE_ROW_SPACING)
        super().__init__(**kwargs)
        self._iid = ''
        self._forge_screen = None

        # --- Info card: item sprite | text column ---
        self.add_widget(self._build_item_info(
            _FORGE_ICON_SIZE, size_hint_y=None, height=ITEM_INFO_CARD_H))

        self._buy_btn = MinimalButton(
            font_size=11, size_hint_y=None, height=_FORGE_BUY_BTN_H,
            icon_source="sprites/icons/ic_gold.png",
        )
        self._buy_btn.bind(on_release=self._on_buy_press)
        self.add_widget(self._buy_btn)

        # Tap on info card → open item detail
        _bind_long_tap(self._info, lambda w: self._on_info_tap())

    def refresh_view_attrs(self, rv, index, data):
        """Called by RecycleView when this instance should display new data.
        Do NOT call super — that would auto-setattr all data keys."""
        self._iid = data.get('iid', '')
        self._forge_screen = data.get('_forge')
        rcolor = self._refresh_item_info(data)

        affordable = data.get('affordable', False)
        self._buy_btn.text = data.get('buy_text', '')
        self._buy_btn.btn_color = rcolor if affordable else list(BTN_DISABLED)
        self._buy_btn.text_color = list(BG_DARK) if affordable else list(TEXT_MUTED)

    def _on_buy_press(self, inst):
        if self._forge_screen and self._iid:
            self._forge_screen.buy(self._iid)

    def _on_info_tap(self):
        """Shop tap always shows the pristine shop preview — even if the
        player already owns a (possibly upgraded/enchanted) copy. The
        upgraded inventory copy is accessible from the ИНВЕНТАРЬ tab."""
        from kivy.app import App
        app = App.get_running_app()
        item = next(
            (i for i in app.engine.get_forge_items() if i['id'] == self._iid),
            None,
        )
        if item:
            app.open_shop_preview(item)
