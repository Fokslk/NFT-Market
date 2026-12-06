from __future__ import annotations

import webbrowser
from pathlib import Path
from tkinter import filedialog
from typing import TYPE_CHECKING, Optional

import customtkinter as ctk

import ui_theme as T
from accounts import coerce_api_settings
from auth import (
    check_opentele,
    default_tdata_paths,
    find_tdata_folder,
    opentele_install_hint,
)
from config import save_settings
from ui_theme import add_focus_ring
from ui_widgets import (
    AppButton,
    DialogTitleBar,
    LabeledEntry,
    SectionCard,
    SegmentedControl,
    install_window_chrome,
)

if TYPE_CHECKING:
    from app import CheapestNftMarketApp


class LoginDialog(ctk.CTkToplevel):
    # The dialog removes the native caption and draws its own title bar, so
    # CustomTkinter's dark-titlebar helper has nothing to colour. Its
    # withdraw/deiconify cycle is harmful here: resizable() schedules it 10 ms
    # after construction, and a slow __init__ can push that callback past
    # _activate(), leaving the dialog withdrawn and invisible.
    _deactivate_windows_window_header_manipulation = True

    def __init__(self, master: "CheapestNftMarketApp", settings: dict):
        super().__init__(master, fg_color=T.BG)
        self.host = master
        self.settings = dict(settings)
        self.title("Вход в аккаунт")
        self.resizable(False, False)
        self.transient(master)
        self.withdraw()
        self.protocol("WM_DELETE_WINDOW", self.destroy)
        self.bind("<Escape>", lambda _e: self.destroy())

        self._mode = "phone"
        self._dialog_scale = 1.0
        self._height_logical = 0
        self._dialog_width = 560
        self._titlebar = None
        self._chrome_hwnd = install_window_chrome(self, enable_maximize=False)
        if self._chrome_hwnd:
            self._titlebar = DialogTitleBar(self, "Вход в аккаунт", self.destroy)
            self._titlebar.pack(side="top", fill="x")

        self._build_footer()
        self.scroll = ctk.CTkScrollableFrame(
            self,
            fg_color=T.BG,
            corner_radius=0,
            scrollbar_button_color=T.BORDER,
            scrollbar_button_hover_color=T.MUTED_DARK,
        )
        self.scroll.pack(side="top", fill="both", expand=True)

        self._build_header()
        self._build_api()
        self._build_mode_switch()
        self._build_phone_tab()
        self._build_tdata_tab()
        self._switch_mode("phone")

        self.update_idletasks()
        try:
            self._dialog_scale = (
                float(ctk.ScalingTracker.get_window_scaling(self)) or 1.0
            )
        except Exception:
            self._dialog_scale = 1.0
        self._fit_to_content(place=True)
        self.after(40, self._activate)

    # ── window helpers ────────────────────────────────────────────────────
    def _set_scrollbar_visible(self, visible: bool) -> None:
        try:
            if visible:
                self.scroll._scrollbar.grid()
            else:
                self.scroll._scrollbar.grid_remove()
        except Exception:
            pass

    def _fit_to_content(self, *, place: bool = False) -> None:
        try:
            self.update_idletasks()
            scale = getattr(self, "_dialog_scale", 1.0) or 1.0
            content_height = self.scroll.winfo_reqheight()
            footer_height = self.footer.winfo_reqheight()
            footer_pad = 0
            try:
                pady = self.footer.pack_info().get("pady", 0)
                if isinstance(pady, (tuple, list)):
                    footer_pad = sum(int(value) for value in pady)
                else:
                    footer_pad = int(pady) * 2
            except Exception:
                footer_pad = 24
            title_height = (
                self._titlebar.winfo_reqheight() if self._titlebar else 0
            )
            physical_needed = (
                content_height + footer_height + footer_pad + title_height + 8
            )
            needed = int(physical_needed / scale) + 2
            work_x, work_y, work_w, work_h = T.work_area_for_window(self.master)
            work_width = int((work_w - 24) / scale)
            width = min(self._dialog_width, max(430, work_width))
            self._dialog_width = width
            available = int((work_h - 24) / scale)
            height = min(max(needed, 540), available, 820)
            viewport = (
                height * scale - title_height - footer_height - footer_pad
            )
            self._set_scrollbar_visible(content_height > viewport + 1)
            if not place and abs(height - int(self._height_logical or 0)) < 2:
                return
            self._height_logical = height
            if place:
                parent = self.master
                physical_width = round(width * scale)
                physical_height = round(height * scale)
                x = parent.winfo_rootx() + max(
                    0, (parent.winfo_width() - physical_width) // 2
                )
                y = parent.winfo_rooty() + max(
                    0, (parent.winfo_height() - physical_height) // 2
                )
                x = max(work_x + 8, min(x, work_x + work_w - physical_width - 8))
                y = max(work_y + 8, min(y, work_y + work_h - physical_height - 8))
                self.geometry(f"{width}x{height}+{int(x)}+{int(y)}")
            else:
                physical_height = round(height * scale)
                x = self.winfo_x()
                y = self.winfo_y()
                work_x, work_y, work_w, work_h = T.work_area_for_window(self)
                y = max(
                    work_y + 8,
                    min(y, work_y + work_h - physical_height - 8),
                )
                self.geometry(f"{width}x{height}+{int(x)}+{int(y)}")
        except Exception:
            pass

    def _activate(self) -> None:
        try:
            self.deiconify()
            if getattr(self.host, "_fullscreen", False):
                self.attributes("-topmost", True)
            self.lift()
            self.grab_set()
            self.focus_force()
            if self._mode == "phone":
                self.phone.focus_set()
            else:
                self.tdata_path.focus_set()
        except Exception:
            pass

    def destroy(self) -> None:
        try:
            if not getattr(self.host, "_closing", False):
                self.host._disconnect_login_client()
        except Exception:
            pass
        super().destroy()

    # ── layout ────────────────────────────────────────────────────────────
    def _build_header(self) -> None:
        header = ctk.CTkFrame(self.scroll, fg_color="transparent")
        header.pack(fill="x", padx=24, pady=(12, 8))
        ctk.CTkLabel(
            header,
            text="Подключение Telegram",
            font=T.font(18, "bold"),
            text_color=T.TEXT,
            anchor="w",
            height=26,
        ).pack(fill="x")
        ctk.CTkLabel(
            header,
            text="Войдите по номеру телефона или импортируйте tdata. "
            "Данные сохраняются только на этом компьютере.",
            font=T.font(10),
            text_color=T.MUTED,
            anchor="w",
            justify="left",
            wraplength=500,
            height=17,
        ).pack(fill="x", pady=(2, 0))

    def _build_api(self) -> None:
        card = SectionCard(
            self.scroll,
            "API Telegram",
            "Нужны для входа по номеру. Для импорта tdata их можно оставить пустыми.",
            compact=True,
        )
        card.pack(fill="x", padx=24, pady=(0, 8))
        body = card.body
        body.grid_columnconfigure(0, weight=1, uniform="api")
        body.grid_columnconfigure(1, weight=1, uniform="api")

        self.api_id = LabeledEntry(body, "api_id", "например 12345678")
        self.api_id.grid(row=0, column=0, sticky="ew", padx=(0, 8))
        self.api_hash = LabeledEntry(body, "api_hash", "строка с my.telegram.org")
        self.api_hash.grid(row=0, column=1, sticky="ew", padx=(8, 0))
        if self.settings.get("api_id"):
            self.api_id.insert(0, str(self.settings["api_id"]))
        if self.settings.get("api_hash"):
            self.api_hash.insert(0, str(self.settings["api_hash"]))

        ctk.CTkButton(
            body,
            text="Получить api_id и api_hash на my.telegram.org",
            image=T.icon("arrow-up-right", 12, T.INFO),
            compound="left",
            height=24,
            corner_radius=5,
            font=T.font(9),
            fg_color="transparent",
            hover_color=T.CARD_HOVER,
            text_color=T.INFO,
            anchor="w",
            command=lambda: webbrowser.open("https://my.telegram.org/apps"),
        ).grid(row=1, column=0, columnspan=2, sticky="w", pady=(8, 0))

    def _build_mode_switch(self) -> None:
        holder = ctk.CTkFrame(self.scroll, fg_color="transparent")
        holder.pack(fill="x", padx=24, pady=(4, 8))
        self.mode_switch = SegmentedControl(
            holder,
            [("phone", "Телефон"), ("tdata", "tdata")],
            self._switch_mode,
            height=34,
        )
        self.mode_switch.pack(fill="x")

    def _build_phone_tab(self) -> None:
        card = SectionCard(
            self.scroll,
            "Вход по номеру",
            "Код придёт в Telegram. Если включена двухэтапная проверка, "
            "понадобится облачный пароль.",
            compact=True,
        )
        self.phone_frame = card
        card.pack(fill="x", padx=24)
        body = card.body
        body.grid_columnconfigure(0, weight=1, uniform="phonefields")
        body.grid_columnconfigure(1, weight=1, uniform="phonefields")

        phone_row = ctk.CTkFrame(body, fg_color="transparent")
        phone_row.grid(row=0, column=0, columnspan=2, sticky="ew")
        phone_row.grid_columnconfigure(0, weight=1)
        self.phone = LabeledEntry(phone_row, "Номер телефона", "+7 999 123-45-67")
        self.phone.grid(row=0, column=0, sticky="ew", padx=(0, 8))
        self.btn_send_code = AppButton(
            phone_row,
            "Отправить код",
            self._on_send_code,
            variant="secondary",
            width=132,
            height=34,
            font_size=9,
        )
        self.btn_send_code.grid(row=0, column=1, sticky="s")

        self.code = LabeledEntry(body, "Код из Telegram", "12345")
        self.code.grid(row=1, column=0, sticky="ew", pady=(10, 0), padx=(0, 8))
        self.cloud_password = LabeledEntry(
            body,
            "Облачный пароль (2FA)",
            "если включена",
            show="•",
        )
        self.cloud_password.grid(row=1, column=1, sticky="ew", pady=(10, 0), padx=(8, 0))
        self.btn_sign_in = AppButton(
            body,
            "Войти",
            self._on_phone_sign_in,
            variant="primary",
            icon_name="chevron-right",
            icon_size=13,
            height=34,
            font_size=10,
            bold=True,
            state="disabled",
        )
        self.btn_sign_in.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(12, 0))

        self.phone.bind("<Return>", lambda _e: self._on_send_code())
        self.code.bind("<Return>", lambda _e: self._on_phone_sign_in())
        self.cloud_password.bind("<Return>", lambda _e: self._on_phone_sign_in())
        for button in (self.btn_send_code, self.btn_sign_in):
            add_focus_ring(button)

    def _build_tdata_tab(self) -> None:
        card = SectionCard(
            self.scroll,
            "Импорт tdata",
            "Telegram Desktop, AyuGram или Augram. Перед импортом полностью "
            "закройте клиент.",
            compact=True,
        )
        self.tdata_frame = card
        card.pack(fill="x", padx=24)
        card.pack_forget()
        body = card.body
        body.grid_columnconfigure(0, weight=1)

        ok, error = check_opentele()
        status_row = ctk.CTkFrame(body, fg_color="transparent")
        status_row.grid(row=0, column=0, sticky="ew")
        ctk.CTkLabel(
            status_row,
            text="",
            image=T.icon(
                "check-circle" if ok else "alert",
                14,
                T.SUCCESS if ok else T.DANGER,
            ),
            width=18,
        ).pack(side="left", padx=(0, 6))
        status_text = "tdata: готово" if ok else f"tdata: {error}"
        self._tdata_status = ctk.CTkLabel(
            status_row,
            text=status_text,
            font=T.font(10, "bold"),
            text_color=T.SUCCESS if ok else T.DANGER,
            anchor="w",
            justify="left",
            wraplength=440,
            height=16,
        )
        self._tdata_status.pack(side="left", fill="x", expand=True)
        if not ok:
            ctk.CTkLabel(
                body,
                text="Установите PyQt5, TgCryptoX и opentele: "
                + opentele_install_hint(),
                font=T.font(9),
                text_color=T.MUTED,
                anchor="w",
                justify="left",
                wraplength=460,
                height=15,
            ).grid(row=1, column=0, sticky="ew", pady=(4, 0))

        path_row = ctk.CTkFrame(body, fg_color="transparent")
        path_row.grid(row=2, column=0, sticky="ew", pady=(10, 0))
        path_row.grid_columnconfigure(0, weight=1)
        self.tdata_path = LabeledEntry(
            path_row,
            "Папка tdata",
            r"C:\Users\…\AppData\Roaming\Telegram Desktop\tdata",
        )
        self.tdata_path.grid(row=0, column=0, sticky="ew", padx=(0, 8))
        ctk.CTkButton(
            path_row,
            text="Обзор…",
            width=80,
            height=34,
            corner_radius=T.RADIUS,
            font=T.font(9),
            fg_color="transparent",
            hover_color=T.CARD_HOVER,
            border_width=1,
            border_color=T.BORDER_SOFT,
            text_color=T.TEXT_SOFT,
            command=self._browse_tdata,
        ).grid(row=0, column=1, sticky="s")

        defaults = default_tdata_paths()
        if defaults:
            self.tdata_path.insert(0, str(defaults[0]))

        self.btn_tdata = AppButton(
            body,
            "Войти через tdata",
            self._on_tdata_login,
            variant="primary",
            icon_name="folder",
            icon_size=13,
            height=34,
            font_size=10,
            bold=True,
        )
        self.btn_tdata.grid(row=3, column=0, sticky="ew", pady=(12, 0))
        add_focus_ring(self.btn_tdata)

    def _build_footer(self) -> None:
        self.footer = footer = ctk.CTkFrame(self, fg_color=T.BG)
        footer.pack(side="bottom", fill="x", padx=24, pady=(8, 12))
        footer.grid_columnconfigure(0, weight=1)
        ctk.CTkFrame(
            footer, height=1, fg_color=T.BORDER_SOFT, corner_radius=0
        ).place(relx=0, rely=0, relwidth=1.0, anchor="nw")
        inner = ctk.CTkFrame(footer, fg_color="transparent")
        inner.pack(fill="x", pady=(8, 0))
        inner.grid_columnconfigure(0, weight=1)
        self.status = ctk.CTkLabel(
            inner,
            text="",
            font=T.font(10),
            text_color=T.MUTED,
            anchor="w",
            justify="left",
            wraplength=390,
            height=17,
        )
        self.status.grid(row=0, column=0, sticky="w")
        close = AppButton(
            inner,
            "Закрыть",
            self.destroy,
            variant="secondary",
            width=96,
            height=32,
            font_size=9,
        )
        close.grid(row=0, column=1, sticky="e", padx=(12, 0))
        add_focus_ring(close)

    def _switch_mode(self, mode: str) -> None:
        mode = mode if mode in ("phone", "tdata") else "phone"
        self._mode = mode
        try:
            self.mode_switch.set(mode)
        except Exception:
            pass
        if mode == "tdata":
            self.phone_frame.pack_forget()
            self.tdata_frame.pack(fill="x", padx=24, pady=(0, 4))
        else:
            self.tdata_frame.pack_forget()
            self.phone_frame.pack(fill="x", padx=24, pady=(0, 4))
        try:
            self.scroll._parent_canvas.yview_moveto(0.0)
        except Exception:
            pass
        self.after_idle(self._fit_to_content)

    # ── actions ───────────────────────────────────────────────────────────
    def _set_tdata(self, path: Path) -> None:
        self.tdata_path.delete(0, "end")
        self.tdata_path.insert(0, str(path))

    def _browse_tdata(self) -> None:
        folder = filedialog.askdirectory(title="Выберите папку tdata", parent=self)
        if folder:
            self._set_tdata(Path(folder))

    def _read_credentials(self, require_api: bool = True) -> Optional[dict]:
        data = dict(self.host.settings)
        raw_id = self.api_id.get().strip()
        raw_hash = self.api_hash.get().strip()

        if not raw_id and not raw_hash:
            if require_api:
                self._field_error(
                    self.api_id,
                    "Заполните api_id и api_hash с my.telegram.org/apps "
                    "или войдите через вкладку tdata.",
                )
                return None
            return data

        if require_api or raw_id or raw_hash:
            if not raw_id:
                self._field_error(
                    self.api_id, "Укажите api_id — число с my.telegram.org/apps."
                )
                return None
            if not raw_hash:
                self._field_error(
                    self.api_hash, "Укажите api_hash — строку с my.telegram.org/apps."
                )
                return None
            try:
                data["api_id"] = int(raw_id)
            except ValueError:
                self._field_error(
                    self.api_id, "api_id должен быть числом, без пробелов и букв."
                )
                return None
            data["api_hash"] = raw_hash

        try:
            data = coerce_api_settings(data)
        except ValueError as exc:
            self._set_status(str(exc), error=True)
            return None

        try:
            save_settings(data)
        except OSError as exc:
            self._set_status(f"Не удалось сохранить настройки: {exc}", error=True)
            return None
        return data

    def _set_status(self, text: str, error: bool = False) -> None:
        try:
            self.status.configure(text=text, text_color=T.DANGER if error else T.MUTED)
        except Exception:
            pass

    def _field_error(self, widget, text: str) -> None:
        self._set_status(text, error=True)
        try:
            widget.configure(border_color=T.DANGER)
            widget.focus_set()
            self.after(2200, lambda: self._reset_border(widget))
        except Exception:
            pass

    @staticmethod
    def _reset_border(widget) -> None:
        try:
            widget.configure(border_color=T.BORDER_SOFT)
        except Exception:
            pass

    def _on_send_code(self) -> None:
        settings = self._read_credentials()
        if not settings:
            return
        phone = self.phone.get().strip()
        if not phone:
            self._field_error(self.phone, "Укажите номер телефона в формате +7…")
            return

        self.btn_send_code.configure(state="disabled")
        self._set_status("Отправляем код в Telegram…")

        def on_ok(_normalized: str) -> None:
            try:
                self.btn_send_code.configure(state="normal")
                self.btn_sign_in.set_variant("primary")
                self.btn_sign_in.configure(state="normal")
                self._set_status("Код отправлен. Введите его и нажмите «Войти».")
                self.code.focus_set()
            except Exception:
                pass

        def on_err(msg: str) -> None:
            try:
                self.btn_send_code.configure(state="normal")
                self._set_status(msg, error=True)
            except Exception:
                pass

        self.host.send_login_code(settings, phone, on_ok, on_err)

    def _on_phone_sign_in(self) -> None:
        settings = self._read_credentials()
        if not settings:
            return
        code = self.code.get().strip()
        if not code:
            self._field_error(self.code, "Введите код из Telegram.")
            return

        self.btn_sign_in.configure(state="disabled")
        self._set_status("Входим…")

        def on_ok(name: str) -> None:
            try:
                self._set_status(f"Вошли как {name}")
                self.after(180, self.destroy)
            except Exception:
                pass

        def on_err(msg: str) -> None:
            try:
                self.btn_sign_in.configure(state="normal")
                self._set_status(msg, error=True)
            except Exception:
                pass

        self.host.complete_phone_login(
            settings,
            code,
            self.cloud_password.get(),
            on_ok,
            on_err,
        )

    def _on_tdata_login(self) -> None:
        ok, error = check_opentele()
        if not ok:
            self._set_status(
                f"tdata недоступен: {error}. {opentele_install_hint()}",
                error=True,
            )
            return

        settings = self._read_credentials(require_api=False)
        if settings is None:
            return
        raw = self.tdata_path.get().strip()
        if not raw:
            self._field_error(self.tdata_path, "Укажите путь к папке tdata.")
            return
        try:
            find_tdata_folder(Path(raw))
        except ValueError as exc:
            self._field_error(self.tdata_path, str(exc))
            return

        self.btn_tdata.configure(state="disabled")
        self._set_status("Импорт tdata…")

        def on_ok(name: str) -> None:
            try:
                self._set_status(f"Вошли как {name}")
                self.after(180, self.destroy)
            except Exception:
                pass

        def on_err(msg: str) -> None:
            try:
                self.btn_tdata.configure(state="normal")
                self._set_status(msg, error=True)
            except Exception:
                pass

        self.host.login_from_tdata_path(settings, raw, on_ok, on_err)
