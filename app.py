from __future__ import annotations

import argparse
import asyncio
import os
import queue
import threading
import webbrowser
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeoutError
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, Dict, List, Optional

import customtkinter as ctk
from telethon import TelegramClient
from telethon.errors import PhoneCodeExpiredError, PhoneCodeInvalidError

import ui_theme as T
from accounts import (
    account_label,
    clear_phone_login_session,
    clear_tdata_import_session,
    coerce_api_settings,
    finalize_login,
    find_account,
    get_active_account,
    get_active_account_id,
    list_accounts,
    make_client,
    make_phone_login_client,
    migrate_legacy_session,
    remove_account,
    set_active_account,
)
from auth import connect_authorized, login_from_tdata, send_phone_code, sign_in_with_code
from config import APP_DIR, load_settings, save_settings
from gift_media import download_gift_thumbnail, path_to_ctk_image
from login_dialog import LoginDialog
from market_purchase import buy_resale_gift, format_purchase_error
from market_scanner import MarketEntry, MarketScanner, format_stars
from ui_widgets import (
    AccountRow,
    AccountSelector,
    AppButton,
    EmptyState,
    GiftCard,
    GiftListHeader,
    IconButton,
    LabeledEntry,
    NavButton,
    SearchField,
    SectionCard,
    SegmentedControl,
    StatsStrip,
    TitleBar,
    Toast,
    ToggleRow,
    ask_confirm,
    get_window_rect,
    install_window_chrome,
    is_window_maximized,
    market_density_for_width,
    market_metrics,
    refresh_window_chrome,
    set_market_density,
    set_window_rect,
    set_window_fullscreen_rect,
    toggle_window_maximized,
)


class AsyncRunner:
    """Один постоянный event loop в фоновом потоке для всего Telethon."""

    def __init__(self) -> None:
        self.loop = asyncio.new_event_loop()
        self._thread = threading.Thread(
            target=self._run, name="market-async-loop", daemon=True
        )
        self._thread.start()

    def _run(self) -> None:
        asyncio.set_event_loop(self.loop)
        try:
            self.loop.run_forever()
        finally:
            try:
                pending = asyncio.all_tasks(self.loop)
                for task in pending:
                    task.cancel()
                if pending:
                    self.loop.run_until_complete(
                        asyncio.gather(*pending, return_exceptions=True)
                    )
            except Exception:
                pass
            finally:
                self.loop.close()

    def run(self, coro, timeout: Optional[float] = None):
        future = asyncio.run_coroutine_threadsafe(coro, self.loop)
        try:
            return future.result(timeout)
        except FutureTimeoutError:
            future.cancel()
            raise

    def stop(self) -> None:
        if self.loop.is_closed():
            return
        try:
            self.loop.call_soon_threadsafe(self.loop.stop)
        except RuntimeError:
            return
        self._thread.join(timeout=3)


def _plural_lots(count: int) -> str:
    mod10 = count % 10
    mod100 = count % 100
    if mod10 == 1 and mod100 != 11:
        return "ЛОТ"
    if 2 <= mod10 <= 4 and not 12 <= mod100 <= 14:
        return "ЛОТА"
    return "ЛОТОВ"


