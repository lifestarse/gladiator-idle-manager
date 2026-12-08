# Build: 10
"""MoreScreen _CloudMixin — extracted from monolithic screen."""
from ._screen_imports import *  # noqa: F401,F403
from ._screen_imports import _m  # underscore names skipped by star-import


class _CloudMixin:
    def cloud_sign_in(self):
        if cloud_save_manager.is_connected:
            return
        def on_success():
            self.cloud_status = t("cloud_connected")
            self.refresh_more()
            self._auto_sync_on_login()
        def on_failure(error_key):
            # error_key is a localization key from cloud_save.classify_signin_error
            # (e.g. "cloud_err_cancelled"). Show a clear popup with Retry so the
            # user knows what happened and how to recover.
            msg = t(error_key) if error_key.startswith("cloud_err_") else error_key
            self.cloud_status = msg
            self._show_signin_error(msg)
        cloud_save_manager.sign_in(on_success, on_failure)

    @staticmethod
    def _has_local_progress(engine) -> bool:
        """True if the local save holds progress worth confirming before a
        cloud load would replace it. A brand-new / untouched starting save
        returns False (nothing to lose → adopt cloud silently)."""
        if getattr(engine, "_is_first_launch", False):
            return False
        return bool(
            getattr(engine, "total_wins", 0)
            or getattr(engine, "total_gold_earned", 0)
            or getattr(engine, "diamonds", 0)
            or getattr(engine, "arena_tier", 1) > 1
            or getattr(engine, "run_number", 1) > 1
            or len(getattr(engine, "fighters", [])) > 1
        )

    def _adopt_cloud(self, result):
        """Replace local state with the downloaded cloud save (shared App
        path, see GladiatorIdleApp.adopt_cloud_save) and report the outcome.
        The conscious-sync flag is persisted so auto-backup resumes on every
        future launch without asking again."""
        adopted = App.get_running_app().adopt_cloud_save(result)
        self.refresh_more()
        self.cloud_status = t("cloud_loaded") if adopted else t("save_blocked_toast")

    def _upload_blocked(self):
        """True (and says so on the status line) while the local state may
        not go to the cloud — see GladiatorIdleApp.local_state_uploadable."""
        if App.get_running_app().local_state_uploadable():
            return False
        self.cloud_status = t("save_blocked_toast")
        return True

    def _auto_sync_on_login(self):
        engine = App.get_running_app().engine
        self.cloud_status = t("sync") + "..."
        def on_done(success, result):
            if success and isinstance(result, dict):
                # A cloud save exists. NEVER auto-overwrite it, and never
                # silently discard local progress. If there is nothing to
                # lose, adopt the cloud; otherwise ask before replacing
                # local — and if the user declines, leave BOTH copies
                # untouched (autosync stays off, so local won't stream up
                # over the cloud either).
                if not self._has_local_progress(engine):
                    self._adopt_cloud(result)
                else:
                    self._confirm_action(
                        t("confirm_load_from_cloud"),
                        lambda r=result: self._adopt_cloud(r),
                    )
                    self.cloud_status = t("signed_in_as",
                                          email=cloud_save_manager.user_email)
            elif not success and result == NO_CLOUD_SAVE:
                # No cloud save yet — creating one from local is not an
                # overwrite, so it's safe to seed it and start syncing up
                # (unless the local state is a stand-in after a failed load).
                if self._upload_blocked():
                    return
                engine.cloud_sync_enabled = True
                cloud_save_manager.enable_autosync_uploads()
                save_data = engine.save()  # persist the flag + get the dict
                cloud_save_manager.upload_save(save_data, self._on_initial_upload)
            else:
                self.cloud_status = t("signed_in_as", email=cloud_save_manager.user_email)
        cloud_save_manager.download_save(on_done)

    def _on_initial_upload(self, success, msg):
        self.cloud_status = t("signed_in_as", email=cloud_save_manager.user_email)
        App.get_running_app().engine._ui_dirty = True
        self.refresh_more()

    def cloud_sign_out(self):
        # Signing out ends this device's sync relationship. Kept on, the
        # next sign-in (maybe another account, or the same one after the
        # cloud moved on elsewhere) would resume auto-upload over that
        # cloud save without the login confirmation.
        engine = App.get_running_app().engine
        if engine.cloud_sync_enabled:
            engine.cloud_sync_enabled = False
            engine.save_async()
        def on_done():
            self.refresh_more()
        cloud_save_manager.sign_out(on_done)

    def cloud_upload(self):
        self._confirm_action(
            t("confirm_save_to_cloud"),
            self._do_cloud_upload,
        )

    def _do_cloud_upload(self):
        engine = App.get_running_app().engine
        if self._upload_blocked():
            return
        # Explicit user action → this device owns the cloud from now on,
        # so persist the decision and let autosave keep it in sync.
        engine.cloud_sync_enabled = True
        save_data = engine.save()
        self.cloud_status = t("upload") + "..."
        cloud_save_manager.enable_autosync_uploads()
        def on_done(success, msg):
            self.cloud_status = t("cloud_uploaded") if success else t("cloud_failed", reason=msg)
        cloud_save_manager.upload_save(save_data, on_done)

    def cloud_download(self):
        self._confirm_action(
            t("confirm_load_from_cloud"),
            self._do_cloud_download,
        )

    def _do_cloud_download(self):
        self.cloud_status = t("download") + "..."
        def on_done(success, result):
            if success and isinstance(result, dict):
                # Reload in place — NO app restart. The old _restart_app()
                # called activity.finish() but the relaunch Intent fired
                # unreliably on Android, so the app just closed after a
                # successful download. _adopt_cloud refreshes the UI live
                # (same path the login flow already uses).
                self._adopt_cloud(result)
            else:
                self.cloud_status = t("cloud_failed", reason=result)
        cloud_save_manager.download_save(on_done)

    def _show_signin_error(self, message):
        """Popup explaining a Google sign-in failure with a Retry button."""
        content = BoxLayout(orientation="vertical", spacing=dp(12), padding=dp(16))
        msg_lbl = AutoShrinkLabel(
            text=message, font_size="11sp", color=TEXT_PRIMARY,
            halign="center", valign="middle",
            size_hint_y=1,
        )
        bind_text_wrap(msg_lbl)
        content.add_widget(msg_lbl)
        btn_row = BoxLayout(size_hint_y=None, height=dp(46), spacing=dp(12))
        popup = Popup(
            title=t("cloud_err_title"),
            content=content,
            size_hint=(0.88, 0.40),
            background_color=popup_color(BG_CARD),
            title_color=popup_color(ACCENT_RED),
            separator_color=popup_color(ACCENT_RED),
            auto_dismiss=True,
        )
        cancel_btn = MinimalButton(
            text=t("cancel"), btn_color=TEXT_SECONDARY, font_size=11,
        )
        cancel_btn.bind(on_press=lambda *a: popup.dismiss())
        retry_btn = MinimalButton(
            text=t("retry"), btn_color=ACCENT_GREEN, text_color=BG_DARK,
            font_size=11,
        )
        def _on_retry(*a):
            popup.dismiss()
            self.cloud_sign_in()
        retry_btn.bind(on_press=_on_retry)
        btn_row.add_widget(cancel_btn)
        btn_row.add_widget(retry_btn)
        content.add_widget(btn_row)
        popup.open()

    def _confirm_action(self, message, on_confirm):
        content = BoxLayout(orientation="vertical", spacing=dp(12), padding=dp(16))
        msg_lbl = AutoShrinkLabel(
            text=message, font_size="11sp", color=TEXT_SECONDARY,
            halign="center", valign="middle",
            size_hint_y=1,
        )
        bind_text_wrap(msg_lbl)
        content.add_widget(msg_lbl)
        btn_row = BoxLayout(size_hint_y=None, height=dp(46), spacing=dp(12))
        popup = Popup(
            title=t("cloud_save"),
            content=content,
            size_hint=(0.88, 0.35),
            background_color=popup_color(BG_CARD),
            title_color=popup_color(ACCENT_GOLD),
            separator_color=popup_color(ACCENT_GOLD),
            auto_dismiss=True,
        )
        cancel_btn = MinimalButton(
            text=t("cancel"), btn_color=TEXT_SECONDARY, font_size=11,
        )
        cancel_btn.bind(on_press=lambda *a: popup.dismiss())
        confirm_btn = MinimalButton(
            text=t("confirm"), btn_color=ACCENT_GREEN, text_color=BG_DARK,
            font_size=11,
        )
        def _on_confirm(*a):
            popup.dismiss()
            on_confirm()
        confirm_btn.bind(on_press=_on_confirm)
        btn_row.add_widget(cancel_btn)
        btn_row.add_widget(confirm_btn)
        content.add_widget(btn_row)
        popup.open()