class CheapestNftMarketApp(ctk.CTk):
    def __init__(
        self,
        *,
        demo: bool = False,
        no_connect: bool = False,
        initial_view: str = "market",
        screenshot: Optional[str] = None,
    ) -> None:
        self.settings: Dict[str, Any] = migrate_legacy_session(load_settings())
        T.apply_theme(str(self.settings.get("appearance_mode") or "system"))
        ctk.set_appearance_mode(T.RESOLVED_THEME)
        super().__init__(fg_color=T.BG)
        T.configure_fonts(self)
        self.title(f"{T.APP_NAME} — PC")
        self.minsize(840, 560)
        try:
            self.attributes("-alpha", 0.0)
        except Exception:
            pass
        self._center_main_window()

        self.client: Optional[TelegramClient] = None
        self.entries: List[MarketEntry] = []

        self._async = AsyncRunner()
        self._executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="thumbs")
        self._ui_queue: "queue.Queue[tuple[Callable[..., Any], tuple, dict]]" = queue.Queue()
        self._closing = False

        self._scan_thread: Optional[threading.Thread] = None
        self._scanner: Optional[MarketScanner] = None
        self._scan_user_stopped = False
        self._scan_progress: tuple[int, int, int] = (0, 0, 0)
        self._buying = False
        self._auto_buying = False
        self._bought_keys: set[str] = set()
        self._auto_buy_attempted: set[str] = set()
        self._auto_buy_count = 0
        self._auto_buy_abort = False
        self._client_lock = threading.Lock()

        self._login_phone = ""
        self._phone_code_hash = ""
        self._login_client: Optional[TelegramClient] = None
        self._login_dialog: Optional[LoginDialog] = None

        self._pending_entries: List[MarketEntry] = []
        self._render_after_id: Optional[str] = None
        self._search_after_id: Optional[str] = None
        self._auto_refresh_after_id: Optional[str] = None
        self._progress_hide_after: Optional[str] = None
        self._toast_after: Optional[str] = None
        self._toast: Optional[Toast] = None
        self._theme_poll_after: Optional[str] = None
        self._accounts_scroll_after: Optional[str] = None
        self._market_scroll_after: Optional[str] = None
        self._market_density_after: Optional[str] = None
        self._market_density = 0
        self._market_density_attempts = 0
        self._market_rebuilding = False

        self._cards: Dict[str, GiftCard] = {}
        self._thumb_images: Dict[str, Any] = {}
        self._thumb_inflight: set[str] = set()
        self._account_id_map: Dict[str, str] = {}
        self._market_empty: Optional[EmptyState] = None

        self._settings_entries: Dict[str, LabeledEntry] = {}
        self._settings_checks: Dict[str, ToggleRow] = {}
        self._settings_error: Optional[ctk.CTkLabel] = None
        self._theme_control: Optional[SegmentedControl] = None

        self._current_view = initial_view if initial_view in ("market", "accounts", "settings") else "market"
        self._last_status = "Готово к работе"
        self._connection_state = "offline"
        self._connection_text = "Не подключён"
        self._normal_rect: Optional[tuple[int, int, int, int]] = None
        self._window_setup_done = False
        self._rebuild_in_progress = False
        self._fullscreen = False
        self._pre_fullscreen_maximized = False
        self._pre_fullscreen_rect: Optional[tuple[int, int, int, int]] = None

        self._build_shell()
        self._show_view(self._current_view)
        self._refresh_account_selector()
        self._refresh_accounts_view()
        self.after(80, self._sync_market_density)

        self.bind("<F5>", lambda _e: self._start_scan())
        self.bind("<Control-r>", lambda _e: self._start_scan())
        self.bind("<Control-Key-1>", lambda _e: self._show_view("market"))
        self.bind("<Control-Key-2>", lambda _e: self._show_view("accounts"))
        self.bind("<Control-Key-3>", lambda _e: self._show_view("settings"))
        self.bind("<Control-comma>", lambda _e: self._show_view("settings"))
        self.bind("<Control-k>", lambda _e: self._focus_search())
        self.bind("<F11>", lambda _e: self._toggle_fullscreen())
        self.bind("<Configure>", self._on_window_configure, add="+")
        self.protocol("WM_DELETE_WINDOW", self._on_close)

        self._drain_after_id = self.after(40, self._drain_ui)
        self.after(10, self._finish_window_setup)
        self._theme_poll_after = self.after(5000, self._poll_system_theme)

        if demo:
            self.after(250, self._load_demo)
        elif not no_connect and list_accounts(self.settings):
            self.after(300, self._connect_client)
        else:
            self._set_connection("offline", "Не подключён")

        if screenshot:
            self.after(2600, lambda p=screenshot: self._take_screenshot(p))

    def _center_main_window(self) -> None:
        self.update_idletasks()
        scale = 1.0
        try:
            scale = float(ctk.ScalingTracker.get_window_scaling(self)) or 1.0
        except Exception:
            scale = 1.0
        work_x, work_y, work_w, work_h = T.primary_work_area()
        max_width = max(640, int((work_w - 48) / scale))
        max_height = max(480, int((work_h - 72) / scale))
        width = min(1180, max_width)
        height = min(800, max_height)
        width = max(min(840, max_width), width)
        height = max(min(560, max_height), height)
        x = work_x + max(0, (work_w - int(width * scale)) // 2)
        y = work_y + max(0, (work_h - int(height * scale)) // 2 - 8)
        self.geometry(f"{width}x{height}+{int(x)}+{int(y)}")

    def _finish_window_setup(self) -> None:
        if self._closing:
            return
        try:
            self.update_idletasks()
            install_window_chrome(self)
            self.update_idletasks()
            self._restore_window_geometry()
            self._normal_rect = get_window_rect(self)
            self.titlebar.sync_state()
            self.attributes("-alpha", 1.0)
            self._window_setup_done = True
            self._market_density_attempts = 0
            self.after(60, self._sync_market_density)
        except Exception:
            try:
                self.attributes("-alpha", 1.0)
            except Exception:
                pass

    def _valid_window_rect(self, rect) -> bool:
        if not isinstance(rect, (list, tuple)) or len(rect) != 4:
            return False
        try:
            left, top, right, bottom = (int(value) for value in rect)
        except (TypeError, ValueError):
            return False
        if right - left < 700 or bottom - top < 500:
            return False
        screen_x, screen_y, screen_w, screen_h = T.virtual_screen_bounds()
        visible_width = min(right, screen_x + screen_w) - max(left, screen_x)
        visible_height = min(bottom, screen_y + screen_h) - max(top, screen_y)
        return visible_width >= 360 and visible_height >= 240

    def _restore_window_geometry(self) -> None:
        rect = self.settings.get("window_rect")
        if self._valid_window_rect(rect):
            set_window_rect(self, rect)
            self._normal_rect = tuple(int(value) for value in rect)  # type: ignore[assignment]
            self.update_idletasks()
        if self.settings.get("window_maximized"):
            self.after(40, lambda: toggle_window_maximized(self))

    def _on_window_configure(self, event=None) -> None:
        if event is not None and getattr(event, "widget", None) is not self:
            return
        if not self._window_setup_done or self._fullscreen:
            return
        try:
            self.titlebar.sync_state()
        except Exception:
            pass
        if not is_window_maximized(self):
            rect = get_window_rect(self)
            if rect:
                self._normal_rect = tuple(rect)  # type: ignore[assignment]

    # ── fullscreen ────────────────────────────────────────────────────────
    def _toggle_fullscreen(self) -> None:
        if self._fullscreen:
            self._exit_fullscreen()
        else:
            self._enter_fullscreen()

    def _enter_fullscreen(self) -> None:
        if self._fullscreen or self._closing or not self._window_setup_done:
            return
        self._pre_fullscreen_maximized = is_window_maximized(self)
        if self._pre_fullscreen_maximized:
            self._pre_fullscreen_rect = self._normal_rect
            toggle_window_maximized(self)
        else:
            rect = get_window_rect(self)
            self._pre_fullscreen_rect = tuple(rect) if rect else self._normal_rect
        self._fullscreen = True
        try:
            self.titlebar.grid_remove()
        except Exception:
            pass
        try:
            self.attributes("-topmost", True)
        except Exception:
            pass
        self.after(30, self._fit_fullscreen_geometry)
        self._notify("Полноэкранный режим. F11 — выйти.", "info")

    def _fit_fullscreen_geometry(self) -> None:
        if not self._fullscreen or self._closing:
            return
        left, top, width, height = T.monitor_bounds_for_window(self)
        set_window_fullscreen_rect(self, (left, top, left + width, top + height))

    def _exit_fullscreen(self) -> None:
        if not self._fullscreen:
            return
        self._fullscreen = False
        try:
            self.attributes("-topmost", False)
        except Exception:
            pass
        try:
            self.titlebar.grid()
        except Exception:
            pass
        rect = self._pre_fullscreen_rect or self._normal_rect
        if rect:
            try:
                set_window_rect(self, rect)
                self._normal_rect = tuple(int(value) for value in rect)  # type: ignore[assignment]
            except Exception:
                pass
        if self._pre_fullscreen_maximized:
            try:
                toggle_window_maximized(self)
            except Exception:
                pass
        try:
            self.titlebar.sync_state()
        except Exception:
            pass

    def _window_state_values(self):
        if self._fullscreen:
            rect = self._pre_fullscreen_rect or self._normal_rect
            return rect, bool(self._pre_fullscreen_maximized)
        return self._normal_rect, bool(is_window_maximized(self))

    def _focus_search(self) -> None:
        self._show_view("market")
        try:
            self.search_entry.focus_set()
        except Exception:
            pass

    def _save_window_state(self) -> None:
        try:
            rect, maximized = self._window_state_values()
            if rect:
                self.settings["window_rect"] = list(rect)
            self.settings["window_maximized"] = maximized
            save_settings(self.settings)
        except Exception:
            pass

    def _poll_system_theme(self) -> None:
        if self._closing:
            return
        self._theme_poll_after = None
        try:
            mode = str(self.settings.get("appearance_mode") or "system")
            if (
                mode == "system"
                and T.resolve_theme("system") != T.RESOLVED_THEME
                and not self._buying
                and not self._auto_buying
                and self._login_dialog is None
            ):
                self._apply_theme_mode("system", force=True)
        except Exception:
            pass
        finally:
            if not self._closing:
                self._theme_poll_after = self.after(5000, self._poll_system_theme)

    # ── UI helpers ────────────────────────────────────────────────────────
    def _ui(self, func: Callable[..., Any], *args: Any, **kwargs: Any) -> None:
        if self._closing:
            return
        self._ui_queue.put((func, args, kwargs))

    def _drain_ui(self) -> None:
        try:
            for _ in range(120):
                try:
                    func, args, kwargs = self._ui_queue.get_nowait()
                except queue.Empty:
                    break
                try:
                    func(*args, **kwargs)
                except Exception:
                    pass
        finally:
            if not self._closing:
                self._drain_after_id = self.after(40, self._drain_ui)

    def _set_status(self, text: str) -> None:
        self._ui(self._apply_status, text)

    def _apply_status(self, text: str) -> None:
        if (
            self._scan_user_stopped
            and self._auto_buying
            and text.lower().startswith("сканируем")
        ):
            text = "Завершаем текущую покупку, затем остановим сканирование…"
        self._last_status = text[:180]
        try:
            self.status_label.configure(text=self._last_status)
        except Exception:
            pass

    def _set_connection(self, state: str, text: str) -> None:
        self._ui(self._apply_connection, state, text)

    def _apply_connection(self, state: str, text: str) -> None:
        colors = {
            "online": T.SUCCESS,
            "connecting": T.WARNING,
            "error": T.DANGER,
            "offline": T.MUTED_DARK,
        }
        self._connection_state = state
        self._connection_text = text
        try:
            self.side_dot.configure(text_color=colors.get(state, T.MUTED_DARK))
            self.side_status.configure(text=text)
            self.side_status.configure(
                text_color=T.TEXT_SOFT if state == "online" else T.MUTED
            )
        except Exception:
            pass

    def _notify(self, message: str, kind: str = "info") -> None:
        self._ui(self._show_toast, message, kind)

    def _show_toast(self, message: str, kind: str = "info") -> None:
        if self._closing:
            return
        try:
            if self._toast is None or not self._toast.winfo_exists():
                self._toast = Toast(self)
            self._toast.show(message, kind)
        except Exception:
            self._toast = None

    def _hide_toast(self) -> None:
        self._toast_after = None
        if self._toast is not None:
            try:
                self._toast.hide()
            except Exception:
                pass
            self._toast = None

    # ── shell ─────────────────────────────────────────────────────────────
    def _build_shell(self) -> None:
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        self.titlebar = TitleBar(self, T.APP_NAME, self._on_close)
        self.titlebar.grid(row=0, column=0, sticky="ew")

        self.body = ctk.CTkFrame(self, fg_color=T.BG, corner_radius=0)
        self.body.grid(row=1, column=0, sticky="nsew")
        self.body.grid_columnconfigure(1, weight=1)
        self.body.grid_rowconfigure(0, weight=1)

        self.sidebar = ctk.CTkFrame(
            self.body, width=208, corner_radius=0, fg_color=T.SIDEBAR
        )
        self.sidebar.grid(row=0, column=0, sticky="nsw")
        self.sidebar.grid_propagate(False)
        self.sidebar.pack_propagate(False)
        ctk.CTkFrame(
            self.sidebar, width=1, fg_color=T.RULE, corner_radius=0
        ).place(relx=1.0, rely=0, relheight=1.0, anchor="ne")

        self.content = ctk.CTkFrame(self.body, corner_radius=0, fg_color=T.BG)
        self.content.grid(row=0, column=1, sticky="nsew")
        self.content.grid_columnconfigure(0, weight=1)
        self.content.grid_rowconfigure(1, weight=1)

        self._build_sidebar()
        self._build_header()

        self.views = ctk.CTkFrame(self.content, fg_color="transparent")
        self.views.grid(row=1, column=0, sticky="nsew", padx=24, pady=(0, 6))
        self.views.grid_columnconfigure(0, weight=1)
        self.views.grid_rowconfigure(0, weight=1)

        self.market_view = self._build_market_view()
        self.accounts_view = self._build_accounts_view()
        self.settings_view = self._build_settings_view()
        self._view_widgets = {
            "market": self.market_view,
            "accounts": self.accounts_view,
            "settings": self.settings_view,
        }
        for view in self._view_widgets.values():
            view.grid(row=0, column=0, sticky="nsew")
            view.grid_remove()

        self._build_statusbar()

    def _build_sidebar(self) -> None:
        top = ctk.CTkFrame(self.sidebar, fg_color="transparent")
        top.pack(fill="x", padx=12, pady=(18, 8))
        ctk.CTkLabel(
            top,
            text="РАЗДЕЛЫ",
            font=T.mono_font(8),
            text_color=T.DIM,
            anchor="w",
            height=13,
        ).pack(fill="x", padx=10, pady=(0, 8))

        self.nav_buttons: Dict[str, NavButton] = {}
        for key, label, icon_name, shortcut in (
            ("market", "Маркет", "grid", "Ctrl 1"),
            ("accounts", "Аккаунты", "accounts", "Ctrl 2"),
            ("settings", "Настройки", "settings", "Ctrl 3"),
        ):
            button = NavButton(
                top,
                label,
                lambda k=key: self._show_view(k),
                icon_name=icon_name,
                shortcut=shortcut,
            )
            button.pack(fill="x", pady=2)
            self.nav_buttons[key] = button

        footer = ctk.CTkFrame(self.sidebar, fg_color="transparent")
        footer.pack(side="bottom", fill="x", padx=16, pady=16)

        ctk.CTkFrame(
            footer, height=1, fg_color=T.RULE, corner_radius=0
        ).pack(fill="x", pady=(0, 12))

        status_row = ctk.CTkFrame(footer, fg_color="transparent")
        status_row.pack(fill="x")
        self.side_dot = ctk.CTkLabel(
            status_row,
            text="●",
            font=T.font(9),
            text_color=T.DIM,
            width=14,
            height=16,
        )
        self.side_dot.pack(side="left")
        ctk.CTkLabel(
            status_row,
            text="TELEGRAM",
            font=T.mono_font(8),
            text_color=T.DIM,
            anchor="w",
            height=13,
        ).pack(side="left", padx=(2, 0))
        self.side_status = ctk.CTkLabel(
            footer,
            text=self._connection_text,
            font=T.font(10),
            text_color=T.NAV_TEXT,
            anchor="w",
            wraplength=170,
            justify="left",
            height=17,
        )
        self.side_status.pack(fill="x", padx=(18, 0), pady=(4, 0))

        ctk.CTkLabel(
            footer,
            text=f"Версия {T.APP_VERSION} · Stars",
            font=T.mono_font(8),
            text_color=T.DIM,
            anchor="w",
            height=13,
        ).pack(fill="x", pady=(12, 0))

    def _build_header(self) -> None:
        header = ctk.CTkFrame(self.content, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", padx=24, pady=(18, 4))
        header.grid_columnconfigure(0, weight=1)
        self.header = header
        self._header_mode = None

        titles = ctk.CTkFrame(header, fg_color="transparent")
        titles.grid(row=0, column=0, sticky="w")
        self.page_title = ctk.CTkLabel(
            titles,
            text="Маркет подарков",
            font=T.display_font(30, "normal"),
            text_color=T.INK,
            anchor="w",
            height=42,
        )
        self.page_title.pack(fill="x")
        self.page_subtitle = ctk.CTkLabel(
            titles,
            text="Самые дешёвые коллекционные подарки за Stars",
            font=T.font(11),
            text_color=T.MUTED,
            anchor="w",
            height=18,
        )
        self.page_subtitle.pack(fill="x", pady=(2, 0))

        right = ctk.CTkFrame(header, fg_color="transparent")
        right.grid(row=0, column=1, sticky="e", pady=(9, 0))

        account_box = ctk.CTkFrame(right, fg_color="transparent")
        account_box.pack(side="left")
        self.account_label = ctk.CTkLabel(
            account_box,
            text="АККАУНТ",
            font=T.mono_font(8),
            text_color=T.DIM,
            anchor="w",
            height=13,
        )
        self.account_label.pack(fill="x", padx=2)
        self.account_var = ctk.StringVar(value="—")
        self.account_menu = AccountSelector(
            account_box,
            self._on_account_selected,
            on_manage=lambda: self._show_view("accounts"),
        )
        self.account_menu.pack(pady=(4, 0))

        self.btn_theme = IconButton(
            right,
            "sun" if T.is_dark() else "moon",
            self._toggle_theme_quick,
            size=38,
            icon_size=16,
            tooltip="Сменить тему",
            bordered=True,
        )
        self.btn_theme.pack(side="left", padx=(8, 0), pady=(17, 0))

        header.bind("<Configure>", self._on_header_configure, add="+")
        self.after_idle(self._on_header_configure)

    def _on_header_configure(self, event=None) -> None:
        width = int(getattr(event, "width", 0) or 0)
        if width <= 1:
            try:
                width = self.header.winfo_width()
            except Exception:
                return
            if width <= 1:
                return
        logical = width / self._ui_scale()
        if logical < 600:
            mode = "compact"
        elif logical < 780:
            mode = "medium"
        else:
            mode = "wide"
        if mode == getattr(self, "_header_mode", None):
            return
        self._header_mode = mode
        widths = {"wide": 230, "medium": 190, "compact": 44}
        compact = mode == "compact"
        try:
            self.account_menu.configure(width=widths[mode])
            self.account_menu.set_compact(compact)
        except Exception:
            pass

    def _build_statusbar(self) -> None:
        bar = ctk.CTkFrame(
            self, height=28, corner_radius=0, fg_color=T.SHELL
        )
        bar.grid(row=2, column=0, sticky="ew")
        bar.grid_propagate(False)
        bar.pack_propagate(False)
        ctk.CTkFrame(
            bar, height=1, fg_color=T.RULE, corner_radius=0
        ).place(relx=0, rely=0, relwidth=1.0, anchor="nw")

        inner = ctk.CTkFrame(bar, fg_color="transparent")
        inner.pack(fill="both", expand=True, padx=14)
        self.status_label = ctk.CTkLabel(
            inner,
            text="Готово к работе",
            font=T.font(10),
            text_color=T.MUTED,
            anchor="w",
            height=16,
        )
        self.status_label.pack(side="left", fill="x", expand=True)

        self.progress = ctk.CTkProgressBar(
            inner,
            width=130,
            height=4,
            corner_radius=2,
            fg_color=T.RULE,
            progress_color=T.BRASS,
        )
        self.progress.set(0)
        self.progress.pack(side="right", padx=(8, 0))
        self.progress.pack_forget()

        self.status_hint = ctk.CTkLabel(
            inner,
            text="F5 — сканировать   ·   Ctrl K — поиск",
            font=T.font(9),
            text_color=T.DIM,
            height=16,
        )
        self.status_hint.pack(side="right")

    # ── navigation ────────────────────────────────────────────────────────
    def _show_view(self, name: str) -> None:
        if name not in self._view_widgets:
            name = "market"
        self._current_view = name
        for key, view in self._view_widgets.items():
            if key == name:
                view.grid()
            else:
                view.grid_remove()
        for key, button in self.nav_buttons.items():
            button.set_active(key == name)

        titles = {
            "market": (
                "Маркет подарков",
                "Самые дешёвые коллекционные подарки за Stars",
            ),
            "accounts": ("Аккаунты", "Сессии Telegram и переключение между ними"),
            "settings": ("Настройки", "Сканирование, автоматизация и API"),
        }
        title, subtitle = titles.get(name, titles["market"])
        self.page_title.configure(text=title)
        self.page_subtitle.configure(text=subtitle)

        if name == "accounts":
            self._refresh_accounts_view()
        elif name == "settings":
            self._populate_settings_form()

    # ── market view ───────────────────────────────────────────────────────
    def _build_market_view(self) -> ctk.CTkFrame:
        view = ctk.CTkFrame(self.views, fg_color="transparent")
        self._market_view = view
        view.grid_columnconfigure(0, weight=1)
        view.grid_rowconfigure(1, weight=1)

        toolbar = ctk.CTkFrame(view, fg_color="transparent")
        toolbar.grid(row=0, column=0, sticky="ew", pady=(0, 2))
        toolbar.grid_columnconfigure(0, weight=1)

        self.search_entry = SearchField(
            toolbar,
            "Поиск по названию, коллекции или slug",
        )
        self.search_entry.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        self.search_entry.bind("<KeyRelease>", self._on_search_key)

        self.btn_refresh = IconButton(
            toolbar,
            "refresh",
            self._start_scan,
            size=38,
            icon_size=16,
            tooltip="Обновить список (F5)",
            bordered=True,
        )
        self.btn_refresh.grid(row=0, column=1, padx=(0, 8))

        self.btn_scan = AppButton(
            toolbar,
            "Сканировать",
            self._start_scan,
            variant="primary",
            icon_name="play",
            icon_size=13,
            width=152,
            height=38,
            font_size=10,
            bold=True,
        )
        self.btn_scan.grid(row=0, column=2, padx=(0, 8))

        self.btn_stop = AppButton(
            toolbar,
            "Стоп",
            self._stop_scan,
            variant="secondary",
            icon_name="stop",
            icon_size=11,
            width=86,
            height=38,
            font_size=10,
            state="disabled",
        )
        self.btn_stop.grid(row=0, column=3)

        self._build_market_sheet(view)
        self._show_market_empty()
        view.bind("<Configure>", self._on_market_view_configure, add="+")
        return view

    def _build_market_sheet(self, view) -> None:
        m = market_metrics()
        shell = ctk.CTkFrame(view, fg_color=T.PAGE_LINE, corner_radius=0)
        shell.grid(row=1, column=0, sticky="nsew", pady=(10, 0))
        shell.grid_columnconfigure(0, weight=1)
        shell.grid_rowconfigure(0, weight=1)
        sheet = ctk.CTkFrame(shell, fg_color=T.PAGE, corner_radius=0)
        sheet.grid(row=0, column=0, sticky="nsew", padx=1, pady=1)
        sheet.grid_columnconfigure(0, weight=1)
        sheet.grid_rowconfigure(3, weight=1)
        self.market_sheet = sheet
        self.market_sheet_shell = shell

        self.stats = StatsStrip(
            sheet,
            [
                ("price", "Минимальная ставка"),
                ("found", "Сейчас на торгах"),
                ("collections", "Коллекций проверено"),
            ],
        )
        self.stats.grid(row=0, column=0, sticky="ew")
        self.stat_price = SimpleNamespace(value_label=self.stats.value_label("price"))
        self.stat_found = SimpleNamespace(value_label=self.stats.value_label("found"))
        self.stat_collections = SimpleNamespace(
            value_label=self.stats.value_label("collections")
        )

        head = ctk.CTkFrame(
            sheet,
            fg_color=T.PAGE,
            corner_radius=0,
            height=m.pagehead_height,
        )
        head.grid(row=1, column=0, sticky="ew")
        head.grid_propagate(False)
        titles = ctk.CTkFrame(head, fg_color="transparent")
        titles.pack(side="left", fill="y", padx=(m.pad, 12))
        ctk.CTkLabel(
            titles,
            text="Коллекционные подарки Telegram",
            font=T.display_font(17, "normal"),
            text_color=T.INK,
            anchor="w",
            height=24,
        ).pack(anchor="w", pady=(11, 0))
        ctk.CTkLabel(
            titles,
            text="ОТСОРТИРОВАНО ПО ЦЕНЕ",
            font=T.mono_font(8),
            text_color=T.MUTED,
            anchor="w",
            height=13,
        ).pack(anchor="w", pady=(1, 0))
        self.market_meta = ctk.CTkLabel(
            head,
            text="0 ЛОТОВ · STARS",
            font=T.mono_font(8),
            text_color=T.MUTED,
            anchor="e",
            height=14,
        )
        self.market_meta.pack(side="right", padx=m.pad, pady=(0, 10))
        ctk.CTkFrame(head, height=1, fg_color=T.RULE, corner_radius=0).place(
            relx=0, rely=1.0, relwidth=1.0, anchor="sw"
        )

        self.list_header = GiftListHeader(sheet)
        self.list_header.grid(row=2, column=0, sticky="ew")

        self.market_list = ctk.CTkScrollableFrame(
            sheet,
            fg_color=T.PAGE,
            corner_radius=0,
            scrollbar_button_color=T.BORDER,
            scrollbar_button_hover_color=T.MUTED_DARK,
        )
        self.market_list.grid(row=3, column=0, sticky="nsew")
        try:
            bar = self.market_list._scrollbar
            bar.configure(width=8, corner_radius=3)
            bar._border_spacing = 1
            bar.grid_remove()
            bar.place_forget()
            self.market_list._overlay_scrollbar = True
            self.market_list._parent_canvas.bind(
                "<Configure>",
                lambda _e: self._schedule_market_scrollbar(),
                add="+",
            )
        except Exception:
            pass
        self.cards_host = ctk.CTkFrame(self.market_list, fg_color="transparent")
        self.cards_host.pack(fill="both", expand=True)
        self.cards_host.grid_columnconfigure(0, weight=1)
        self.cards_host.bind(
            "<Configure>",
            lambda _e: self._schedule_market_scrollbar(),
            add="+",
        )

        foot = ctk.CTkFrame(
            sheet,
            fg_color=T.PAGE_2,
            corner_radius=0,
            height=m.foot_height,
        )
        foot.grid(row=4, column=0, sticky="ew")
        foot.grid_propagate(False)
        ctk.CTkFrame(foot, height=1, fg_color=T.RULE, corner_radius=0).place(
            relx=0, rely=0, relwidth=1.0, anchor="nw"
        )
        self.market_foot_left = ctk.CTkLabel(
            foot,
            text="В КАТАЛОГЕ 0 ЛОТОВ",
            font=T.mono_font(8),
            text_color=T.DIM,
            anchor="w",
            height=14,
        )
        self.market_foot_left.pack(side="left", padx=m.pad)
        self.market_foot_right = ctk.CTkLabel(
            foot,
            text="STARS · TELEGRAM",
            font=T.mono_font(8),
            text_color=T.DIM,
            anchor="e",
            height=14,
        )
        self.market_foot_right.pack(side="right", padx=m.pad)

    def _ui_scale(self) -> float:
        try:
            return float(ctk.ScalingTracker.get_window_scaling(self)) or 1.0
        except Exception:
            return 1.0

    def _sync_market_density(self) -> None:
        if self._closing or self._market_rebuilding:
            return
        try:
            width = self.market_view.winfo_width()
        except Exception:
            width = 1
        if width > 1:
            density = market_density_for_width(int(width / self._ui_scale()))
            if density != self._market_density:
                self._apply_market_density(density)
            return
        self._market_density_attempts += 1
        if self._market_density_attempts < 40:
            self.after(80, self._sync_market_density)

    def _on_market_view_configure(self, event=None) -> None:
        view = getattr(self, "_market_view", None)
        if event is not None and view is not None:
            # CTkFrame.bind() attaches the handler to its internal canvas, so
            # Configure events arrive from the canvas rather than the frame.
            allowed = {view, getattr(view, "_canvas", None)}
            if getattr(event, "widget", None) not in allowed:
                return
        if self._closing or self._market_rebuilding:
            return
        width = int(getattr(event, "width", 0) or 0)
        if width <= 1:
            return
        density = market_density_for_width(int(width / self._ui_scale()))
        if density == self._market_density:
            return
        if self._market_density_after is not None:
            try:
                self.after_cancel(self._market_density_after)
            except Exception:
                pass
        self._market_density_after = self.after(
            140, lambda d=density: self._apply_market_density(d)
        )

    def _apply_market_density(self, density: int) -> None:
        self._market_density_after = None
        if self._closing or density == self._market_density:
            return
        scroll_fraction = 0.0
        try:
            scroll_fraction = self.market_list._parent_canvas.yview()[0]
        except Exception:
            scroll_fraction = 0.0
        self._market_rebuilding = True
        try:
            set_market_density(density)
            self._market_density = density
            self._cards.clear()
            self._market_empty = None
            try:
                self.market_sheet_shell.destroy()
            except Exception:
                pass
            self._build_market_sheet(self._market_view)
            self._render_market()
        finally:
            self._market_rebuilding = False
        if scroll_fraction > 0.02:
            self.after_idle(
                lambda f=scroll_fraction: self._scroll_market_to(
                    getattr(self.market_list, "_parent_canvas", None), f
                )
            )

    def _on_search_key(self, _event=None) -> None:
        if self._search_after_id is not None:
            try:
                self.after_cancel(self._search_after_id)
            except Exception:
                pass
        self._search_after_id = self.after(220, self._render_market)

    def _clear_search(self) -> None:
        self.search_entry.delete(0, "end")
        self._render_market()

    def _filtered_entries(self) -> List[MarketEntry]:
        query = self.search_entry.get().strip().casefold()
        if not query:
            return list(self.entries)
        result = []
        for entry in self.entries:
            haystack = " ".join(
                (
                    entry.title(),
                    entry.collection_title,
                    entry.slug(),
                    entry.attributes_text(),
                    entry.signature_text(),
                )
            ).casefold()
            if query in haystack:
                result.append(entry)
        return result

    def _set_scrollbar_visible(self, scrollable, visible: bool) -> None:
        scrollbar = getattr(scrollable, "_scrollbar", None)
        if scrollbar is None:
            return
        try:
            if getattr(scrollable, "_overlay_scrollbar", False):
                if visible:
                    scrollbar.place(
                        relx=1.0,
                        rely=0.0,
                        x=-2,
                        y=0,
                        relheight=1.0,
                        anchor="ne",
                    )
                else:
                    scrollbar.place_forget()
                return
            if visible:
                scrollbar.grid()
            else:
                scrollbar.grid_remove()
        except Exception:
            pass

    def _scroll_market_to(self, canvas, fraction: float) -> None:
        try:
            if canvas is not None and canvas.winfo_exists():
                canvas.yview_moveto(max(0.0, min(1.0, float(fraction))))
        except Exception:
            pass

    def _schedule_market_scrollbar(self) -> None:
        # Throttle instead of debounce: a rebuild produces a burst of
        # Configure events, and cancelling on each one starves the sync.
        if self._market_scroll_after is not None:
            return
        self._market_scroll_after = self.after(60, self._sync_market_scrollbar)

    def _sync_market_scrollbar(self) -> None:
        self._market_scroll_after = None
        try:
            canvas = self.market_list._parent_canvas
            viewport = canvas.winfo_height()
            bbox = canvas.bbox("all")
            content = (bbox[3] - bbox[1]) if bbox else 0
            content = max(content, self.cards_host.winfo_reqheight())
            needed = content > viewport + 2
            self._set_scrollbar_visible(self.market_list, needed)
        except Exception:
            pass

    def _scanning_now(self) -> bool:
        try:
            return (
                self.btn_scan.cget("state") == "disabled"
                and not self._scan_user_stopped
            )
        except Exception:
            return False

    def _show_market_empty(self) -> None:
        for card in self._cards.values():
            try:
                card.destroy()
            except Exception:
                pass
        self._cards.clear()
        self._set_scrollbar_visible(self.market_list, False)
        try:
            self.list_header.grid_remove()
        except Exception:
            pass
        if self._market_empty is not None:
            try:
                self._market_empty.destroy()
            except Exception:
                pass
            self._market_empty = None
        query = self.search_entry.get().strip()
        if query and self.entries:
            self._market_empty = EmptyState(
                self.cards_host,
                "Ничего не найдено",
                f"По запросу «{query}» лотов нет. Попробуйте изменить фильтр.",
                icon_name="search",
            )
        elif self._scanning_now():
            self._market_empty = EmptyState(
                self.cards_host,
                "Сканируем маркет…",
                "Запрашиваем коллекции и собираем лоты. Первые результаты "
                "появятся здесь автоматически.",
                icon_name="refresh",
            )
        else:
            self._market_empty = EmptyState(
                self.cards_host,
                "Пока пусто",
                "Запустите сканирование — приложение покажет самые дешёвые "
                "коллекционные подарки на маркете Telegram за Stars.",
                action_text="Сканировать маркет",
                action=self._start_scan,
            )
        self._market_empty.grid(row=0, column=0, sticky="ew")

    def _store_entries(self, entries: List[MarketEntry]) -> None:
        self._pending_entries = [
            entry for entry in entries if entry.row_key not in self._bought_keys
        ]
        if self._render_after_id is None:
            self._render_after_id = self.after(220, self._flush_entries)

    def _flush_entries(self) -> None:
        self._render_after_id = None
        self._render_market(self._pending_entries)

    def _render_market(self, entries: Optional[List[MarketEntry]] = None) -> None:
        if self._closing:
            return
        previous_count = len(self.entries)
        if entries is not None:
            self.entries = [
                entry
                for entry in entries
                if entry.row_key not in self._bought_keys
            ]

        filtered = self._filtered_entries()
        filtered.sort(key=lambda entry: entry.price_stars)
        self._update_stats(filtered)

        if not filtered:
            self._show_market_empty()
            return

        if self._market_empty is not None:
            try:
                self._market_empty.destroy()
            except Exception:
                pass
            self._market_empty = None
        try:
            self.list_header.grid()
        except Exception:
            pass

        canvas = getattr(self.market_list, "_parent_canvas", None)
        scroll_fraction = 0.0
        if canvas is not None:
            try:
                scroll_fraction = canvas.yview()[0]
            except Exception:
                scroll_fraction = 0.0

        keys = {entry.row_key for entry in filtered}
        for key in list(self._cards):
            if key not in keys:
                try:
                    self._cards[key].destroy()
                except Exception:
                    pass
                del self._cards[key]

        for entry in filtered:
            card = self._cards.get(entry.row_key)
            if card is None:
                card = GiftCard(
                    self.cards_host,
                    entry,
                    on_buy=self._confirm_buy,
                    on_open=self._open_in_telegram,
                    on_copy=self._copy_slug,
                )
                self._cards[entry.row_key] = card
            else:
                card.update_entry(entry)
            image = self._thumb_images.get(entry.row_key)
            if image is not None:
                card.set_image(image)

        for index, entry in enumerate(filtered):
            card = self._cards.get(entry.row_key)
            if card is not None:
                card.grid(
                    row=index,
                    column=0,
                    sticky="ew",
                    padx=0,
                    pady=0,
                )
                card.set_position(index + 1, index == 0)

        for entry in filtered:
            card = self._cards.get(entry.row_key)
            if card is not None:
                self._ensure_thumbnail(card, entry)

        self._schedule_market_scrollbar()

        if canvas is not None:
            if previous_count == 0 or scroll_fraction <= 0.02:
                self.after_idle(lambda c=canvas: self._scroll_market_to(c, 0.0))
            else:
                self.after_idle(
                    lambda c=canvas, f=scroll_fraction: self._scroll_market_to(
                        c, min(1.0, f)
                    )
                )

    def _update_stats(self, filtered: List[MarketEntry]) -> None:
        if filtered:
            cheapest = min(entry.price_stars for entry in filtered)
            self.stats.set_value(
                "price", format_stars(cheapest), T.BRASS, unit=""
            )
        else:
            self.stats.set_value("price", "—", T.MUTED, unit="")

        shown = len(filtered)
        if shown != len(self.entries):
            self.stats.set_value(
                "found",
                str(shown),
                T.INK,
                unit=f"ИЗ {len(self.entries)}",
            )
        else:
            self.stats.set_value(
                "found",
                str(shown),
                T.INK,
                unit=_plural_lots(shown),
            )

        done, total, _found = self._scan_progress
        if total > 0:
            self.stats.set_value("collections", str(done), unit=f"/ {total}")
            collection_note = f"STARS · {done}/{total} КОЛЛЕКЦИЙ"
        elif self._scan_thread and self._scan_thread.is_alive():
            self.stats.set_value("collections", "…", unit="")
            collection_note = "STARS · СКАНИРУЕМ"
        else:
            self.stats.set_value("collections", "—", unit="")
            collection_note = "STARS · TELEGRAM"

        try:
            if market_metrics().density >= 3:
                meta = "STARS"
            elif shown == 1:
                meta = "ЛОТ 001 · STARS"
            elif shown > 1:
                meta = f"ЛОТЫ 001–{shown:03d} · STARS"
            else:
                meta = "0 ЛОТОВ · STARS"
            self.market_meta.configure(text=meta)
            self.market_foot_left.configure(
                text=f"В КАТАЛОГЕ {shown} {_plural_lots(shown)}"
            )
            self.market_foot_right.configure(text=collection_note)
        except Exception:
            pass

    def _ensure_thumbnail(self, card: GiftCard, entry: MarketEntry) -> None:
        key = entry.row_key
        cached = self._thumb_images.get(key)
        if cached is not None:
            card.set_image(cached)
            return
        if key in self._thumb_inflight or self.client is None:
            return
        self._thumb_inflight.add(key)
        client = self.client

        def worker() -> None:
            try:
                path = self._async.run(
                    download_gift_thumbnail(client, entry.gift), timeout=40
                )
                if path:
                    self._ui(self._apply_thumbnail, key, path)
            except Exception:
                pass
            finally:
                self._thumb_inflight.discard(key)

        self._executor.submit(worker)

    def _apply_thumbnail(self, key: str, path) -> None:
        if self._closing:
            return
        image = path_to_ctk_image(path, 40)
        if image is None:
            return
        self._thumb_images[key] = image
        card = self._cards.get(key)
        if card is not None:
            try:
                card.set_image(image)
            except Exception:
                pass

    def _remove_entry(self, key: str) -> None:
        self.entries = [entry for entry in self.entries if entry.row_key != key]
        self._pending_entries = [
            entry for entry in self._pending_entries if entry.row_key != key
        ]
        self._render_market()

    def _reset_purchase_state(self) -> None:
        """A different account has its own purchases and its own budget."""
        self._bought_keys.clear()
        self._auto_buy_attempted.clear()
        self._auto_buy_count = 0

    # ── scan flow ─────────────────────────────────────────────────────────
    def _set_scan_ui_running(self, running: bool) -> None:
        if running:
            self._cancel_progress_hide()
            self.btn_scan.configure(
                state="disabled",
                text="Сканируем…",
                image=T.icon("refresh", 13, T.MUTED_DARK),
            )
            self.btn_refresh.configure(state="disabled")
            self.btn_stop.set_variant("secondary")
            self.btn_stop.configure(
                state="normal",
                text="Стоп",
                image=T.icon("stop", 11, T.INK),
            )
            self.progress.set(0.02)
            self.progress.pack(side="right", padx=(8, 0))
            self.status_hint.pack_forget()
        else:
            self.btn_scan.set_variant("primary")
            self.btn_scan.configure(
                state="normal",
                text="Сканировать",
                image=T.icon("play", 13, T.ACCENT_TEXT),
            )
            self.btn_refresh.configure(state="normal")
            self.btn_stop.set_variant("secondary")
            self.btn_stop.configure(
                state="disabled",
                text="Стоп",
                image=T.icon("stop", 11, T.MUTED_DARK),
            )

    def _cancel_progress_hide(self) -> None:
        if self._progress_hide_after is not None:
            try:
                self.after_cancel(self._progress_hide_after)
            except Exception:
                pass
            self._progress_hide_after = None

    def _hide_progress_later(self) -> None:
        self._cancel_progress_hide()
        self._progress_hide_after = self.after(1500, self._hide_progress)

    def _hide_progress(self) -> None:
        self._progress_hide_after = None
        try:
            self.progress.pack_forget()
            self.status_hint.pack(side="right")
        except Exception:
            pass

    def _stop_scan(self) -> None:
        if not self._scan_thread or not self._scan_thread.is_alive():
            return
        self._scan_user_stopped = True
        self._auto_buy_abort = True
        scanner = self._scanner
        if self._auto_buying:
            self._set_status("Завершаем текущую покупку, затем остановим сканирование…")
            self.after(200, lambda: self._cancel_scan_after_autobuy(scanner))
            return
        if scanner is not None:
            scanner.cancel()
        self._set_status("Останавливаем сканирование…")

    def _cancel_scan_after_autobuy(self, scanner, attempt: int = 0) -> None:
        if self._closing:
            return
        if self._auto_buying and attempt < 450:
            self.after(
                200,
                lambda: self._cancel_scan_after_autobuy(scanner, attempt + 1),
            )
            return
        if scanner is not None:
            scanner.cancel()

    def _start_scan(self, _retry: int = 0) -> None:
        if self._closing:
            return
        if self._buying or self._auto_buying:
            self._notify("Дождитесь завершения покупки", "warning")
            return
        if self.client is None:
            self._notify("Сначала войдите в аккаунт", "warning")
            self._show_view("accounts")
            return
        self._cancel_auto_refresh_timer()

        if self._scan_thread and self._scan_thread.is_alive():
            if _retry == 0 and self._scanner is not None:
                self._auto_buy_abort = True
                self._scanner.cancel()
                self._set_status("Перезапускаем сканирование…")
            if _retry < 40:
                self.after(200, lambda r=_retry + 1: self._start_scan(r))
            else:
                self._notify("Не удалось остановить предыдущее сканирование", "error")
            return

        self._scan_user_stopped = False
        self._auto_buy_abort = False
        self._scan_progress = (0, 0, 0)
        self._auto_buy_attempted.clear()
        self._auto_buy_count = 0
        self._set_scan_ui_running(True)
        self._set_status("Запуск сканирования…")
        self.stats.set_value("collections", "…", unit="")

        client = self.client
        if client is None:
            self._set_scan_ui_running(False)
            self._notify("Аккаунт не подключён", "warning")
            return
        scanner = MarketScanner(
            client,
            self.settings,
            on_status=self._set_status,
            on_entries_async=self._on_entries_async,
            on_progress=self._on_scan_progress,
        )
        self._scanner = scanner

        def worker() -> None:
            try:
                self._async.run(scanner.scan())
            except Exception as exc:
                self._ui(self._scan_failed, str(exc))
            finally:
                self._ui(self._scan_finished)

        self._scan_thread = threading.Thread(
            target=worker, name="market-scan", daemon=True
        )
        self._scan_thread.start()
        if not self.entries:
            self._show_market_empty()

    def _on_scan_progress(self, done: int, total: int, found: int) -> None:
        self._ui(self._apply_scan_progress, done, total, found)

    def _apply_scan_progress(self, done: int, total: int, found: int) -> None:
        self._scan_progress = (done, total, found)
        if total > 0:
            self.stats.set_value("collections", str(done), unit=f"/ {total}")
            self.progress.set(max(0.0, min(1.0, done / total)))
        else:
            self.stats.set_value("collections", "…", unit="")
            self.progress.set(0.02)

    async def _on_entries_async(self, entries: List[MarketEntry]) -> None:
        items = list(entries)
        self._ui(self._store_entries, items)
        if not self._scan_user_stopped:
            await self._auto_buy_from_scan(items)

    def _scan_failed(self, message: str) -> None:
        if self._closing:
            return
        self._set_scan_ui_running(False)
        self._set_status(f"Ошибка: {message}")
        self._notify(f"Ошибка сканирования: {message}", "error")
        self._hide_progress_later()
        self._schedule_auto_refresh_timer()
        if not self.entries:
            self._show_market_empty()

    def _scan_finished(self) -> None:
        if self._closing:
            return
        self._set_scan_ui_running(False)
        if self._scan_user_stopped:
            self._set_status("Сканирование остановлено")
            self._hide_progress_later()
        else:
            self._hide_progress_later()
            self._schedule_auto_refresh_timer()
        self._update_stats(self._filtered_entries())
        if not self.entries:
            self._show_market_empty()

    async def _auto_buy_from_scan(self, entries: List[MarketEntry]) -> None:
        if not self.settings.get("auto_buy_enabled"):
            return
        if self.client is None or self._buying:
            return
        if self._auto_buy_abort or self._scan_user_stopped:
            return
        client = self.client

        max_price = int(self.settings.get("auto_buy_max_price") or 0)
        if max_price <= 0:
            return

        max_per_scan = max(
            1, min(50, int(self.settings.get("auto_buy_max_per_scan") or 3))
        )

        for entry in sorted(entries, key=lambda item: item.price_stars):
            if self._auto_buy_abort or self._scan_user_stopped:
                break
            if client is not self.client:
                break
            if self._auto_buy_count >= max_per_scan:
                break
            if entry.price_stars > max_price:
                continue
            if entry.row_key in self._bought_keys:
                continue
            if entry.row_key in self._auto_buy_attempted:
                continue
            if self.settings.get("auto_buy_skip_signed") and entry.has_signature():
                continue

            # Mark before the request: a lot that fails (sold, price changed,
            # limit reached) must not be retried on every scanner emit.
            self._auto_buy_attempted.add(entry.row_key)
            self._buying = True
            self._auto_buying = True
            try:
                msg = await buy_resale_gift(client, entry)
                self._bought_keys.add(entry.row_key)
                self._auto_buy_count += 1
                self._set_status(
                    f"Автоскупка ({self._auto_buy_count}/{max_per_scan}): {msg}"
                )
                self._ui(self._notify, f"Автоскупка: {msg}", "success")
                self._ui(self._remove_entry, entry.row_key)
            except Exception as exc:
                text = format_purchase_error(exc)
                self._set_status(f"Автоскупка: {text}")
                self._ui(self._notify, f"Автоскупка: {text}", "error")
            finally:
                self._auto_buying = False
                self._buying = False

    # ── purchase ──────────────────────────────────────────────────────────
    def _confirm_buy(self, entry: MarketEntry) -> None:
        if self.client is None:
            self._notify("Сначала войдите в аккаунт", "warning")
            return
        if self._buying:
            self._notify("Другая покупка уже выполняется", "warning")
            return
        message = (
            f"{entry.title()}\n\n"
            f"Коллекция: {entry.collection_title}\n"
            f"Цена: ★ {format_stars(entry.price_stars)}\n\n"
            "Подарок будет куплен на текущий аккаунт. Продолжить?"
        )
        if not ask_confirm(
            self,
            "Купить подарок?",
            message,
            confirm_text="Купить",
        ):
            return
        self._buying = True
        self._set_status(f"Покупаем: {entry.title()}…")

        def worker() -> None:
            client = self.client
            if client is None:
                self._ui(self._buy_failed, "Аккаунт не подключён")
                return
            try:
                msg = self._async.run(buy_resale_gift(client, entry), timeout=90)
                self._ui(self._buy_succeeded, entry.row_key, msg)
            except Exception as exc:
                self._ui(self._buy_failed, format_purchase_error(exc))

        threading.Thread(target=worker, name="market-buy", daemon=True).start()

    def _buy_succeeded(self, key: str, message: str) -> None:
        self._buying = False
        self._bought_keys.add(key)
        self._set_status(message)
        self._notify(message, "success")
        self._remove_entry(key)

    def _buy_failed(self, message: str) -> None:
        self._buying = False
        self._set_status(f"Покупка: {message}")
        self._notify(f"Покупка не удалась: {message}", "error")

    def _open_in_telegram(self, entry: MarketEntry) -> None:
        slug = entry.slug()
        if not slug:
            self._notify("У лота нет slug — открыть в Telegram нельзя", "error")
            return
        url = f"https://t.me/nft/{slug}"
        webbrowser.open(url)
        self._set_status(f"Открыто: {url}")

    def _copy_slug(self, entry: MarketEntry) -> None:
        slug = entry.slug()
        if not slug:
            self._notify("У лота нет slug", "warning")
            return
        try:
            self.clipboard_clear()
            self.clipboard_append(slug)
            self._notify("Slug скопирован", "success")
        except Exception:
            self._notify("Не удалось скопировать slug", "error")

    def _open_data_folder(self) -> None:
        try:
            if os.name == "nt":
                os.startfile(str(APP_DIR))  # type: ignore[attr-defined]
            else:
                webbrowser.open(APP_DIR.as_uri())
        except Exception as exc:
            self._notify(f"Не удалось открыть папку: {exc}", "error")

    # ── accounts view ─────────────────────────────────────────────────────
    def _build_accounts_view(self) -> ctk.CTkFrame:
        view = ctk.CTkFrame(self.views, fg_color="transparent")
        view.grid_columnconfigure(0, weight=1)
        view.grid_rowconfigure(1, weight=1)

        toolbar = ctk.CTkFrame(view, fg_color="transparent")
        toolbar.grid(row=0, column=0, sticky="ew", pady=(2, 10))
        toolbar.grid_columnconfigure(0, weight=1)
        title_row = ctk.CTkFrame(toolbar, fg_color="transparent")
        title_row.grid(row=0, column=0, sticky="w")
        ctk.CTkLabel(
            title_row,
            text="Сохранённые аккаунты",
            font=T.font(11, "bold"),
            text_color=T.TEXT,
            anchor="w",
            height=20,
        ).pack(side="left")
        self.accounts_count = ctk.CTkLabel(
            title_row,
            text="0",
            font=T.font(9),
            text_color=T.MUTED_DARK,
            fg_color=T.SURFACE_ALT,
            corner_radius=4,
            width=24,
            height=18,
        )
        self.accounts_count.pack(side="left", padx=(6, 0))

        self.btn_connect = AppButton(
            toolbar,
            "Подключиться",
            self._connect_client,
            variant="secondary",
            icon_name="link",
            icon_size=13,
            width=122,
            height=32,
            font_size=9,
        )
        self.btn_connect.grid(row=0, column=1, padx=(0, 6))
        self.btn_disconnect = AppButton(
            toolbar,
            "Отключиться",
            self._logout_current,
            variant="secondary",
            width=108,
            height=32,
            font_size=9,
        )
        self.btn_disconnect.grid(row=0, column=2, padx=(0, 8))
        AppButton(
            toolbar,
            "Добавить аккаунт",
            self._login,
            variant="primary",
            icon_name="plus",
            icon_size=13,
            width=144,
            height=32,
            font_size=9,
            bold=True,
        ).grid(row=0, column=3)

        self.accounts_list = ctk.CTkScrollableFrame(
            view,
            fg_color=T.BG,
            corner_radius=0,
            scrollbar_button_color=T.BORDER,
            scrollbar_button_hover_color=T.MUTED_DARK,
        )
        self.accounts_list.grid(row=1, column=0, sticky="nsew")
        self.accounts_list.bind(
            "<Configure>",
            lambda _e: self._schedule_accounts_scrollbar(),
            add="+",
        )
        self.accounts_host = ctk.CTkFrame(self.accounts_list, fg_color="transparent")
        self.accounts_host.pack(fill="both", expand=True)

        storage = SectionCard(
            view,
            "Хранилище сессий",
            "Файлы аккаунтов хранятся локально в профиле приложения.",
        )
        storage.grid(row=2, column=0, sticky="ew", pady=(14, 12))
        storage.body.grid_columnconfigure(0, weight=0)
        storage.body.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(
            storage.body,
            text="",
            image=T.icon("folder", 15, T.MUTED),
            width=18,
        ).grid(row=0, column=0, padx=(0, 8))
        ctk.CTkLabel(
            storage.body,
            text=str(APP_DIR),
            font=T.mono_font(9),
            text_color=T.MUTED,
            anchor="w",
            justify="left",
            wraplength=520,
            height=16,
        ).grid(row=0, column=1, sticky="ew")
        AppButton(
            storage.body,
            "Открыть папку",
            self._open_data_folder,
            variant="secondary",
            width=112,
            height=28,
            font_size=9,
        ).grid(row=0, column=2, padx=(8, 0))
        return view

    def _refresh_accounts_view(self) -> None:
        if not hasattr(self, "accounts_host") or not self.accounts_host.winfo_exists():
            return
        for child in self.accounts_host.winfo_children():
            try:
                child.destroy()
            except Exception:
                pass

        accounts = list_accounts(self.settings)
        active = get_active_account_id(self.settings)
        try:
            self.accounts_count.configure(text=str(len(accounts)))
            self.btn_connect.configure(
                state="normal" if accounts and self.client is None else "disabled"
            )
            self.btn_disconnect.configure(
                state="normal" if self.client is not None else "disabled"
            )
        except Exception:
            pass

        if not accounts:
            EmptyState(
                self.accounts_host,
                "Нет сохранённых аккаунтов",
                "Добавьте аккаунт Telegram, чтобы сканировать маркет и покупать "
                "подарки за Stars.",
                action_text="Добавить аккаунт",
                action=self._login,
                icon_name="accounts",
            ).pack(fill="both", expand=True)
            self._set_scrollbar_visible(self.accounts_list, False)
            return

        self._set_scrollbar_visible(self.accounts_list, False)
        for account in accounts:
            account_id = str(account.get("id"))
            is_active = account_id == active
            details: List[str] = []
            user_id = account.get("user_id")
            if user_id:
                details.append(f"ID {user_id}")
            phone = str(account.get("phone") or "").strip()
            if phone:
                details.append(phone)
            if is_active and self.client is not None:
                details.append("подключён")
            row = AccountRow(
                self.accounts_host,
                account_label(account),
                " · ".join(details) or "Telegram",
                active=is_active,
                on_select=lambda aid=account_id: self._switch_account(aid),
                on_delete=lambda aid=account_id: self._delete_account(aid),
                on_connect=(
                    self._connect_client
                    if is_active and self.client is None
                    else None
                ),
            )
            row.pack(fill="x")
        self._schedule_accounts_scrollbar()

    def _schedule_accounts_scrollbar(self) -> None:
        if self._accounts_scroll_after is not None:
            return
        self._accounts_scroll_after = self.after(
            80, self._sync_accounts_scrollbar
        )

    def _sync_accounts_scrollbar(self) -> None:
        self._accounts_scroll_after = None
        try:
            viewport = self.accounts_list._parent_canvas.winfo_height()
            needed = self.accounts_host.winfo_reqheight() > viewport + 2
            self._set_scrollbar_visible(self.accounts_list, needed)
        except Exception:
            pass

    def _delete_account(self, account_id: str) -> None:
        if self._buying or self._auto_buying:
            self._notify("Дождитесь завершения покупки", "warning")
            return
        account = find_account(self.settings, account_id)
        name = account_label(account) if account else account_id
        if not ask_confirm(
            self,
            "Удалить аккаунт?",
            f"Аккаунт «{name}» и файл сессии будут удалены с диска.\n"
            "Это действие нельзя отменить.",
            confirm_text="Удалить",
            danger=True,
        ):
            return

        self._set_status(f"Удаляем аккаунт {name}…")
        self._auto_buy_abort = True

        def worker() -> None:
            with self._client_lock:
                try:
                    was_active = (
                        str(get_active_account_id(self.settings)) == account_id
                    )
                    if self._scan_thread and self._scan_thread.is_alive():
                        if self._scanner is not None:
                            self._scanner.cancel()
                        self._scan_thread.join(timeout=5)
                    if was_active:
                        client = self.client
                        self.client = None
                        if client is not None:
                            try:
                                self._async.run(client.disconnect(), timeout=5)
                            except Exception:
                                pass
                    self.settings = remove_account(self.settings, account_id)
                    self._ui(self._after_account_removed, name, was_active)
                except Exception as exc:
                    self._ui(self._notify, f"Не удалось удалить аккаунт: {exc}", "error")

        threading.Thread(target=worker, name="account-delete", daemon=True).start()

    def _after_account_removed(self, name: str, was_active: bool) -> None:
        self._refresh_account_selector()
        self._refresh_accounts_view()
        self._notify(f"Аккаунт {name} удалён", "success")
        self._set_status(f"Аккаунт {name} удалён")
        if not was_active:
            return
        remaining = list_accounts(self.settings)
        if remaining:
            self._switch_account(get_active_account_id(self.settings))
        else:
            self._set_connection("offline", "Не подключён")

    def _logout_current(self) -> None:
        if self.client is None:
            self._notify("Нет активного подключения", "info")
            return
        if self._buying or self._auto_buying:
            self._notify("Дождитесь завершения покупки", "warning")
            return
        self._auto_buy_abort = True
        self._set_connection("connecting", "Отключаемся…")

        def worker() -> None:
            client = self.client
            self.client = None
            if self._scanner is not None:
                self._scanner.cancel()
            if client is not None:
                try:
                    self._async.run(client.disconnect(), timeout=5)
                except Exception:
                    pass
            self._ui(self._after_logout)

        threading.Thread(target=worker, name="account-logout", daemon=True).start()

    def _after_logout(self) -> None:
        self._refresh_accounts_view()
        self._refresh_account_selector()
        self._set_connection("offline", "Не подключён")
        self._set_status("Вы отключились от аккаунта")
        self._notify("Сессия сохранена, подключение закрыто", "info")

    def _refresh_account_selector(self) -> None:
        if not hasattr(self, "account_menu"):
            return
        accounts = list_accounts(self.settings)
        if not accounts:
            self.account_menu.configure(values=[], state="disabled")
            self.account_menu.set("—")
            self.account_var.set("— нет аккаунтов —")
            self._account_id_map = {}
            return

        labels: List[str] = []
        id_by_label: Dict[str, str] = {}
        for account in accounts:
            label = account_label(account)
            base = label
            number = 2
            while label in id_by_label:
                label = f"{base} ({number})"
                number += 1
            id_by_label[label] = str(account["id"])
            labels.append(label)

        self.account_menu.configure(values=labels, state="normal")
        active_id = get_active_account_id(self.settings)
        selected = labels[0]
        for text, account_id in id_by_label.items():
            if account_id == active_id:
                selected = text
                break
        self.account_var.set(selected)
        self.account_menu.set(selected)
        self._account_id_map = id_by_label

    def _on_account_selected(self, choice: str) -> None:
        account_id = self._account_id_map.get(choice)
        if not account_id:
            return
        if account_id == get_active_account_id(self.settings):
            if self.client is None:
                self._connect_client()
            return
        self._switch_account(account_id)

    def _switch_account(self, account_id: str) -> None:
        if self._buying or self._auto_buying:
            self._notify("Дождитесь завершения покупки", "warning")
            self._refresh_account_selector()
            return
        self._auto_buy_abort = True
        if self._scan_thread and self._scan_thread.is_alive():
            self._stop_scan()
        self._set_connection("connecting", "Переключаем аккаунт…")
        try:
            self.account_menu.configure(state="disabled")
        except Exception:
            pass
        previous_settings = self.settings

        def worker() -> None:
            with self._client_lock:
                client = None
                try:
                    if self._scan_thread and self._scan_thread.is_alive():
                        self._scan_thread.join(timeout=6)
                    old_client = self.client
                    self.client = None
                    if old_client is not None:
                        try:
                            self._async.run(old_client.disconnect(), timeout=5)
                        except Exception:
                            pass
                    self.settings = set_active_account(previous_settings, account_id)
                    client = make_client(self.settings)
                    ok, name = self._async.run(
                        connect_authorized(client), timeout=60
                    )
                    if not ok:
                        try:
                            self._async.run(client.disconnect(), timeout=5)
                        except Exception:
                            pass
                        client = None
                        raise RuntimeError("Сессия устарела — войдите снова")
                    self.client = client
                    client = None
                    self._ui(self._after_account_switched, name)
                except Exception as exc:
                    if client is not None:
                        try:
                            self._async.run(client.disconnect(), timeout=5)
                        except Exception:
                            pass
                    self.settings = previous_settings
                    try:
                        save_settings(previous_settings)
                    except OSError:
                        pass
                    self._ui(self._switch_failed, str(exc))

        threading.Thread(target=worker, name="account-switch", daemon=True).start()

    def _after_account_switched(self, name: str) -> None:
        account = get_active_account(self.settings)
        label = account_label(account) if account else name
        self._reset_purchase_state()
        self._refresh_account_selector()
        self._refresh_accounts_view()
        self._set_connection("online", f"Онлайн · {label}")
        self._set_status(f"Аккаунт: {label}")
        self._notify(f"Подключено: {label}", "success")
        if self.settings.get("auto_refresh"):
            self.after(500, self._start_scan)
        elif self.settings.get("auto_refresh_list"):
            self._schedule_auto_refresh_timer()

    def _switch_failed(self, message: str) -> None:
        self._refresh_account_selector()
        self._set_connection("error", "Ошибка подключения")
        self._set_status(f"Не удалось переключить аккаунт: {message}")
        self._notify(f"Не удалось переключить аккаунт: {message}", "error")

    # ── connection / login ────────────────────────────────────────────────
    def _connect_client(self) -> None:
        if self._closing:
            return
        if self.client is not None:
            return
        if not list_accounts(self.settings):
            self._set_connection("offline", "Нет аккаунтов")
            return
        self._set_connection("connecting", "Подключение…")
        try:
            self.btn_connect.configure(state="disabled")
        except Exception:
            pass

        def worker() -> None:
            with self._client_lock:
                client = None
                try:
                    client = make_client(self.settings)
                    ok, name = self._async.run(
                        connect_authorized(client), timeout=60
                    )
                    if ok:
                        self.client = client
                        client = None
                        self._ui(self._after_connected, name)
                    else:
                        try:
                            self._async.run(client.disconnect(), timeout=5)
                        except Exception:
                            pass
                        client = None
                        self._ui(
                            self._connect_failed,
                            "Сессия устарела — войдите в аккаунт снова",
                        )
                except Exception as exc:
                    if client is not None:
                        try:
                            self._async.run(client.disconnect(), timeout=5)
                        except Exception:
                            pass
                    self._ui(self._connect_failed, str(exc))

        threading.Thread(target=worker, name="account-connect", daemon=True).start()

    def _after_connected(self, name: str) -> None:
        account = get_active_account(self.settings)
        label = account_label(account) if account else name
        self._refresh_account_selector()
        self._refresh_accounts_view()
        self._set_connection("online", f"Онлайн · {label}")
        self._set_status(f"Вошли как {label}")
        if self.settings.get("auto_refresh"):
            self.after(500, self._start_scan)
        elif self.settings.get("auto_refresh_list"):
            self._schedule_auto_refresh_timer()

    def _connect_failed(self, message: str) -> None:
        self._refresh_accounts_view()
        self._set_connection("error", "Не удалось подключиться")
        self._set_status(message)
        self._notify(message, "error")

    def _login(self) -> None:
        if self._buying or self._auto_buying:
            self._notify("Дождитесь завершения покупки", "warning")
            return
        if self._scan_thread and self._scan_thread.is_alive():
            self._stop_scan()
        if self._login_dialog is not None:
            try:
                if self._login_dialog.winfo_exists():
                    self._login_dialog.lift()
                    self._login_dialog.focus_force()
                    return
            except Exception:
                self._login_dialog = None
        dialog = LoginDialog(self, self.settings)
        self._login_dialog = dialog

        def clear(_event=None) -> None:
            if self._login_dialog is dialog:
                self._login_dialog = None

        dialog.bind("<Destroy>", clear, add="+")

    def _after_login_ok(self, settings: dict, client: TelegramClient, name: str) -> None:
        old_client = self.client
        self.settings = settings
        self.client = client
        self._reset_purchase_state()
        if old_client is not None and old_client is not client:
            threading.Thread(
                target=self._safe_disconnect, args=(old_client,), daemon=True
            ).start()

        account = get_active_account(settings)
        label = account_label(account) if account else name
        self._refresh_account_selector()
        self._refresh_accounts_view()
        self._set_connection("online", f"Онлайн · {label}")
        self._set_status(f"Вошли как {label}")
        self._notify(f"Вошли как {label}", "success")
        if settings.get("auto_refresh"):
            self.after(500, self._start_scan)
        elif settings.get("auto_refresh_list"):
            self._schedule_auto_refresh_timer()

    def _safe_disconnect(self, client: TelegramClient) -> None:
        try:
            self._async.run(client.disconnect(), timeout=5)
        except Exception:
            pass

    def _disconnect_login_client(self) -> None:
        client = self._login_client
        self._login_client = None
        if client is not None:
            threading.Thread(
                target=self._safe_disconnect, args=(client,), daemon=True
            ).start()

    def send_login_code(
        self,
        settings: dict,
        phone: str,
        on_ok: Callable[[str], None],
        on_err: Callable[[str], None],
    ) -> None:
        def worker() -> None:
            try:
                settings2 = coerce_api_settings(settings)
                self.settings = settings2
                save_settings(settings2)
                self._disconnect_login_client()
                clear_phone_login_session()
                self._login_client = make_phone_login_client(settings2)
                normalized, code_hash = self._async.run(
                    send_phone_code(self._login_client, phone), timeout=90
                )
                self._login_phone = normalized
                self._phone_code_hash = code_hash
                self._ui(on_ok, normalized)
            except Exception as exc:
                self._disconnect_login_client()
                message = str(exc)
                self._ui(on_err, message)

        threading.Thread(target=worker, name="login-send-code", daemon=True).start()

    def complete_phone_login(
        self,
        settings: dict,
        code: str,
        cloud_password: str,
        on_ok: Callable[[str], None],
        on_err: Callable[[str], None],
    ) -> None:
        def worker() -> None:
            try:
                settings2 = coerce_api_settings(settings)
                self.settings = settings2
                save_settings(settings2)
                if not self._login_phone or not self._phone_code_hash:
                    raise ValueError("Сначала нажмите «Отправить код»")
                if self._login_client is None:
                    self._login_client = make_phone_login_client(settings2)
                login_client = self._login_client
                self._async.run(
                    sign_in_with_code(
                        login_client,
                        self._login_phone,
                        code,
                        self._phone_code_hash,
                        cloud_password or None,
                    ),
                    timeout=90,
                )
                new_settings, new_client, name = self._async.run(
                    finalize_login(settings2, login_client, phone=self._login_phone),
                    timeout=90,
                )
                self._login_phone = ""
                self._phone_code_hash = ""
                self._login_client = None
                clear_phone_login_session()
                self._ui(self._after_login_ok, new_settings, new_client, name)
                self._ui(on_ok, name)
            except PhoneCodeInvalidError:
                self._ui(on_err, "Неверный код")
            except PhoneCodeExpiredError:
                self._phone_code_hash = ""
                self._ui(on_err, "Код истёк — запросите новый")
            except ValueError as exc:
                self._ui(on_err, str(exc))
            except Exception as exc:
                self._ui(on_err, str(exc))

        threading.Thread(target=worker, name="login-phone", daemon=True).start()

    def login_from_tdata_path(
        self,
        settings: dict,
        tdata_path: str,
        on_ok: Callable[[str], None],
        on_err: Callable[[str], None],
    ) -> None:
        def worker() -> None:
            client = None
            try:
                self.settings = settings
                save_settings(settings)
                api_id = int(settings["api_id"]) if settings.get("api_id") else None
                api_hash = str(settings.get("api_hash") or "").strip() or None
                tmp_session = APP_DIR / "sessions" / "_tdata_import"
                client = self._async.run(
                    login_from_tdata(
                        Path(tdata_path),
                        tmp_session,
                        api_id,
                        api_hash,
                    ),
                    timeout=120,
                )
                new_settings, new_client, name = self._async.run(
                    finalize_login(settings, client), timeout=90
                )
                self._ui(self._after_login_ok, new_settings, new_client, name)
                self._ui(on_ok, name)
            except BaseException as exc:
                if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                    raise
                if client is not None:
                    try:
                        self._async.run(client.disconnect(), timeout=5)
                    except Exception:
                        pass
                self._ui(on_err, str(exc))
            finally:
                try:
                    clear_tdata_import_session()
                except Exception:
                    pass

        threading.Thread(target=worker, name="login-tdata", daemon=True).start()

    # ── settings view ─────────────────────────────────────────────────────
    def _build_settings_view(self) -> ctk.CTkFrame:
        view = ctk.CTkFrame(self.views, fg_color="transparent")
        view.grid_columnconfigure(0, weight=1)
        view.grid_rowconfigure(0, weight=1)

        scroll = ctk.CTkScrollableFrame(
            view,
            fg_color=T.BG,
            corner_radius=0,
            scrollbar_button_color=T.BORDER,
            scrollbar_button_hover_color=T.MUTED_DARK,
        )
        self.settings_scroll = scroll
        scroll.grid(row=0, column=0, sticky="nsew")
        scroll.grid_columnconfigure(0, weight=1)

        inner = ctk.CTkFrame(scroll, fg_color="transparent")
        inner.pack(fill="x", expand=True)
        inner.grid_columnconfigure(0, weight=1)

        appearance = SectionCard(
            inner,
            "Внешний вид",
            "Тема применяется сразу. Системная тема следует оформлению Windows.",
        )
        appearance.pack(fill="x", pady=(0, 22))
        appearance.body.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(
            appearance.body,
            text="Тема приложения",
            font=T.font(10, "bold"),
            text_color=T.TEXT,
            anchor="w",
            height=18,
        ).grid(row=0, column=0, sticky="w")
        ctk.CTkLabel(
            appearance.body,
            text="Тёмная, светлая или системная.",
            font=T.font(9),
            text_color=T.MUTED,
            anchor="w",
            height=15,
        ).grid(row=1, column=0, sticky="w", pady=(2, 0))
        self._theme_control = SegmentedControl(
            appearance.body,
            [("system", "Системная"), ("dark", "Тёмная"), ("light", "Светлая")],
            self._on_theme_selected,
            height=30,
        )
        self._theme_control.grid(row=0, column=1, rowspan=2, sticky="e", padx=(16, 0))

        scanning = SectionCard(
            inner,
            "Сканирование маркета",
            "Параметры запросов к Telegram. Большие значения дают больше лотов, "
            "но увеличивают время сканирования.",
        )
        scanning.pack(fill="x", pady=(0, 22))
        scan_body = scanning.body
        scan_body.grid_columnconfigure(0, weight=1, uniform="scan")
        scan_body.grid_columnconfigure(1, weight=1, uniform="scan")
        scan_fields = (
            ("display_count", "Сколько показывать", "30"),
            ("max_collections", "Макс. коллекций", "50"),
            ("per_type_limit", "Лотов с коллекции", "2"),
            ("parallel_requests", "Параллельных запросов", "10"),
        )
        for index, (key, label, placeholder) in enumerate(scan_fields):
            field = LabeledEntry(scan_body, label, placeholder)
            field.grid(
                row=index // 2,
                column=index % 2,
                sticky="ew",
                padx=(0, 8) if index % 2 == 0 else (8, 0),
                pady=(0, 10) if index < 2 else (0, 0),
            )
            self._settings_entries[key] = field

        auto = SectionCard(
            inner,
            "Автоматизация",
            "Автообновление и автоскупка работают, пока приложение запущено "
            "и аккаунт подключён.",
        )
        auto.pack(fill="x", pady=(0, 22))
        auto_body = auto.body
        auto_body.grid_columnconfigure(0, weight=1, uniform="auto")
        auto_body.grid_columnconfigure(1, weight=1, uniform="auto")

        self._settings_checks["auto_refresh"] = ToggleRow(
            auto_body,
            "Сканировать при входе",
            "Запускать маркет сразу после подключения аккаунта.",
        )
        self._settings_checks["auto_refresh"].grid(
            row=0, column=0, columnspan=2, sticky="ew", pady=(0, 10)
        )
        self._settings_checks["auto_refresh_list"] = ToggleRow(
            auto_body,
            "Автообновление списка",
            "Периодически обновлять лоты, пока приложение открыто.",
        )
        self._settings_checks["auto_refresh_list"].grid(
            row=1, column=0, columnspan=2, sticky="ew", pady=(0, 10)
        )
        interval = LabeledEntry(
            auto_body, "Интервал автообновления, сек", "60"
        )
        interval.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(0, 12))
        self._settings_entries["auto_refresh_interval_sec"] = interval

        ctk.CTkFrame(
            auto_body, height=1, fg_color=T.BORDER_SOFT, corner_radius=0
        ).grid(row=3, column=0, columnspan=2, sticky="ew", pady=(0, 12))

        self._settings_checks["auto_buy_enabled"] = ToggleRow(
            auto_body,
            "Автоскупка",
            "Покупать лоты дешевле указанной цены без подтверждения.",
        )
        self._settings_checks["auto_buy_enabled"].grid(
            row=4, column=0, columnspan=2, sticky="ew", pady=(0, 10)
        )
        price = LabeledEntry(auto_body, "Максимальная цена, Stars", "500")
        price.grid(row=5, column=0, sticky="ew", padx=(0, 8), pady=(0, 10))
        self._settings_entries["auto_buy_max_price"] = price
        limit = LabeledEntry(
            auto_body, "Покупок за одно сканирование", "3"
        )
        limit.grid(row=5, column=1, sticky="ew", padx=(8, 0), pady=(0, 10))
        self._settings_entries["auto_buy_max_per_scan"] = limit
        self._settings_checks["auto_buy_skip_signed"] = ToggleRow(
            auto_body,
            "Не покупать лоты с подписью",
            "Подписанные подарки обычно имеют меньшую ликвидность.",
        )
        self._settings_checks["auto_buy_skip_signed"].grid(
            row=6, column=0, columnspan=2, sticky="ew"
        )

        self._settings_checks["auto_refresh_list"].configure(
            command=self._update_setting_states
        )
        self._settings_checks["auto_buy_enabled"].configure(
            command=self._update_setting_states
        )

        api = SectionCard(
            inner,
            "API Telegram",
            "Для входа по номеру нужны api_id и api_hash с my.telegram.org. "
            "Для импорта tdata их можно оставить пустыми.",
        )
        api.pack(fill="x", pady=(0, 20))
        api_body = api.body
        api_body.grid_columnconfigure(0, weight=1, uniform="api")
        api_body.grid_columnconfigure(1, weight=1, uniform="api")
        api_id = LabeledEntry(api_body, "api_id", "например 12345678")
        api_id.grid(row=0, column=0, sticky="ew", padx=(0, 8))
        self._settings_entries["api_id"] = api_id
        api_hash = LabeledEntry(api_body, "api_hash", "строка с my.telegram.org")
        api_hash.grid(row=0, column=1, sticky="ew", padx=(8, 0))
        self._settings_entries["api_hash"] = api_hash
        ctk.CTkButton(
            api_body,
            text="Открыть my.telegram.org/apps",
            image=T.icon("arrow-up-right", 12, T.INFO),
            compound="left",
            height=28,
            corner_radius=T.RADIUS,
            font=T.font(9),
            fg_color="transparent",
            hover_color=T.ACCENT_SOFT,
            text_color=T.INFO,
            anchor="w",
            command=lambda: webbrowser.open("https://my.telegram.org/apps"),
        ).grid(row=1, column=0, columnspan=2, sticky="w", pady=(8, 0))

        bar = ctk.CTkFrame(view, height=54, fg_color=T.BG, corner_radius=0)
        bar.grid(row=1, column=0, sticky="ew")
        bar.grid_propagate(False)
        ctk.CTkFrame(
            bar, height=1, fg_color=T.BORDER, corner_radius=0
        ).place(relx=0, rely=0, relwidth=1.0, anchor="nw")
        bar_inner = ctk.CTkFrame(bar, fg_color="transparent")
        bar_inner.pack(fill="both", expand=True, pady=(10, 0))
        self._settings_error = ctk.CTkLabel(
            bar_inner,
            text="",
            font=T.font(9),
            text_color=T.DANGER,
            anchor="w",
            height=16,
        )
        self._settings_error.pack(side="left", fill="x", expand=True)
        AppButton(
            bar_inner,
            "Сохранить настройки",
            self._save_settings,
            variant="primary",
            icon_name="check",
            icon_size=13,
            width=180,
            height=34,
            font_size=10,
            bold=True,
        ).pack(side="right")
        return view

    def _populate_settings_form(self) -> None:
        if not hasattr(self, "_settings_entries"):
            return
        values = {
            "api_id": str(self.settings.get("api_id") or ""),
            "api_hash": str(self.settings.get("api_hash") or ""),
            "display_count": str(self.settings.get("display_count", 30)),
            "max_collections": str(self.settings.get("max_collections", 50)),
            "per_type_limit": str(self.settings.get("per_type_limit", 2)),
            "parallel_requests": str(self.settings.get("parallel_requests", 10)),
            "auto_refresh_interval_sec": str(
                self.settings.get("auto_refresh_interval_sec", 60)
            ),
            "auto_buy_max_price": str(self.settings.get("auto_buy_max_price", 0)),
            "auto_buy_max_per_scan": str(
                self.settings.get("auto_buy_max_per_scan", 3)
            ),
        }
        for entry in self._settings_entries.values():
            entry.configure(state="normal")
        for key, entry in self._settings_entries.items():
            entry.delete(0, "end")
            if values.get(key):
                entry.insert(0, values[key])
        for key, check in self._settings_checks.items():
            if self.settings.get(key):
                check.select()
            else:
                check.deselect()
        if self._theme_control is not None:
            self._theme_control.set(
                str(self.settings.get("appearance_mode") or "system")
            )
        if self._settings_error is not None:
            self._settings_error.configure(text="")
        self._update_setting_states()

    def _update_setting_states(self) -> None:
        auto_buy = self._settings_checks.get("auto_buy_enabled")
        enabled = bool(auto_buy.get()) if auto_buy is not None else False
        for key in ("auto_buy_max_price", "auto_buy_max_per_scan"):
            entry = self._settings_entries.get(key)
            if entry is not None:
                entry.configure(
                    state="normal" if enabled else "disabled",
                    text_color=T.TEXT if enabled else T.MUTED_DARK,
                )
        auto_refresh = self._settings_checks.get("auto_refresh_list")
        interval_enabled = bool(auto_refresh.get()) if auto_refresh is not None else False
        interval = self._settings_entries.get("auto_refresh_interval_sec")
        if interval is not None:
            interval.configure(
                state="normal" if interval_enabled else "disabled",
                text_color=T.TEXT if interval_enabled else T.MUTED_DARK,
            )
        skip_signed = self._settings_checks.get("auto_buy_skip_signed")
        if skip_signed is not None:
            skip_signed.configure(state="normal" if enabled else "disabled")

    def _read_setting_int(
        self, key: str, label: str, minimum: int, maximum: int, default: int
    ) -> int:
        entry = self._settings_entries.get(key)
        raw = entry.get().strip() if entry is not None else ""
        if not raw:
            return default
        try:
            value = int(raw)
        except ValueError as exc:
            raise ValueError(f"{label}: нужно целое число") from exc
        if value < minimum or value > maximum:
            raise ValueError(f"{label}: допустимо от {minimum} до {maximum}")
        return value

    def _save_settings(self) -> None:
        if self._settings_error is not None:
            self._settings_error.configure(text="")
        try:
            display_count = self._read_setting_int(
                "display_count", "Сколько показывать", 1, 200, 30
            )
            max_collections = self._read_setting_int(
                "max_collections", "Макс. коллекций", 1, 300, 50
            )
            per_type_limit = self._read_setting_int(
                "per_type_limit", "Лотов с коллекции", 1, 50, 2
            )
            parallel_requests = self._read_setting_int(
                "parallel_requests", "Параллельных запросов", 2, 24, 10
            )
            auto_refresh_list_on = bool(
                self._settings_checks["auto_refresh_list"].get()
            )
            auto_buy_on = bool(self._settings_checks["auto_buy_enabled"].get())
            if auto_refresh_list_on:
                interval = self._read_setting_int(
                    "auto_refresh_interval_sec",
                    "Интервал автообновления",
                    5,
                    3600,
                    60,
                )
            else:
                interval = int(self.settings.get("auto_refresh_interval_sec") or 60)
            if auto_buy_on:
                auto_buy_price = self._read_setting_int(
                    "auto_buy_max_price", "Макс. цена", 0, 10_000_000, 0
                )
                auto_buy_limit = self._read_setting_int(
                    "auto_buy_max_per_scan", "Макс. покупок", 1, 50, 3
                )
            else:
                auto_buy_price = int(self.settings.get("auto_buy_max_price") or 0)
                auto_buy_limit = int(
                    self.settings.get("auto_buy_max_per_scan") or 3
                )

            raw_id = self._settings_entries["api_id"].get().strip()
            raw_hash = self._settings_entries["api_hash"].get().strip()
            data = dict(self.settings)
            if raw_id or raw_hash:
                if not raw_id or not raw_hash:
                    raise ValueError("Укажите и api_id, и api_hash, или оставьте оба пустыми")
                try:
                    data["api_id"] = int(raw_id)
                except ValueError as exc:
                    raise ValueError("api_id должен быть числом") from exc
                data["api_hash"] = raw_hash

            data["display_count"] = display_count
            data["max_collections"] = max_collections
            data["per_type_limit"] = per_type_limit
            data["parallel_requests"] = parallel_requests
            data["auto_refresh"] = bool(self._settings_checks["auto_refresh"].get())
            data["auto_refresh_list"] = auto_refresh_list_on
            data["auto_refresh_interval_sec"] = interval
            data["auto_buy_enabled"] = auto_buy_on
            data["auto_buy_max_price"] = auto_buy_price
            data["auto_buy_max_per_scan"] = auto_buy_limit
            data["auto_buy_skip_signed"] = bool(
                self._settings_checks["auto_buy_skip_signed"].get()
            )
            if self._theme_control is not None:
                data["appearance_mode"] = self._theme_control.get()
            rect, maximized = self._window_state_values()
            if rect:
                data["window_rect"] = list(rect)
            data["window_maximized"] = maximized

            if data["auto_buy_enabled"] and data["auto_buy_max_price"] <= 0:
                raise ValueError("Для автоскупки укажите макс. цену больше 0")

            data = coerce_api_settings(data)
            save_settings(data)
            self.settings = data
        except ValueError as exc:
            if self._settings_error is not None:
                self._settings_error.configure(text=str(exc), text_color=T.DANGER)
            return
        except OSError as exc:
            if self._settings_error is not None:
                self._settings_error.configure(
                    text=f"Не удалось сохранить: {exc}", text_color=T.DANGER
                )
            return

        if self._settings_error is not None:
            self._settings_error.configure(text="Сохранено", text_color=T.SUCCESS)
        if self.entries:
            kept = sorted(self.entries, key=lambda item: item.price_stars)[:display_count]
            if len(kept) != len(self.entries):
                self.entries = kept
                self._render_market(self.entries)
            else:
                self._update_stats(self._filtered_entries())
        self._schedule_auto_refresh_timer()
        self._notify("Настройки сохранены", "success")
        self._set_status("Настройки сохранены")

    # ── appearance ────────────────────────────────────────────────────────
    def _capture_settings_form(self) -> Optional[Dict[str, Any]]:
        if not self._settings_entries:
            return None
        try:
            return {
                "values": {
                    key: entry.get() for key, entry in self._settings_entries.items()
                },
                "checks": {
                    key: bool(check.get()) for key, check in self._settings_checks.items()
                },
            }
        except Exception:
            return None

    def _restore_settings_form(self, state: Dict[str, Any]) -> None:
        if not state:
            return
        values = state.get("values") or {}
        for key, value in values.items():
            entry = self._settings_entries.get(key)
            if entry is None:
                continue
            try:
                entry.configure(state="normal")
                entry.delete(0, "end")
                if value:
                    entry.insert(0, value)
            except Exception:
                pass
        checks = state.get("checks") or {}
        for key, value in checks.items():
            check = self._settings_checks.get(key)
            if check is None:
                continue
            try:
                check.select() if value else check.deselect()
            except Exception:
                pass
        self._update_setting_states()

    def _refresh_theme_button(self) -> None:
        try:
            self.btn_theme.set_icon("sun" if T.is_dark() else "moon")
        except Exception:
            pass

    def _toggle_theme_quick(self) -> None:
        if self._buying or self._auto_buying:
            self._notify("Дождитесь завершения покупки", "warning")
            return
        mode = "light" if T.is_dark() else "dark"
        self._apply_theme_mode(mode, force=True)

    def _on_theme_selected(self, mode: str) -> None:
        if self._buying or self._auto_buying:
            self._notify("Дождитесь завершения покупки", "warning")
            if self._theme_control is not None:
                self._theme_control.set(T.THEME_MODE)
            return
        self._apply_theme_mode(mode, force=True)

    def _apply_theme_mode(self, mode: str, force: bool = False) -> None:
        mode = mode if mode in ("system", "dark", "light") else "system"
        resolved = T.resolve_theme(mode)
        if (
            not force
            and mode == T.THEME_MODE
            and resolved == T.RESOLVED_THEME
        ):
            return
        if self._buying or self._auto_buying:
            self._notify("Дождитесь завершения покупки", "warning")
            return
        if self._login_dialog is not None:
            return
        state = self._capture_settings_form()
        search = ""
        try:
            search = self.search_entry.get()
        except Exception:
            pass
        view = self._current_view
        rect, maximized = self._window_state_values()
        if rect:
            self.settings["window_rect"] = list(rect)
        self.settings["window_maximized"] = maximized
        self.settings["appearance_mode"] = mode
        try:
            save_settings(self.settings)
        except OSError:
            pass
        T.apply_theme(mode)
        ctk.set_appearance_mode(T.RESOLVED_THEME)
        self._rebuild_ui(view, search, state)

    def _rebuild_ui(
        self,
        view: str,
        search: str,
        form_state: Optional[Dict[str, Any]],
    ) -> None:
        self._rebuild_in_progress = True
        try:
            self.configure(fg_color=T.BG)
        except Exception:
            pass
        for attr in ("_render_after_id", "_search_after_id"):
            value = getattr(self, attr, None)
            if value is not None:
                try:
                    self.after_cancel(value)
                except Exception:
                    pass
                setattr(self, attr, None)
        if self._progress_hide_after is not None:
            try:
                self.after_cancel(self._progress_hide_after)
            except Exception:
                pass
            self._progress_hide_after = None
        for child in list(self.winfo_children()):
            try:
                child.destroy()
            except Exception:
                pass
        self._cards = {}
        self._market_empty = None
        self._toast = None
        self._settings_entries = {}
        self._settings_checks = {}
        self._settings_error = None
        self._theme_control = None

        self._build_shell()
        self._show_view(view)
        self._refresh_account_selector()
        self._refresh_accounts_view()
        if search:
            try:
                self.search_entry.insert(0, search)
            except Exception:
                pass
        if view == "settings":
            if form_state:
                self._restore_settings_form(form_state)
            else:
                self._populate_settings_form()
        if self.entries:
            self._render_market(self.entries)
        else:
            self._show_market_empty()
        self._apply_status(self._last_status)
        self._apply_connection(self._connection_state, self._connection_text)
        if self._scan_thread and self._scan_thread.is_alive():
            self._set_scan_ui_running(True)
            done, total, _found = self._scan_progress
            if total > 0:
                self.progress.set(max(0.0, min(1.0, done / total)))
                self.stats.set_value("collections", str(done), unit=f"/ {total}")
        self._refresh_theme_button()
        refresh_window_chrome(self)
        if self._fullscreen:
            try:
                self.titlebar.grid_remove()
            except Exception:
                pass
        try:
            self.titlebar.sync_state()
        except Exception:
            pass
        self._rebuild_in_progress = False
        self._market_density_attempts = 0
        self.after(60, self._sync_market_density)

    # ── auto refresh ──────────────────────────────────────────────────────
    def _cancel_auto_refresh_timer(self) -> None:
        if self._auto_refresh_after_id is not None:
            try:
                self.after_cancel(self._auto_refresh_after_id)
            except Exception:
                pass
            self._auto_refresh_after_id = None

    def _schedule_auto_refresh_timer(self) -> None:
        self._cancel_auto_refresh_timer()
        if not self.settings.get("auto_refresh_list"):
            return
        interval = int(self.settings.get("auto_refresh_interval_sec") or 0)
        if interval <= 0 or self.client is None or self._closing:
            return
        self._auto_refresh_after_id = self.after(
            max(5, interval) * 1000, self._on_auto_refresh_timer
        )

    def _on_auto_refresh_timer(self) -> None:
        self._auto_refresh_after_id = None
        if self._closing or not self.settings.get("auto_refresh_list"):
            return
        if self.client is None:
            return
        if self._scan_thread and self._scan_thread.is_alive():
            self._schedule_auto_refresh_timer()
            return
        self._start_scan()

    # ── demo ──────────────────────────────────────────────────────────────
    def _load_demo(self) -> None:
        demo_rows = [
            ("Cube", 11, "Cube", 9, 2600, 12100, "Terra", "Hex", "Midnight"),
            ("Bear", 54, "Bear", 51, 2200, 9800, "Classic", "Stars", "Forest"),
            ("Rose", 92, "Rose", 77, 1600, 7300, "Bloom", "Petals", "Dawn"),
            ("Heart", 221, "Heart", 88, 900, 6400, "Classic", "Love", "Night"),
            ("Cake", 118, "Cake", 142, 1400, 11250, "Candy", "Sprinkles", "Party"),
            ("Star", 317, "Star", 305, 480, 3200, "Gold", "Shine", "Space"),
            (
                "Delicious Cake",
                1188,
                "Delicious Cake",
                428,
                260,
                2100,
                "Chocolate",
                "Berries",
                "Picnic",
            ),
            (
                "Durov's Cap",
                1204,
                "Durov's Cap",
                512,
                180,
                1600,
                "Classic",
                "Solid",
                "Studio",
            ),
        ]
        entries: List[MarketEntry] = []
        for row in demo_rows:
            title, num, collection, price, issued, total, model, pattern, backdrop = row
            gift = SimpleNamespace(
                title=title,
                num=num,
                slug=f"demo-{num}",
                attributes=[
                    SimpleNamespace(name=model),
                    SimpleNamespace(name=pattern),
                    SimpleNamespace(name=backdrop),
                ],
                availability_issued=issued,
                availability_total=total,
            )
            entries.append(
                MarketEntry(
                    gift=gift,
                    price_stars=price,
                    collection_title=collection,
                    gift_type_id=1,
                    row_key=f"demo-{num}",
                )
            )
        self._render_market(entries)
        self._scan_progress = (6, 6, len(entries))
        self._update_stats(self._filtered_entries())
        self._set_connection("online", "Демо-режим")
        self._set_status("Демо-данные: интерфейс можно смотреть без Telegram")

    def _take_screenshot(self, path: str) -> None:
        """Dev-помощник: сохранить снимок клиентской области окна."""
        try:
            from PIL import ImageGrab

            self.lift()
            self.focus_force()
            self.update()
            hwnd = getattr(self, "_chrome_hwnd", None) or self.winfo_id()
            image = None
            try:
                image = ImageGrab.grab(window=hwnd)
            except Exception:
                image = None
            if image is None:
                x = self.winfo_rootx()
                y = self.winfo_rooty()
                width = self.winfo_width()
                height = self.winfo_height()
                image = ImageGrab.grab(
                    bbox=(x, y, x + width, y + height),
                    all_screens=True,
                )
            image.save(path)
            print(f"screenshot: {path} ({image.width}x{image.height})")
        except Exception as exc:
            print(f"screenshot failed: {exc}")
        finally:
            self.after(150, self._on_close)

    # ── shutdown ──────────────────────────────────────────────────────────
    def _on_close(self) -> None:
        if self._closing:
            return
        self._closing = True
        self._auto_buy_abort = True
        self._cancel_auto_refresh_timer()
        self._cancel_progress_hide()
        for attr in (
            "_search_after_id",
            "_render_after_id",
            "_theme_poll_after",
            "_accounts_scroll_after",
            "_market_scroll_after",
            "_drain_after_id",
            "_market_density_after",
        ):
            value = getattr(self, attr, None)
            if value is not None:
                try:
                    self.after_cancel(value)
                except Exception:
                    pass
                setattr(self, attr, None)
        if self._toast is not None:
            try:
                self._toast.hide()
            except Exception:
                pass
        self._save_window_state()
        if self._scanner is not None:
            self._scanner.cancel()

        try:
            self._executor.shutdown(wait=False, cancel_futures=True)
        except TypeError:
            self._executor.shutdown(wait=False)

        client = self.client
        self.client = None
        if client is not None:
            try:
                self._async.run(client.disconnect(), timeout=2)
            except Exception:
                pass

        login_client = self._login_client
        self._login_client = None
        if login_client is not None:
            try:
                self._async.run(login_client.disconnect(), timeout=2)
            except Exception:
                pass
        try:
            clear_phone_login_session()
        except Exception:
            pass
        try:
            clear_tdata_import_session()
        except Exception:
            pass

        self._async.stop()
        try:
            self.destroy()
        except Exception:
            pass


def main() -> None:
    parser = argparse.ArgumentParser(description=T.APP_NAME)
    parser.add_argument(
        "--demo",
        action="store_true",
        help="показать демо-лоты без подключения к Telegram",
    )
    parser.add_argument(
        "--no-connect",
        action="store_true",
        help="не подключаться к сохранённому аккаунту при запуске",
    )
    parser.add_argument(
        "--view",
        choices=("market", "accounts", "settings"),
        default="market",
        help="стартовая страница",
    )
    parser.add_argument(
        "--screenshot",
        default=None,
        help="dev: сохранить снимок окна в файл и закрыться",
    )
    args = parser.parse_args()

    app = CheapestNftMarketApp(
        demo=args.demo,
        no_connect=args.no_connect,
        initial_view=args.view,
        screenshot=args.screenshot,
    )
    app.mainloop()


if __name__ == "__main__":
    main()
