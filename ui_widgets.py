from __future__ import annotations

import ctypes
import os
import sys
import time
import tkinter as tk
from dataclasses import dataclass
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

import customtkinter as ctk

import ui_theme as T
from market_scanner import MarketEntry, format_stars

# ── Win32 window chrome ─────────────────────────────────────────────────────
# The application draws its own title bar. The native caption is removed while
# the thick frame is kept, so Windows still owns resizing, shadows, snapping
# and multi-monitor placement. WM_GETMINMAXINFO keeps a maximized window inside
# the monitor work area.

_IS_WINDOWS = sys.platform == "win32"
_WS_CAPTION = 0x00C00000
_GWL_STYLE = -16
_GWLP_WNDPROC = -4
_SWP_NOMOVE = 0x0002
_SWP_NOSIZE = 0x0001
_SWP_NOZORDER = 0x0004
_SWP_FRAMECHANGED = 0x0020
_WM_GETMINMAXINFO = 0x0024
_WM_NCLBUTTONDOWN = 0x00A1
_HTCAPTION = 2
_SW_MAXIMIZE = 3
_SW_MINIMIZE = 6
_SW_RESTORE = 9


if _IS_WINDOWS:
    _user32 = ctypes.windll.user32

    class _POINT(ctypes.Structure):
        _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

    class _RECT(ctypes.Structure):
        _fields_ = [
            ("left", ctypes.c_long),
            ("top", ctypes.c_long),
            ("right", ctypes.c_long),
            ("bottom", ctypes.c_long),
        ]

    class _MINMAXINFO(ctypes.Structure):
        _fields_ = [
            ("ptReserved", _POINT),
            ("ptMaxSize", _POINT),
            ("ptMaxPosition", _POINT),
            ("ptMinTrackSize", _POINT),
            ("ptMaxTrackSize", _POINT),
        ]

    _LRESULT = ctypes.c_longlong if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_long
    _WNDPROC = ctypes.WINFUNCTYPE(
        _LRESULT,
        ctypes.c_void_p,
        ctypes.c_uint,
        ctypes.c_ulonglong,
        ctypes.c_longlong,
    )
    _user32.GetWindowLongPtrW.restype = ctypes.c_void_p
    _user32.GetWindowLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int]
    _user32.SetWindowLongPtrW.restype = ctypes.c_void_p
    _user32.SetWindowLongPtrW.argtypes = [
        ctypes.c_void_p,
        ctypes.c_int,
        ctypes.c_void_p,
    ]
    _user32.CallWindowProcW.restype = _LRESULT
    _user32.CallWindowProcW.argtypes = [
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_uint,
        ctypes.c_ulonglong,
        ctypes.c_longlong,
    ]
    _user32.GetParent.restype = ctypes.c_void_p
    _user32.GetParent.argtypes = [ctypes.c_void_p]
    _user32.MonitorFromWindow.restype = ctypes.c_void_p
    _user32.MonitorFromWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    _user32.PostMessageW.restype = ctypes.c_bool
    _user32.PostMessageW.argtypes = [
        ctypes.c_void_p,
        ctypes.c_uint,
        ctypes.c_ulonglong,
        ctypes.c_longlong,
    ]
    _user32.GetForegroundWindow.restype = ctypes.c_void_p
    _user32.GetWindowThreadProcessId.restype = ctypes.c_ulong
    _user32.GetWindowThreadProcessId.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_ulong),
    ]


def _hwnd(window) -> Optional[int]:
    if not _IS_WINDOWS:
        return None
    try:
        return int(_user32.GetParent(window.winfo_id()) or window.winfo_id())
    except Exception:
        return None


def _client_insets(hwnd: int) -> Tuple[int, int]:
    """Distance between the outer frame and the client origin."""
    try:
        rect = _RECT()
        point = _POINT(0, 0)
        _user32.GetWindowRect(hwnd, ctypes.byref(rect))
        _user32.ClientToScreen(hwnd, ctypes.byref(point))
        return max(0, point.x - rect.left), max(0, point.y - rect.top)
    except Exception:
        return 8, 8


def _window_max_proc(window, old_proc):
    """Keep the maximized frame on the taskbar-aware work area."""

    def wndproc(hwnd_value, msg, wparam, lparam):
        try:
            if msg == _WM_GETMINMAXINFO:
                info = ctypes.cast(lparam, ctypes.POINTER(_MINMAXINFO)).contents
                rects = T.monitor_rects_for_hwnd(int(hwnd_value))
                if rects is None:
                    raise RuntimeError("monitor info unavailable")
                screen, work = rects
                inset_x, inset_y = _client_insets(hwnd_value)
                info.ptMaxPosition.x = work.left - screen.left - inset_x
                info.ptMaxPosition.y = work.top - screen.top - inset_y
                info.ptMaxSize.x = (work.right - work.left) + 2 * inset_x
                info.ptMaxSize.y = (work.bottom - work.top) + 2 * inset_y
                if getattr(window, "_fullscreen", False):
                    track_width = screen.right - screen.left
                    track_height = screen.bottom - screen.top
                else:
                    track_width = work.right - work.left
                    track_height = work.bottom - work.top
                info.ptMaxTrackSize.x = track_width + 2 * inset_x
                info.ptMaxTrackSize.y = track_height + 2 * inset_y
                return 0
        except Exception:
            pass
        return _user32.CallWindowProcW(
            old_proc, hwnd_value, msg, wparam, lparam
        )

    proc = _WNDPROC(wndproc)
    window._chrome_wndproc = proc
    return proc


def install_window_chrome(window, *, enable_maximize: bool = True) -> Optional[int]:
    """Replace the native caption with the in-app title bar."""
    if not _IS_WINDOWS:
        return None
    try:
        window.update_idletasks()
        hwnd = _hwnd(window)
        if hwnd is None:
            return None
        window._chrome_hwnd = hwnd

        if enable_maximize and not getattr(window, "_chrome_wndproc", None):
            # Read the previous procedure; never write NULL as an intermediate
            # value, which leaves the window without a window procedure.
            old_proc = _user32.GetWindowLongPtrW(hwnd, _GWLP_WNDPROC)
            if old_proc:
                window._chrome_old_proc = old_proc
                proc = _window_max_proc(window, old_proc)
                _user32.SetWindowLongPtrW(
                    hwnd, _GWLP_WNDPROC, ctypes.cast(proc, ctypes.c_void_p)
                )

        style = _user32.GetWindowLongW(hwnd, _GWL_STYLE)
        style &= ~_WS_CAPTION
        _user32.SetWindowLongW(hwnd, _GWL_STYLE, style)
        _user32.SetWindowPos(
            hwnd,
            0,
            0,
            0,
            0,
            0,
            _SWP_NOMOVE | _SWP_NOSIZE | _SWP_NOZORDER | _SWP_FRAMECHANGED,
        )
        T.apply_windows_chrome(window, T.is_dark())
        _set_window_icon(window)
        return hwnd
    except Exception:
        return None


def refresh_window_chrome(window) -> None:
    if not _IS_WINDOWS:
        return
    try:
        T.apply_windows_chrome(window, T.is_dark())
    except Exception:
        pass


def start_window_drag(window) -> None:
    if not _IS_WINDOWS:
        return
    hwnd = getattr(window, "_chrome_hwnd", None) or _hwnd(window)
    if not hwnd:
        return
    try:
        _user32.ReleaseCapture()
        # Do not use SendMessageW here. It enters the native move/size loop
        # synchronously from a Python callback, where _tkinter's tcl_tstate is
        # NULL. Tk can then dispatch a Tcl event from inside that loop and
        # _tkinter aborts in PythonCmd (CPython gh-84256). Posting the message
        # lets Tk's own event loop start the drag with a valid tcl_tstate.
        _user32.PostMessageW(hwnd, _WM_NCLBUTTONDOWN, _HTCAPTION, 0)
    except Exception:
        pass


def is_window_maximized(window) -> bool:
    if not _IS_WINDOWS:
        try:
            return window.state() == "zoomed"
        except Exception:
            return False
    hwnd = getattr(window, "_chrome_hwnd", None) or _hwnd(window)
    if not hwnd:
        return False
    try:
        return bool(_user32.IsZoomed(hwnd))
    except Exception:
        return False


def _window_work_rect(hwnd):
    rects = T.monitor_rects_for_hwnd(int(hwnd))
    return rects[1] if rects is not None else None


def toggle_window_maximized(window) -> None:
    if not _IS_WINDOWS:
        try:
            window.state("normal" if window.state() == "zoomed" else "zoomed")
        except Exception:
            pass
        return
    hwnd = getattr(window, "_chrome_hwnd", None) or _hwnd(window)
    if not hwnd:
        return
    try:
        if _user32.IsZoomed(hwnd):
            _user32.ShowWindow(hwnd, _SW_RESTORE)
            return
        # A monitor-sized window can poison Windows' cached maximize rect;
        # after leaving fullscreen SW_MAXIMIZE may keep the old height.
        # Align the zoomed frame to the current taskbar-aware work area.
        left_inset, top_inset, right_inset, bottom_inset = _window_frame_insets(window)
        _user32.ShowWindow(hwnd, _SW_MAXIMIZE)
        work = _window_work_rect(hwnd)
        if work is not None:
            width = work.right - work.left
            height = work.bottom - work.top
            _user32.SetWindowPos(
                hwnd,
                0,
                work.left - left_inset,
                work.top - top_inset,
                width + left_inset + right_inset,
                height + top_inset + bottom_inset,
                _SWP_NOZORDER | _SWP_FRAMECHANGED,
            )
    except Exception:
        pass


def minimize_window(window) -> None:
    if not _IS_WINDOWS:
        try:
            window.iconify()
        except Exception:
            pass
        return
    hwnd = getattr(window, "_chrome_hwnd", None) or _hwnd(window)
    if not hwnd:
        return
    try:
        _user32.ShowWindow(hwnd, _SW_MINIMIZE)
    except Exception:
        pass


def _set_window_icon(window) -> None:
    try:
        from PIL import ImageTk

        photo = ImageTk.PhotoImage(T.app_icon_pixels(64))
        window.iconphoto(True, photo)
        window._app_icon_photo = photo
    except Exception:
        pass


def get_window_rect(window) -> Optional[Tuple[int, int, int, int]]:
    if not _IS_WINDOWS:
        try:
            return (
                window.winfo_x(),
                window.winfo_y(),
                window.winfo_x() + window.winfo_width(),
                window.winfo_y() + window.winfo_height(),
            )
        except Exception:
            return None
    hwnd = getattr(window, "_chrome_hwnd", None) or _hwnd(window)
    if not hwnd:
        return None
    try:
        rect = _RECT()
        _user32.GetWindowRect(hwnd, ctypes.byref(rect))
        return rect.left, rect.top, rect.right, rect.bottom
    except Exception:
        return None


def set_window_rect(window, rect: Sequence[int]) -> None:
    if not rect or len(rect) != 4:
        return
    left, top, right, bottom = (int(value) for value in rect)
    width = max(320, right - left)
    height = max(240, bottom - top)
    if not _IS_WINDOWS:
        try:
            window.geometry(f"{width}x{height}+{left}+{top}")
        except Exception:
            pass
        return
    hwnd = getattr(window, "_chrome_hwnd", None) or _hwnd(window)
    if not hwnd:
        return
    try:
        _user32.SetWindowPos(
            hwnd,
            0,
            left,
            top,
            width,
            height,
            _SWP_NOZORDER | _SWP_FRAMECHANGED,
        )
    except Exception:
        pass


def _window_frame_insets(window) -> Tuple[int, int, int, int]:
    """Distance between the outer window rect and the visible client area."""
    if not _IS_WINDOWS:
        return 0, 0, 0, 0
    hwnd = getattr(window, "_chrome_hwnd", None) or _hwnd(window)
    if not hwnd:
        return 0, 0, 0, 0
    try:
        outer = _RECT()
        client = _RECT()
        origin = _POINT(0, 0)
        _user32.GetWindowRect(hwnd, ctypes.byref(outer))
        _user32.GetClientRect(hwnd, ctypes.byref(client))
        _user32.ClientToScreen(hwnd, ctypes.byref(origin))
        width = client.right - client.left
        height = client.bottom - client.top
        return (
            origin.x - outer.left,
            origin.y - outer.top,
            outer.right - (origin.x + width),
            outer.bottom - (origin.y + height),
        )
    except Exception:
        return 0, 0, 0, 0


def set_window_fullscreen_rect(window, rect: Sequence[int]) -> None:
    """Make the *client* area exactly cover the requested monitor rect."""
    if not rect or len(rect) != 4:
        return
    left, top, right, bottom = (int(value) for value in rect)
    if _IS_WINDOWS:
        left_inset, top_inset, right_inset, bottom_inset = _window_frame_insets(window)
        set_window_rect(
            window,
            (
                left - left_inset,
                top - top_inset,
                right + right_inset,
                bottom + bottom_inset,
            ),
        )
        return
    try:
        window.geometry(
            f"{max(320, right - left)}x{max(240, bottom - top)}+{left}+{top}"
        )
    except Exception:
        pass


def _center_on_parent(dialog, parent, width: int, height: int) -> None:
    """Center a logical-size dialog inside the parent's monitor work area."""
    try:
        scale = float(ctk.ScalingTracker.get_window_scaling(dialog)) or 1.0
    except Exception:
        scale = 1.0
    screen_x, screen_y, screen_w, screen_h = T.virtual_screen_bounds()
    max_width = max(320, int((screen_w - 32) / scale))
    max_height = max(200, int((screen_h - 72) / scale))
    width = min(max(320, width), max_width)
    height = min(max(160, height), max_height)
    physical_width = round(width * scale)
    physical_height = round(height * scale)
    x = parent.winfo_rootx() + max(0, (parent.winfo_width() - physical_width) // 2)
    y = parent.winfo_rooty() + max(0, (parent.winfo_height() - physical_height) // 2)
    x = max(screen_x + 8, min(x, screen_x + screen_w - physical_width - 8))
    y = max(screen_y + 8, min(y, screen_y + screen_h - physical_height - 8))
    try:
        dialog.geometry(f"{width}x{height}+{int(x)}+{int(y)}")
    except Exception:
        pass


# ── small helpers ──────────────────────────────────────────────────────────


def _walk(widget) -> Iterable[Any]:
    yield widget
    try:
        children = widget.winfo_children()
    except Exception:
        return
    for child in children:
        yield from _walk(child)


def bind_tree(widget, sequence: str, callback, add: str = "+") -> None:
    for child in _walk(widget):
        try:
            child.bind(sequence, callback, add=add)
        except Exception:
            pass


def truncate(text: str, limit: int = 90) -> str:
    text = " ".join(str(text).split())
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)].rstrip() + "…"


def _fit_label(
    label, text: str, width: Optional[int] = None, reserve: int = 8
) -> None:
    """Trim one-line text with an ellipsis so it never clips mid-glyph."""
    try:
        if width is None:
            width = int(label.winfo_width())
        width = int(width) - reserve
        font = label.cget("font")
        measure = font.measure
    except Exception:
        return
    if width <= 6:
        return
    text = " ".join(str(text).split())
    if not text:
        return
    try:
        if measure(text) <= width:
            fitted = text
        else:
            low, high = 0, len(text)
            while low < high:
                middle = (low + high + 1) // 2
                candidate = text[:middle].rstrip() + "…"
                if measure(candidate) <= width:
                    low = middle
                else:
                    high = middle - 1
            fitted = text[:low].rstrip() + "…"
        if label.cget("text") != fitted:
            label.configure(text=fitted)
    except Exception:
        pass


def _pointer_inside(widget) -> bool:
    try:
        x, y = widget.winfo_pointerxy()
        target = widget.winfo_containing(x, y)
        while target is not None:
            if target is widget:
                return True
            target = getattr(target, "master", None)
    except Exception:
        pass
    return False


# ── tooltip ────────────────────────────────────────────────────────────────


class Tooltip:
    def __init__(self, widget, text: str, delay: int = 420):
        self.widget = widget
        self.text = text
        self.delay = delay
        self._after_id: Optional[str] = None
        self._tip: Optional[tk.Toplevel] = None
        widget.bind("<Enter>", self._schedule, add="+")
        widget.bind("<Leave>", self._hide, add="+")
        widget.bind("<ButtonPress>", self._hide, add="+")
        widget.bind("<Destroy>", self._hide, add="+")

    def _schedule(self, _event=None) -> None:
        self._cancel()
        try:
            self._after_id = self.widget.after(self.delay, self._show)
        except Exception:
            self._after_id = None

    def _cancel(self) -> None:
        if self._after_id is not None:
            try:
                self.widget.after_cancel(self._after_id)
            except Exception:
                pass
            self._after_id = None

    def _show(self) -> None:
        self._after_id = None
        if self._tip is not None or not self.text:
            return
        try:
            if not self.widget.winfo_exists() or not self.widget.winfo_ismapped():
                return
        except Exception:
            return
        try:
            tip = tk.Toplevel(self.widget)
            tip.overrideredirect(True)
            tip.attributes("-topmost", True)
            outer = tk.Frame(tip, bg=T.BORDER)
            outer.pack(fill="both", expand=True)
            tk.Label(
                outer,
                text=self.text,
                bg=T.SURFACE_ALT,
                fg=T.TEXT_SOFT,
                font=T.font(9),
                padx=9,
                pady=5,
                justify="left",
            ).pack(padx=1, pady=1)
            tip.update_idletasks()
            width = tip.winfo_reqwidth()
            height = tip.winfo_reqheight()
            x = (
                self.widget.winfo_rootx()
                + self.widget.winfo_width() // 2
                - width // 2
            )
            y = self.widget.winfo_rooty() - height - 7
            left, top, vw, vh = T.virtual_screen_bounds()
            if y < top + 4:
                y = self.widget.winfo_rooty() + self.widget.winfo_height() + 7
            x = max(left + 4, min(x, left + vw - width - 4))
            y = max(top + 4, min(y, top + vh - height - 4))
            tip.geometry(f"+{int(x)}+{int(y)}")
            self._tip = tip
        except Exception:
            self._tip = None

    def _hide(self, _event=None) -> None:
        self._cancel()
        if self._tip is not None:
            try:
                self._tip.destroy()
            except Exception:
                pass
            self._tip = None


# ── context menu ───────────────────────────────────────────────────────────


def _foreground_is_this_process() -> bool:
    """True while the app owns the foreground window (including its popups)."""
    if not _IS_WINDOWS:
        return True
    try:
        hwnd = _user32.GetForegroundWindow()
        if not hwnd:
            return False
        pid = ctypes.c_ulong(0)
        _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return int(pid.value) == os.getpid()
    except Exception:
        # Never close a menu because an optional Win32 query failed.
        return True


class ContextMenu:
    """A themed popup menu painted on a single reusable canvas.

    The previous version created a Toplevel and a widget tree for every open.
    On Windows each open cost tens of milliseconds, and hovering reconfigured
    a CTkLabel inside every row. This version keeps one mapped popup (parked
    off-screen while closed) and paints rows as canvas items: opening measures
    text and draws a few primitives, hovering recolours two rectangles.
    """

    _ROW_MIN_HEIGHT = 31
    _SEPARATOR_HEIGHT = 9
    _TOP_PAD = 4
    _BOTTOM_PAD = 4
    _LEFT_PAD = 10
    _RIGHT_PAD = 10
    _CHECK_WIDTH = 16
    _CHECK_GAP = 6
    _ROW_INSET = 2
    _HIDDEN_X = -30000
    _HIDDEN_Y = -30000
    _open_instance: Optional["ContextMenu"] = None

    def __init__(self, master):
        self.master = master
        self._items: List[Dict[str, Any]] = []
        self._popup: Optional[tk.Toplevel] = None
        self._canvas: Optional[tk.Canvas] = None
        self._rows: List[Dict[str, Any]] = []
        self._row_by_index: Dict[int, Dict[str, Any]] = {}
        self._active = -1
        self._opened_at = 0.0
        self._focus_after: Optional[str] = None
        self._cursor = "arrow"
        self._visible = False
        self._mapped = False
        self._key_target: Optional[tk.Misc] = None
        self._key_bindings: List[Tuple[str, str]] = []

    def add(
        self,
        label: str,
        command: Optional[Callable[[], None]] = None,
        *,
        danger: bool = False,
        accelerator: str = "",
        checked: bool = False,
        disabled: bool = False,
    ) -> "ContextMenu":
        self._items.append(
            {
                "label": label,
                "command": command,
                "danger": danger,
                "accelerator": accelerator,
                "checked": checked,
                "disabled": disabled or command is None,
            }
        )
        return self

    def separator(self) -> "ContextMenu":
        self._items.append({"separator": True})
        return self

    def clear(self) -> "ContextMenu":
        self._items.clear()
        return self

    def show(self, event=None) -> None:
        if event is not None:
            x, y = int(event.x_root) + 2, int(event.y_root) + 2
        else:
            x, y = int(self.master.winfo_pointerx()), int(self.master.winfo_pointery())
        self.show_at(x, y)

    def prewarm(self) -> None:
        """Map the popup off-screen once, so the first open is instant."""
        try:
            popup = self._ensure_popup()
            if not self._mapped:
                popup.geometry(f"1x1+{self._HIDDEN_X}+{self._HIDDEN_Y}")
                popup.deiconify()
                self._mapped = True
        except Exception:
            pass

    def show_at(self, x: int, y: int, *, min_width: int = 0) -> None:
        previous = ContextMenu._open_instance
        if previous is not None and previous is not self:
            previous.close()
        self.close()
        if not self._items:
            return
        self._opened_at = time.monotonic()
        popup = self._ensure_popup()
        canvas = self._canvas
        if canvas is None:
            return
        width, height, rows = self._measure_and_draw(canvas, min_width)
        self._rows = rows
        self._row_by_index = {row["index"]: row for row in rows}
        self._active = -1
        self._cursor = "arrow"
        left, top, vw, vh = T.virtual_screen_bounds()
        x = max(left + 4, min(int(x), left + vw - width - 8))
        y = max(top + 4, min(int(y), top + vh - height - 8))
        popup.geometry(f"{width}x{height}+{x}+{y}")
        if not self._mapped:
            popup.deiconify()
            self._mapped = True
        try:
            # Tk applies wm geometry on idle. Flushing here guarantees the
            # popup is already at its final position and size when the click
            # handler returns, which also avoids a first-map geometry race.
            popup.update_idletasks()
        except Exception:
            pass
        popup.lift()
        self._visible = True
        ContextMenu._open_instance = self
        self._bind_keys()
        try:
            popup.grab_set()
        except Exception:
            pass

    def _ensure_popup(self) -> tk.Toplevel:
        popup = self._popup
        if popup is not None:
            try:
                if popup.winfo_exists():
                    return popup
            except Exception:
                pass
        popup = tk.Toplevel(self.master)
        popup.withdraw()
        popup.overrideredirect(True)
        popup.attributes("-topmost", True)
        popup.configure(bg=T.SURFACE)
        canvas = tk.Canvas(
            popup,
            bg=T.SURFACE,
            highlightthickness=0,
            bd=0,
            takefocus=0,
        )
        canvas.pack(fill="both", expand=True)
        canvas.bind("<Motion>", self._on_motion, add="+")
        canvas.bind("<Leave>", self._on_leave, add="+")
        # Bind clicks on the Toplevel, not the canvas. A local grab delivers
        # clicks outside the popup to the grab window itself; a canvas-only
        # binding would never see them and the menu would stay open forever.
        popup.bind("<Button-1>", self._on_click, add="+")
        popup.bind("<Escape>", self._key_close, add="+")
        popup.bind("<Up>", self._key_move_up, add="+")
        popup.bind("<Down>", self._key_move_down, add="+")
        popup.bind("<Return>", self._key_activate, add="+")
        popup.bind("<Destroy>", self._on_popup_destroy, add="+")
        self._popup = popup
        self._canvas = canvas
        return popup

    def _bind_keys(self) -> None:
        self._unbind_keys()
        try:
            target = self.master.winfo_toplevel()
        except Exception:
            target = None
        if target is None:
            return
        self._key_target = target
        for sequence, handler in (
            ("<Escape>", self._key_close),
            ("<Up>", self._key_move_up),
            ("<Down>", self._key_move_down),
            ("<Return>", self._key_activate),
            ("<FocusOut>", self._app_focus_lost),
        ):
            try:
                funcid = target.bind(sequence, handler, add="+")
            except Exception:
                funcid = None
            if funcid:
                self._key_bindings.append((sequence, funcid))

    def _unbind_keys(self) -> None:
        target = self._key_target
        bindings = self._key_bindings
        self._key_target = None
        self._key_bindings = []
        if target is None:
            return
        for sequence, funcid in bindings:
            try:
                target.unbind(sequence, funcid)
            except Exception:
                pass

    def _key_close(self, _event=None):
        self.close()
        return "break"

    def _key_move_up(self, _event=None):
        self._move(-1)
        return "break"

    def _key_move_down(self, _event=None):
        self._move(1)
        return "break"

    def _key_activate(self, _event=None):
        self._activate_active()
        return "break"

    def _app_focus_lost(self, _event=None) -> None:
        if not self._visible:
            return
        if time.monotonic() - self._opened_at < 0.3:
            return
        if self._focus_after is not None:
            return
        target = self._key_target or self.master
        try:
            self._focus_after = target.after(120, self._check_app_focus)
        except Exception:
            self._focus_after = None

    def _check_app_focus(self) -> None:
        self._focus_after = None
        if not self._visible:
            return
        if not _foreground_is_this_process():
            self.close()

    def _cancel_focus_check(self) -> None:
        after_id = self._focus_after
        self._focus_after = None
        if after_id is not None:
            target = self._key_target or self.master
            try:
                target.after_cancel(after_id)
            except Exception:
                pass

    def _measure_and_draw(
        self,
        canvas: tk.Canvas,
        min_width: int,
    ) -> Tuple[int, int, List[Dict[str, Any]]]:
        font = T.font(10)
        small = T.font(9)
        line_height = int(font.metrics("linespace"))
        row_height = max(self._ROW_MIN_HEIGHT, line_height + 12)

        labels = [
            truncate(item["label"], 48)
            for item in self._items
            if not item.get("separator")
        ]
        accelerators = [
            item["accelerator"]
            for item in self._items
            if not item.get("separator") and item.get("accelerator")
        ]
        label_width = max((font.measure(text) for text in labels), default=0)
        accel_width = max(
            (small.measure(text) for text in accelerators),
            default=0,
        )
        content_width = (
            self._LEFT_PAD
            + self._CHECK_WIDTH
            + self._CHECK_GAP
            + label_width
            + (accel_width + 18 if accelerators else 0)
            + self._RIGHT_PAD
        )
        width = max(200, int(min_width), min(420, content_width))
        height = self._TOP_PAD + self._BOTTOM_PAD
        for item in self._items:
            height += self._SEPARATOR_HEIGHT if item.get("separator") else row_height

        canvas.delete("all")
        canvas.configure(width=width, height=height)
        canvas.create_rectangle(
            0,
            0,
            width - 1,
            height - 1,
            outline=T.BORDER,
            fill=T.SURFACE,
            width=1,
        )

        rows: List[Dict[str, Any]] = []
        y = self._TOP_PAD
        index = -1
        for position, item in enumerate(self._items):
            if item.get("separator"):
                middle = y + self._SEPARATOR_HEIGHT // 2
                canvas.create_line(
                    8,
                    middle,
                    width - 8,
                    middle,
                    fill=T.BORDER_SOFT,
                )
                y += self._SEPARATOR_HEIGHT
                continue
            index += 1
            y0 = y
            y1 = y + row_height
            center = (y0 + y1) // 2
            bg = canvas.create_rectangle(
                self._ROW_INSET,
                y0 + 1,
                width - self._ROW_INSET,
                y1 - 1,
                outline="",
                fill=T.SURFACE,
            )
            fg = (
                T.MUTED_DARK
                if item["disabled"]
                else (T.DANGER if item["danger"] else T.TEXT_SOFT)
            )
            if item.get("checked"):
                check_x = self._LEFT_PAD + self._CHECK_WIDTH // 2 + 2
                canvas.create_line(
                    check_x - 4,
                    center,
                    check_x - 1,
                    center + 4,
                    check_x + 5,
                    center - 5,
                    fill=T.ACCENT,
                    width=2,
                    capstyle="round",
                    joinstyle="round",
                )
            label_id = canvas.create_text(
                self._LEFT_PAD + self._CHECK_WIDTH + self._CHECK_GAP,
                center,
                text=labels[index],
                anchor="w",
                fill=fg,
                font=font,
            )
            accel_id = None
            if item.get("accelerator"):
                accel_id = canvas.create_text(
                    width - self._RIGHT_PAD,
                    center,
                    text=item["accelerator"],
                    anchor="e",
                    fill=T.MUTED_DARK,
                    font=small,
                )
            rows.append(
                {
                    "index": index,
                    "position": position,
                    "item": item,
                    "y0": y0,
                    "y1": y1,
                    "bg": bg,
                    "label": label_id,
                    "accel": accel_id,
                }
            )
            y = y1
        return width, height, rows

    def _on_motion(self, event) -> None:
        index = -1
        y = int(event.y)
        for row in self._rows:
            if row["y0"] <= y < row["y1"]:
                if not row["item"].get("disabled"):
                    index = row["index"]
                break
        self._set_active(index)
        cursor = "hand2" if index >= 0 else "arrow"
        if cursor != self._cursor and self._canvas is not None:
            self._cursor = cursor
            try:
                self._canvas.configure(cursor=cursor)
            except Exception:
                pass

    def _on_leave(self, _event=None) -> None:
        self._set_active(-1)
        if self._canvas is not None and self._cursor != "arrow":
            self._cursor = "arrow"
            try:
                self._canvas.configure(cursor="arrow")
            except Exception:
                pass

    def _on_click(self, event) -> None:
        popup = self._popup
        canvas = self._canvas
        if popup is None or canvas is None:
            return
        if time.monotonic() - self._opened_at < 0.2:
            return
        try:
            width = canvas.winfo_width()
            height = canvas.winfo_height()
        except Exception:
            self.close()
            return
        if not (0 <= event.x < width and 0 <= event.y < height):
            self.close()
            return
        y = int(event.y)
        for row in self._rows:
            if row["y0"] <= y < row["y1"]:
                if not row["item"].get("disabled"):
                    self._activate_row(row)
                return

    def _set_active(self, index: int) -> None:
        if index == self._active:
            return
        old = self._active
        self._active = index
        canvas = self._canvas
        if canvas is None:
            return
        for value in (old, index):
            row = self._row_by_index.get(value)
            if row is None:
                continue
            fill = T.SELECTION if value == index else T.SURFACE
            try:
                canvas.itemconfigure(row["bg"], fill=fill)
            except Exception:
                pass

    def _move(self, delta: int) -> None:
        enabled = [
            row["index"]
            for row in self._rows
            if not row["item"].get("disabled")
        ]
        if not enabled:
            return
        try:
            current = enabled.index(self._active)
        except ValueError:
            current = -1 if delta > 0 else 0
        self._set_active(enabled[(current + delta) % len(enabled)])

    def _activate_active(self) -> None:
        row = self._row_by_index.get(self._active)
        if row is not None:
            self._activate_row(row)

    def _activate_row(self, row: Dict[str, Any]) -> None:
        item = row.get("item") or {}
        if item.get("disabled"):
            return
        command = item.get("command")
        self.close()
        if command is not None:
            try:
                self.master.after(0, command)
            except Exception:
                command()

    def _on_popup_destroy(self, event=None) -> None:
        if event is not None and event.widget is not self._popup:
            return
        self._visible = False
        self._mapped = False
        self._unbind_keys()
        if ContextMenu._open_instance is self:
            ContextMenu._open_instance = None
        self._popup = None
        self._canvas = None
        self._rows = []
        self._row_by_index = {}
        self._active = -1
        self._cancel_focus_check()

    def close(self) -> None:
        popup = self._popup
        self._visible = False
        self._unbind_keys()
        self._cancel_focus_check()
        self._rows = []
        self._row_by_index = {}
        self._active = -1
        if ContextMenu._open_instance is self:
            ContextMenu._open_instance = None
        if popup is None:
            return
        try:
            popup.grab_release()
        except Exception:
            pass
        try:
            if self._mapped:
                # Park the mapped popup outside the virtual desktop. Moving it
                # is much cheaper than withdraw/deiconify on every open.
                popup.geometry(f"+{self._HIDDEN_X}+{self._HIDDEN_Y}")
        except Exception:
            self._mapped = False
            try:
                popup.withdraw()
            except Exception:
                self._popup = None
                self._canvas = None


# ── buttons ────────────────────────────────────────────────────────────────


class AppButton(ctk.CTkButton):
    """One button vocabulary: primary, secondary, ghost, danger."""

    _VARIANTS = {
        "primary": ("ACCENT", "ACCENT_HOVER", "ACCENT_PRESSED", "ACCENT_TEXT", 0, "BORDER"),
        "secondary": ("transparent", "CARD_HOVER", "CARD_SOFT", "TEXT", 1, "BORDER"),
        "outline": ("transparent", "BRASS_GHOST", "BRASS_GHOST", "INK", 1, "BRASS_SOFT"),
        "ghost": ("transparent", "CARD_HOVER", "CARD_SOFT", "MUTED", 0, "BORDER"),
        "accent": ("transparent", "BRASS_GHOST", "BRASS_GHOST", "BRASS", 0, "BORDER"),
        "auction": ("transparent", "BRASS_GHOST", "BRASS_GHOST", "INK", 1, "BRASS_SOFT"),
        "auction-solid": ("BRASS", "BRASS_HOVER", "BRASS_HOVER", "BRASS_TEXT", 1, "BRASS"),
        "danger": ("DANGER_FILL", "DANGER_FILL_HOVER", "DANGER_FILL_HOVER", "#FFFFFF", 0, "BORDER"),
        "danger-ghost": ("transparent", "DANGER_SOFT", "DANGER_SOFT", "DANGER", 1, "BORDER"),
    }

    def __init__(
        self,
        master,
        text: str,
        command: Optional[Callable[[], None]] = None,
        *,
        variant: str = "secondary",
        icon_name: Optional[str] = None,
        icon_size: int = 13,
        icon_color: Optional[str] = None,
        width: int = 120,
        height: int = 32,
        font_size: int = 10,
        bold: bool = False,
        **kwargs,
    ):
        variant = variant if variant in self._VARIANTS else "secondary"
        base, hover, pressed, text_color, border, border_color = self._VARIANTS[variant]
        resolved = lambda name: globals()["T"].__dict__.get(name, name)
        base = resolved(base) if base != "transparent" else "transparent"
        hover = resolved(hover)
        pressed = resolved(pressed)
        text_color = resolved(text_color) if text_color != "#FFFFFF" else "#FFFFFF"
        border_color = resolved(border_color)

        self._variant = variant
        self._btn_base = base
        self._btn_hover = hover
        self._btn_pressed = pressed
        self._btn_text = text_color
        self._btn_border = border
        self._btn_border_color = border_color
        self._icon_name = icon_name
        self._icon_size = icon_size
        self._btn_icon_color = icon_color or text_color
        self._btn_state = kwargs.get("state", "normal")

        image = (
            T.icon(icon_name, icon_size, self._btn_icon_color)
            if icon_name
            else None
        )
        super().__init__(
            master,
            text=text,
            command=command,
            image=image,
            compound="left" if image is not None else "left",
            width=width,
            height=height,
            corner_radius=T.RADIUS,
            fg_color=base,
            hover_color=hover,
            border_width=border,
            border_color=border_color,
            text_color=text_color,
            text_color_disabled=T.MUTED_DARK,
            font=T.font(font_size, "bold" if bold else "normal"),
            **kwargs,
        )
        self._pressed = False
        self._key_activation_pending = False
        self._apply_state_look()
        self.bind("<ButtonPress-1>", self._on_press, add="+")
        self.bind("<ButtonRelease-1>", self._on_release, add="+")
        for sequence in ("<space>", "<Return>", "<KP_Enter>"):
            self.bind(sequence, self._on_key_activate, add="+")
        T.add_focus_ring(self)

    def _apply_state_look(self) -> None:
        disabled = self._btn_state == "disabled"
        try:
            if disabled:
                fg = T.SURFACE_ALT if self._variant == "primary" else "transparent"
                border = 1 if self._variant in ("primary", "secondary") else 0
                super().configure(
                    fg_color=fg,
                    border_width=border,
                    border_color=T.BORDER_SOFT,
                    text_color=T.MUTED_DARK,
                    text_color_disabled=T.MUTED_DARK,
                )
                if self._icon_name:
                    super().configure(
                        image=T.icon(
                            self._icon_name, self._icon_size, T.MUTED_DARK
                        )
                    )
            else:
                super().configure(
                    fg_color=self._btn_base,
                    hover_color=self._btn_hover,
                    border_width=self._btn_border,
                    border_color=self._btn_border_color,
                    text_color=self._btn_text,
                    text_color_disabled=T.MUTED_DARK,
                )
                if self._icon_name:
                    super().configure(
                        image=T.icon(
                            self._icon_name,
                            self._icon_size,
                            self._btn_icon_color,
                        )
                    )
        except Exception:
            pass

    def configure(self, require_redraw: bool = False, **kwargs):
        state = kwargs.pop("state", None)
        if state is not None:
            self._btn_state = state
            super().configure(state=state)
            self._apply_state_look()
        return super().configure(require_redraw=require_redraw, **kwargs)

    def _on_press(self, _event=None) -> None:
        if self.cget("state") == "disabled":
            return
        self._pressed = True
        try:
            self.configure(fg_color=self._btn_pressed)
        except Exception:
            pass

    def _on_release(self, _event=None) -> None:
        if not self._pressed:
            return
        self._pressed = False
        try:
            color = self._btn_hover if _pointer_inside(self) else self._btn_base
            self.configure(fg_color=color)
        except Exception:
            pass

    def _on_key_activate(self, _event=None):
        if (
            self._key_activation_pending
            or self.cget("state") == "disabled"
            or self._btn_state == "disabled"
        ):
            return "break"
        self._key_activation_pending = True
        self._on_press()
        try:
            self.after(70, self._finish_key_activation)
        except Exception:
            self._finish_key_activation()
        return "break"

    def _finish_key_activation(self) -> None:
        self._key_activation_pending = False
        if not self.winfo_exists():
            return
        self._on_release()
        self._clicked()

    def set_icon(self, name: str, color: Optional[str] = None) -> None:
        self._icon_name = name
        if color:
            self._btn_icon_color = color
        try:
            self.configure(image=T.icon(name, self._icon_size, self._btn_icon_color))
        except Exception:
            pass

    def set_variant(self, variant: str) -> None:
        variant = variant if variant in self._VARIANTS else "secondary"
        base, hover, pressed, text_color, border, border_color = self._VARIANTS[variant]
        resolve = lambda token: T.__dict__.get(token, token)
        self._variant = variant
        self._btn_base = resolve(base) if base != "transparent" else "transparent"
        self._btn_hover = resolve(hover)
        self._btn_pressed = resolve(pressed)
        self._btn_text = (
            "#FFFFFF" if text_color == "#FFFFFF" else resolve(text_color)
        )
        self._btn_border = border
        self._btn_border_color = resolve(border_color)
        self._btn_icon_color = self._btn_text
        self._apply_state_look()


class IconButton(ctk.CTkButton):
    def __init__(
        self,
        master,
        icon_name: str,
        command: Optional[Callable[[], None]] = None,
        *,
        size: int = 32,
        icon_size: int = 16,
        tooltip: Optional[str] = None,
        color: Optional[str] = None,
        hover: Optional[str] = None,
        bordered: bool = False,
        **kwargs,
    ):
        self._icon_name = icon_name
        self._icon_size = icon_size
        self._icon_color = color or T.MUTED
        super().__init__(
            master,
            text="",
            image=T.icon(icon_name, icon_size, self._icon_color),
            width=size,
            height=size,
            corner_radius=T.RADIUS,
            fg_color="transparent",
            hover_color=hover or T.CARD_HOVER,
            border_width=1 if bordered else 0,
            border_color=T.BORDER,
            command=command,
            **kwargs,
        )
        if tooltip:
            Tooltip(self, tooltip)
        T.add_focus_ring(self)

    def configure(self, **kwargs):
        state = kwargs.get("state")
        result = super().configure(**kwargs)
        if state is not None:
            disabled = state == "disabled"
            color = T.MUTED_DARK if disabled else self._icon_color
            try:
                super().configure(
                    image=T.icon(self._icon_name, self._icon_size, color)
                )
            except Exception:
                pass
        return result

    def set_icon(self, name: str, color: Optional[str] = None) -> None:
        self._icon_name = name
        if color:
            self._icon_color = color
        disabled = False
        try:
            disabled = self.cget("state") == "disabled"
        except Exception:
            pass
        try:
            self.configure(
                image=T.icon(
                    name,
                    self._icon_size,
                    T.MUTED_DARK if disabled else self._icon_color,
                )
            )
        except Exception:
            pass


class WindowButton(ctk.CTkButton):
    def __init__(
        self,
        master,
        icon_name: str,
        command,
        *,
        close: bool = False,
        width: int = 46,
        height: int = 32,
    ):
        self._icon_name = icon_name
        self._close = close
        self._color = T.MUTED
        super().__init__(
            master,
            text="",
            image=T.icon(icon_name, 11, self._color),
            width=width,
            height=height,
            corner_radius=0,
            fg_color="transparent",
            hover_color=T.ACCENT if close else T.CARD_HOVER,
            border_width=0,
            command=command,
        )
        self.bind("<Enter>", self._on_enter, add="+")
        self.bind("<Leave>", self._on_leave, add="+")
        self.bind("<ButtonPress-1>", self._on_press, add="+")
        self.bind("<ButtonRelease-1>", self._on_release, add="+")

    def _on_enter(self, _event=None) -> None:
        try:
            color = T.ACCENT_TEXT if self._close else T.INK
            self.configure(image=T.icon(self._icon_name, 11, color))
        except Exception:
            pass

    def _on_leave(self, _event=None) -> None:
        try:
            self.configure(
                fg_color="transparent",
                image=T.icon(self._icon_name, 11, self._color),
            )
        except Exception:
            pass

    def _on_press(self, _event=None) -> None:
        try:
            self.configure(fg_color=T.ACCENT_PRESSED if self._close else T.CARD_SOFT)
        except Exception:
            pass

    def _on_release(self, _event=None) -> None:
        try:
            self.configure(
                fg_color=T.ACCENT if self._close else T.CARD_HOVER
            )
        except Exception:
            pass

    def set_icon(self, name: str) -> None:
        self._icon_name = name
        try:
            self.configure(image=T.icon(name, 11, self._color))
        except Exception:
            pass


class NavButton(ctk.CTkButton):
    def __init__(
        self,
        master,
        text: str,
        command: Callable[[], None],
        *,
        icon_name: str = "grid",
        shortcut: str = "",
    ):
        self._icon_name = icon_name
        self._active = False
        super().__init__(
            master,
            text=text,
            height=38,
            corner_radius=T.RADIUS,
            anchor="w",
            font=T.font(11),
            fg_color="transparent",
            hover_color=T.CARD_HOVER,
            text_color=T.NAV_TEXT,
            image=T.icon(icon_name, 16, T.NAV_ICON),
            compound="left",
            border_width=0,
            command=command,
        )
        self.grid_columnconfigure(0, weight=1)
        self._shortcut = None
        if shortcut:
            self._shortcut = ctk.CTkLabel(
                self,
                text=shortcut,
                font=T.font(8),
                text_color=T.DIM,
                height=16,
            )
            self._shortcut.place(relx=1.0, x=-8, rely=0.5, anchor="e")
        T.add_focus_ring(self)

    def set_active(self, active: bool) -> None:
        self._active = active
        try:
            self.configure(
                fg_color=T.NAV_ON if active else "transparent",
                hover_color=T.NAV_ON if active else T.CARD_HOVER,
                text_color=T.INK if active else T.NAV_TEXT,
                font=T.font(11, "bold") if active else T.font(11),
                image=T.icon(
                    self._icon_name,
                    16,
                    T.BRASS if active else T.NAV_ICON,
                ),
            )
            if self._shortcut is not None:
                self._shortcut.configure(
                    text_color=T.BRASS if active else T.DIM
                )
        except Exception:
            pass


# ── title bar ──────────────────────────────────────────────────────────────


class TitleBar(ctk.CTkFrame):
    def __init__(self, master, title: str, on_close: Callable[[], None]):
        super().__init__(master, fg_color=T.SHELL, corner_radius=0, height=38)
        self.pack_propagate(False)
        self._maximized = False

        left = ctk.CTkFrame(self, fg_color="transparent")
        left.pack(side="left", fill="y", padx=(14, 0))
        self.mark = ctk.CTkLabel(
            left,
            text="",
            image=T.app_mark(20),
            width=22,
            height=22,
        )
        self.mark.pack(side="left", pady=8)
        self.brand = ctk.CTkLabel(
            left,
            text=title,
            font=T.font(12, "bold"),
            text_color=T.INK,
            anchor="w",
            height=20,
        )
        self.brand.pack(side="left", padx=(9, 7), pady=9)
        version_pill = ctk.CTkFrame(
            left,
            fg_color="transparent",
            border_width=1,
            border_color=T.RULE,
            corner_radius=3,
            width=34,
            height=16,
        )
        version_pill.pack(side="left", pady=11)
        version_pill.pack_propagate(False)
        self.version = ctk.CTkLabel(
            version_pill,
            text=f"v{T.APP_VERSION}",
            font=T.mono_font(8),
            text_color=T.DIM,
            height=14,
        )
        self.version.pack(expand=True)

        controls = ctk.CTkFrame(self, fg_color="transparent")
        controls.pack(side="right", fill="y")
        self.btn_close = WindowButton(controls, "close", on_close, close=True)
        self.btn_close.pack(side="right", fill="y")
        self.btn_max = WindowButton(
            controls,
            "maximize",
            lambda: toggle_window_maximized(self.winfo_toplevel()),
        )
        self.btn_max.pack(side="right", fill="y")
        self.btn_min = WindowButton(controls, "minimize", lambda: minimize_window(self.winfo_toplevel()))
        self.btn_min.pack(side="right", fill="y")
        Tooltip(self.btn_min, "Свернуть")
        Tooltip(self.btn_max, "Развернуть")
        Tooltip(self.btn_close, "Закрыть")

        ctk.CTkFrame(self, height=1, fg_color=T.BORDER_SOFT, corner_radius=0).place(
            relx=0, rely=1.0, relwidth=1.0, anchor="sw"
        )

        self._drag_targets = [self, left, self.mark, self.brand, self.version]
        for widget in self._drag_targets:
            widget.bind("<ButtonPress-1>", self._start_drag, add="+")
            widget.bind("<Double-Button-1>", self._toggle, add="+")

    def _start_drag(self, _event=None) -> None:
        start_window_drag(self.winfo_toplevel())

    def _toggle(self, _event=None) -> None:
        toggle_window_maximized(self.winfo_toplevel())
        self.after(30, self.sync_state)

    def sync_state(self) -> None:
        maximized = is_window_maximized(self.winfo_toplevel())
        if maximized == self._maximized:
            return
        self._maximized = maximized
        try:
            self.btn_max.set_icon("restore" if maximized else "maximize")
        except Exception:
            pass


class DialogTitleBar(ctk.CTkFrame):
    """Compact title bar for modal windows with custom chrome."""

    def __init__(self, master, title: str, on_close: Callable[[], None]):
        super().__init__(master, fg_color=T.TITLEBAR, corner_radius=0, height=36)
        self.pack_propagate(False)

        left = ctk.CTkFrame(self, fg_color="transparent")
        left.pack(side="left", fill="y", padx=(12, 0))
        self.mark = ctk.CTkLabel(
            left,
            text="",
            image=T.app_mark(15),
            width=17,
            height=17,
        )
        self.mark.pack(side="left", pady=9)
        self.title = ctk.CTkLabel(
            left,
            text=title,
            font=T.font(10, "bold"),
            text_color=T.TEXT_SOFT,
            anchor="w",
            height=18,
        )
        self.title.pack(side="left", padx=(7, 0), pady=9)

        self.btn_close = WindowButton(
            self, "close", on_close, close=True, width=40, height=28
        )
        self.btn_close.pack(side="right", fill="y")
        Tooltip(self.btn_close, "Закрыть")

        ctk.CTkFrame(
            self, height=1, fg_color=T.BORDER_SOFT, corner_radius=0
        ).place(relx=0, rely=1.0, relwidth=1.0, anchor="sw")

        for widget in (self, left, self.mark, self.title):
            widget.bind(
                "<ButtonPress-1>",
                lambda _e: start_window_drag(self.winfo_toplevel()),
                add="+",
            )


# ── inputs ─────────────────────────────────────────────────────────────────


class SearchField(ctk.CTkFrame):
    def __init__(self, master, placeholder: str = "Поиск", width: int = 320):
        super().__init__(
            master,
            fg_color=T.PANEL,
            corner_radius=8,
            border_width=1,
            border_color=T.BORDER,
            height=38,
            width=width,
        )
        self._placeholder = placeholder
        self._current_placeholder = placeholder
        self._compact = False
        self.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(
            self,
            text="",
            image=T.icon("search", 15, T.DIM),
            width=17,
            height=36,
        ).grid(row=0, column=0, padx=(13, 8))
        self.entry = ctk.CTkEntry(
            self,
            placeholder_text=placeholder,
            height=32,
            corner_radius=0,
            border_width=0,
            fg_color="transparent",
            text_color=T.TEXT,
            placeholder_text_color=T.DIM,
            font=T.font(11),
        )
        self.entry.grid(row=0, column=1, sticky="ew", pady=2)
        self.keycap = ctk.CTkFrame(
            self,
            fg_color="transparent",
            border_width=1,
            border_color=T.RULE,
            corner_radius=3,
            width=44,
            height=18,
        )
        self.keycap.grid(row=0, column=2, padx=(4, 11))
        self.keycap.grid_propagate(False)
        ctk.CTkLabel(
            self.keycap,
            text="Ctrl K",
            font=T.mono_font(8),
            text_color=T.DIM,
            height=14,
        ).pack(expand=True)
        self._clear = ctk.CTkButton(
            self,
            text="",
            image=T.icon("close", 10, T.MUTED),
            width=22,
            height=22,
            corner_radius=4,
            fg_color="transparent",
            hover_color=T.CARD_HOVER,
            command=self.clear,
        )
        self._clear.grid(row=0, column=3, padx=(2, 9))
        self._clear.grid_remove()

        self.entry.bind("<KeyRelease>", self._on_change, add="+")
        self.entry.bind("<FocusIn>", self._focus_in, add="+")
        self.entry.bind("<FocusOut>", self._focus_out, add="+")
        self.entry.bind("<Escape>", lambda _e: self.clear(), add="+")
        self.bind("<Configure>", self._on_resize, add="+")

    def _on_resize(self, event=None) -> None:
        width = int(getattr(event, "width", 0) or 0)
        if width <= 4:
            return
        scale = ctk.ScalingTracker.get_widget_scaling(self) or 1.0
        logical = width / scale
        compact = logical < 360
        if compact:
            placeholder = "Поиск"
        elif logical < 440:
            placeholder = "Поиск по названию или коллекции"
        else:
            placeholder = self._placeholder
        try:
            if placeholder != self._current_placeholder:
                self._current_placeholder = placeholder
                self.entry.configure(placeholder_text=placeholder)
            if compact != self._compact:
                self._compact = compact
                if compact:
                    self.keycap.grid_remove()
                elif not self.entry.get():
                    self.keycap.grid()
        except Exception:
            pass

    def _on_change(self, _event=None) -> None:
        try:
            if self.entry.get():
                self.keycap.grid_remove()
                self._clear.grid()
            else:
                self._clear.grid_remove()
                if not self._compact:
                    self.keycap.grid()
        except Exception:
            pass

    def _focus_in(self, _event=None) -> None:
        try:
            self.configure(border_color=T.BRASS_SOFT)
        except Exception:
            pass

    def _focus_out(self, _event=None) -> None:
        try:
            self.configure(border_color=T.BORDER)
        except Exception:
            pass

    def get(self) -> str:
        return self.entry.get()

    def delete(self, first, last=None) -> None:
        self.entry.delete(first, last)
        self._on_change()

    def insert(self, index, text: str) -> None:
        self.entry.insert(index, text)
        self._on_change()

    def clear(self) -> None:
        try:
            self.entry.delete(0, "end")
        except Exception:
            pass
        self._on_change()
        try:
            self.entry.focus_set()
        except Exception:
            pass

    def bind(self, sequence=None, func=None, add=None):  # type: ignore[override]
        if add is None:
            return self.entry.bind(sequence, func)
        return self.entry.bind(sequence, func, add)

    def focus_set(self) -> None:
        try:
            self.entry.focus_set()
        except Exception:
            pass


class LabeledEntry(ctk.CTkFrame):
    def __init__(
        self,
        master,
        label: str,
        placeholder: str = "",
        *,
        show: Optional[str] = None,
    ):
        super().__init__(master, fg_color="transparent")
        self.grid_columnconfigure(0, weight=1)
        self.label = ctk.CTkLabel(
            self,
            text=label,
            font=T.font(9),
            text_color=T.TEXT_SOFT,
            anchor="w",
            height=16,
        )
        self.label.grid(row=0, column=0, sticky="ew", pady=(0, 4))
        self.entry = ctk.CTkEntry(
            self,
            placeholder_text=placeholder,
            show=show or "",
            height=34,
            corner_radius=T.RADIUS,
            fg_color=T.SURFACE,
            border_width=1,
            border_color=T.BORDER_SOFT,
            text_color=T.TEXT,
            placeholder_text_color=T.MUTED_DARK,
            font=T.font(10),
        )
        self.entry.grid(row=1, column=0, sticky="ew")
        self.entry.bind("<FocusIn>", self._focus_in, add="+")
        self.entry.bind("<FocusOut>", self._focus_out, add="+")

    def _focus_in(self, _event=None) -> None:
        try:
            self.entry.configure(border_color=T.BRASS_SOFT)
        except Exception:
            pass

    def _focus_out(self, _event=None) -> None:
        try:
            self.entry.configure(border_color=T.BORDER)
        except Exception:
            pass

    def get(self) -> str:
        return self.entry.get()

    def delete(self, first, last=None) -> None:
        self.entry.delete(first, last)

    def insert(self, index, text: str) -> None:
        self.entry.insert(index, text)

    def focus_set(self) -> None:
        self.entry.focus_set()

    def bind(self, sequence=None, func=None, add=None):  # type: ignore[override]
        if add is None:
            return self.entry.bind(sequence, func)
        return self.entry.bind(sequence, func, add)

    def configure(self, **kwargs):  # type: ignore[override]
        entry_keys = {"state", "text_color", "border_color"}
        entry_kwargs = {k: v for k, v in kwargs.items() if k in entry_keys}
        frame_kwargs = {k: v for k, v in kwargs.items() if k not in entry_keys}
        if entry_kwargs:
            self.entry.configure(**entry_kwargs)
        if "state" in kwargs:
            enabled = kwargs["state"] != "disabled"
            try:
                self.label.configure(
                    text_color=T.TEXT_SOFT if enabled else T.MUTED_DARK
                )
                self.entry.configure(
                    fg_color=T.SURFACE if enabled else T.SURFACE_ALT,
                    border_color=T.BORDER_SOFT,
                )
            except Exception:
                pass
        if frame_kwargs:
            super().configure(**frame_kwargs)


class SegmentedControl(ctk.CTkFrame):
    def __init__(
        self,
        master,
        options: Sequence[Tuple[str, str]],
        command: Optional[Callable[[str], None]] = None,
        *,
        height: int = 32,
    ):
        super().__init__(
            master,
            fg_color=T.SURFACE_ALT,
            corner_radius=T.RADIUS,
            border_width=1,
            border_color=T.BORDER_SOFT,
        )
        self._command = command
        self._value = options[0][0] if options else ""
        self._buttons: Dict[str, ctk.CTkButton] = {}
        for index, (key, label) in enumerate(options):
            self.grid_columnconfigure(index, weight=1, uniform="segment")
            button = ctk.CTkButton(
                self,
                text=label,
                width=92,
                height=max(20, height - 8),
                corner_radius=4,
                font=T.font(9),
                fg_color="transparent",
                hover_color=T.CARD_HOVER,
                border_width=0,
                text_color=T.MUTED,
                command=lambda k=key: self.set(k, notify=True),
            )
            button.grid(row=0, column=index, sticky="ew", padx=2, pady=2)
            self._buttons[key] = button
            T.add_focus_ring(button)
        self.set(self._value)

    def set(self, value: str, notify: bool = False) -> None:
        if value not in self._buttons:
            return
        self._value = value
        for key, button in self._buttons.items():
            active = key == value
            button.configure(
                fg_color=T.CONTROL_ACTIVE if active else "transparent",
                hover_color=T.CONTROL_ACTIVE if active else T.CARD_HOVER,
                text_color=T.INK if active else T.MUTED,
                border_width=1 if active else 0,
                border_color=T.BRASS_SOFT if active else T.BORDER_SOFT,
                font=T.font(9, "bold") if active else T.font(9),
            )
        if notify and self._command is not None:
            self._command(value)

    def get(self) -> str:
        return self._value


# ── content components ─────────────────────────────────────────────────────


@dataclass(frozen=True)
class MarketMetrics:
    """One auction-sheet rhythm, shared by masthead, header and rows."""

    density: int
    row_height: int
    lot_width: int
    attr_width: int
    price_width: int
    action_width: int
    gap: int
    pad: int
    masthead_height: int
    pagehead_height: int
    thead_height: int
    foot_height: int
    gift_title_size: int
    attr_size: int
    sub_size: int
    price_size: int
    buy_width: int
    buy_height: int
    more_size: int
    thumb_size: int


_REGULAR = MarketMetrics(
    0, 64, 44, 300, 110, 148, 18, 24, 56, 56, 30, 30, 15, 10, 9, 19, 84, 30, 28, 40
)
_COMPACT = MarketMetrics(
    1, 54, 40, 220, 84, 124, 10, 20, 46, 44, 26, 26, 14, 9, 8, 18, 58, 28, 24, 40
)
_NARROW = MarketMetrics(
    2, 52, 34, 168, 76, 110, 8, 14, 44, 40, 24, 24, 13, 9, 8, 17, 52, 26, 22, 40
)
_TINY = MarketMetrics(
    3, 48, 28, 0, 66, 90, 6, 10, 42, 36, 22, 22, 13, 9, 8, 16, 48, 24, 20, 32
)

MARKET = _REGULAR
MARKET_DENSITY = 0


def market_density_for_width(width: int) -> int:
    """Mirror the mockup's breakpoints plus a min-window fallback."""
    if width < 520:
        return 3
    if width < 700:
        return 2
    if width < 915:
        return 1
    return 0


def set_market_density(density: int) -> None:
    global MARKET, MARKET_DENSITY
    density = max(0, min(3, int(density)))
    MARKET = {0: _REGULAR, 1: _COMPACT, 2: _NARROW, 3: _TINY}[density]
    MARKET_DENSITY = density


def market_metrics() -> MarketMetrics:
    return MARKET


def _ui_scale(widget) -> float:
    try:
        return float(ctk.ScalingTracker.get_widget_scaling(widget)) or 1.0
    except Exception:
        return 1.0


def _px(widget, value: int) -> int:
    return max(1, int(round(float(value) * _ui_scale(widget))))


class StatsStrip(ctk.CTkFrame):
    """The auction masthead: three live stats aligned to the lot grid."""

    def __init__(self, master, items: Sequence[Tuple[str, str]]):
        m = MARKET
        super().__init__(
            master,
            fg_color=T.PAGE_2,
            corner_radius=0,
            height=m.masthead_height,
        )
        self.grid_propagate(False)
        self.grid_rowconfigure(0, weight=1)
        self.grid_columnconfigure(0, weight=1)
        self._values: Dict[str, ctk.CTkLabel] = {}
        self._units: Dict[str, ctk.CTkLabel] = {}
        pad = _px(self, m.pad)
        gap = _px(self, m.gap)
        lot_width = _px(self, m.lot_width)
        attr_width = _px(self, m.attr_width)
        price_width = _px(self, m.price_width)
        action_width = _px(self, m.action_width)

        inner = ctk.CTkFrame(self, fg_color="transparent")
        inner.grid(row=0, column=0, sticky="nsew", padx=pad)
        inner.grid_rowconfigure(0, weight=1)
        if m.density >= 3:
            for column in range(3):
                inner.grid_columnconfigure(column, weight=1, minsize=0)
            inner.grid_columnconfigure(3, minsize=0)
            inner.grid_columnconfigure(4, minsize=0)
            positions = (
                (0, 1, "w", (0, 0)),
                (1, 1, "w", (gap, 0)),
                (2, 1, "e", (gap, 0)),
            )
        else:
            inner.grid_columnconfigure(0, minsize=lot_width)
            inner.grid_columnconfigure(1, weight=1)
            inner.grid_columnconfigure(2, minsize=attr_width)
            inner.grid_columnconfigure(3, minsize=price_width)
            inner.grid_columnconfigure(4, minsize=action_width)
            positions = (
                (0, 2, "w", (0, 0)),
                (2, 1, "w", (gap, 0)),
                (3, 2, "e", (gap, 0)),
            )
        for index, (key, label_text) in enumerate(items[:3]):
            column, span, anchor, padx = positions[index]
            cell = ctk.CTkFrame(inner, fg_color="transparent")
            cell.grid(
                row=0,
                column=column,
                columnspan=span,
                sticky="nsew" if index < 2 else "e",
                padx=padx,
            )
            if index > 0:
                ctk.CTkFrame(cell, width=1, fg_color=T.RULE).pack(
                    side="left", fill="y", pady=8
                )
            content = ctk.CTkFrame(cell, fg_color="transparent")
            content.pack(
                side="left" if index < 2 else "right",
                fill="both",
                expand=True,
                padx=(14, 0) if index > 0 else (0, 0),
            )
            ctk.CTkLabel(
                content,
                text=label_text.upper(),
                font=T.mono_font(8),
                text_color=T.DIM,
                anchor=anchor,
                height=13,
            ).pack(fill="x", anchor=anchor)
            value_row = ctk.CTkFrame(content, fg_color="transparent")
            value_row.pack(fill="x", anchor=anchor)
            if index == 2:
                value_row.pack_configure(anchor="e")
            value = ctk.CTkLabel(
                value_row,
                text="—",
                font=T.display_font(17, "normal"),
                text_color=T.INK,
                anchor=anchor,
                height=26,
            )
            unit = ctk.CTkLabel(
                value_row,
                text="",
                font=T.font(9),
                text_color=T.MUTED,
                anchor="w",
                height=16,
            )
            if index < 2:
                value.pack(side="left")
                unit.pack(side="left", padx=(3, 0), pady=(8, 0))
            else:
                unit.pack(side="right", pady=(8, 0))
                value.pack(side="right", padx=(0, 4))
            self._values[key] = value
            self._units[key] = unit

        ctk.CTkFrame(self, height=1, fg_color=T.RULE, corner_radius=0).place(
            relx=0, rely=1.0, relwidth=1.0, anchor="sw"
        )

    def set_value(
        self,
        key: str,
        value: str,
        color: Optional[str] = None,
        unit: Optional[str] = None,
    ) -> None:
        label = self._values.get(key)
        if label is None:
            return
        try:
            label.configure(text=value)
            if color:
                label.configure(text_color=color)
            unit_label = self._units.get(key)
            if unit_label is not None:
                unit_label.configure(text=unit or "")
        except Exception:
            pass

    def value_label(self, key: str):
        return self._values.get(key)


class SectionCard(ctk.CTkFrame):
    """A section with a typographic header and a hairline, not a boxed card."""

    def __init__(
        self,
        master,
        title: str,
        subtitle: str = "",
        *,
        compact: bool = False,
    ):
        super().__init__(master, fg_color="transparent")
        self.grid_columnconfigure(0, weight=1)
        header = ctk.CTkFrame(self, fg_color="transparent")
        header.grid(
            row=0,
            column=0,
            sticky="ew",
            pady=(0, 8) if compact else (0, 10),
        )
        header.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(
            header,
            text=title,
            font=T.font(12, "bold"),
            text_color=T.TEXT,
            anchor="w",
            height=20,
        ).grid(row=0, column=0, sticky="ew")
        self.header_actions = ctk.CTkFrame(header, fg_color="transparent", width=1, height=1)
        self.header_actions.grid(row=0, column=1, sticky="e")
        if subtitle:
            ctk.CTkLabel(
                header,
                text=subtitle,
                font=T.font(9),
                text_color=T.MUTED,
                anchor="w",
                justify="left",
                wraplength=680,
                height=16,
            ).grid(row=1, column=0, columnspan=2, sticky="ew", pady=(2, 0))
        ctk.CTkFrame(self, height=1, fg_color=T.BORDER_SOFT, corner_radius=0).grid(
            row=1, column=0, sticky="ew"
        )
        self.body = ctk.CTkFrame(self, fg_color="transparent")
        self.body.grid(
            row=2,
            column=0,
            sticky="ew",
            pady=10 if compact else 14,
        )
        self.body.grid_columnconfigure(0, weight=1)


class ToggleRow(ctk.CTkFrame):
    def __init__(self, master, title: str, description: str = ""):
        super().__init__(master, fg_color="transparent")
        self.grid_columnconfigure(0, weight=1)
        text = ctk.CTkFrame(self, fg_color="transparent")
        text.grid(row=0, column=0, sticky="w")
        self.title_label = ctk.CTkLabel(
            text,
            text=title,
            font=T.font(10, "bold"),
            text_color=T.TEXT,
            anchor="w",
            height=18,
        )
        self.title_label.pack(fill="x")
        self.description_label = None
        if description:
            self.description_label = ctk.CTkLabel(
                text,
                text=description,
                font=T.font(9),
                text_color=T.MUTED,
                anchor="w",
                justify="left",
                wraplength=540,
                height=15,
            )
            self.description_label.pack(fill="x", pady=(2, 0))
        self.switch = ctk.CTkSwitch(
            self,
            text="",
            width=38,
            height=20,
            switch_width=32,
            switch_height=18,
            corner_radius=9,
            fg_color=T.BORDER,
            progress_color=T.ACCENT,
            button_color="#FFFFFF",
            button_hover_color="#FFFFFF",
            border_width=0,
        )
        self.switch.grid(row=0, column=1, sticky="e", padx=(16, 0))
        T.add_focus_ring(self.switch)

    def get(self) -> int:
        return self.switch.get()

    def select(self) -> None:
        self._set_checked(True)

    def deselect(self) -> None:
        self._set_checked(False)

    def _set_checked(self, checked: bool) -> None:
        state = self.switch.cget("state")
        if state == "disabled":
            self.switch.configure(state="normal")
            try:
                if checked:
                    self.switch.select()
                else:
                    self.switch.deselect()
            finally:
                self.switch.configure(state="disabled")
        elif checked:
            self.switch.select()
        else:
            self.switch.deselect()

    def _set_enabled(self, enabled: bool) -> None:
        try:
            self.switch.configure(state="normal" if enabled else "disabled")
            self.title_label.configure(
                text_color=T.TEXT if enabled else T.MUTED_DARK
            )
            if self.description_label is not None:
                self.description_label.configure(
                    text_color=T.MUTED if enabled else T.MUTED_DARK
                )
        except Exception:
            pass

    def configure(self, **kwargs):  # type: ignore[override]
        switch_keys = {"command", "state"}
        switch_kwargs = {k: v for k, v in kwargs.items() if k in switch_keys}
        frame_kwargs = {k: v for k, v in kwargs.items() if k not in switch_keys}
        if "state" in switch_kwargs:
            self._set_enabled(switch_kwargs["state"] != "disabled")
            switch_kwargs.pop("state", None)
        if switch_kwargs:
            self.switch.configure(**switch_kwargs)
        if frame_kwargs:
            super().configure(**frame_kwargs)


class GiftRow(ctk.CTkFrame):
    """One auction lot: number, gift, attributes, estimate and actions."""

    def __init__(
        self,
        master,
        entry: MarketEntry,
        on_buy: Callable[[MarketEntry], None],
        on_open: Callable[[MarketEntry], None],
        on_copy: Optional[Callable[[MarketEntry], None]] = None,
    ):
        m = MARKET
        super().__init__(
            master,
            fg_color=T.PAGE,
            corner_radius=0,
            height=m.row_height,
        )
        self.grid_propagate(False)
        self.grid_rowconfigure(0, weight=1)
        pad = _px(self, m.pad)
        gap = _px(self, m.gap)
        lot_width = _px(self, m.lot_width)
        attr_width = _px(self, m.attr_width)
        price_width = _px(self, m.price_width)
        action_width = _px(self, m.action_width)
        self.grid_columnconfigure(0, minsize=lot_width)
        self.grid_columnconfigure(1, weight=1)
        self.grid_columnconfigure(2, minsize=attr_width)
        self.grid_columnconfigure(3, minsize=price_width)
        self.grid_columnconfigure(4, minsize=action_width)

        self.entry = entry
        self._on_buy = on_buy
        self._on_open = on_open
        self._on_copy = on_copy
        self._image = None
        self._hovered = False
        self._best = False
        self._fit_after = None
        self._fit_attempts = 0
        self._menu = ContextMenu(self)

        self.lot_label = ctk.CTkLabel(
            self,
            text="000",
            font=T.mono_font(9),
            text_color=T.DIM,
            anchor="w",
            width=m.lot_width,
            height=18,
        )
        self.lot_label.grid(
            row=0, column=0, sticky="w", padx=(pad, gap)
        )

        gift = ctk.CTkFrame(
            self,
            fg_color="transparent",
            width=1,
            height=m.row_height,
        )
        gift.grid(row=0, column=1, sticky="nsew", padx=(0, gap))
        gift.grid_propagate(False)
        gift.grid_rowconfigure(0, weight=1)
        gift.grid_rowconfigure(1, weight=1)
        gift.grid_columnconfigure(1, weight=1)

        self.thumb_shell = ctk.CTkFrame(
            gift,
            width=m.thumb_size,
            height=m.thumb_size,
            fg_color=T.THUMB_BG,
            border_width=1,
            border_color=T.THUMB_BORDER,
            corner_radius=5,
        )
        if m.density < 2:
            self.thumb_shell.grid(row=0, column=0, rowspan=2, sticky="w")
        self.thumb_shell.grid_propagate(False)
        self.thumb = ctk.CTkLabel(
            self.thumb_shell,
            text="",
            image=T.icon("gift", 17, T.THUMB_BORDER),
            width=m.thumb_size - 4,
            height=m.thumb_size - 4,
            corner_radius=4,
            fg_color=T.THUMB_BG,
        )
        self.thumb.pack(expand=True)

        self.title_label = ctk.CTkLabel(
            gift,
            text=truncate(entry.title(), 64),
            font=T.display_font(m.gift_title_size, "bold"),
            text_color=T.INK,
            anchor="w",
            height=m.gift_title_size + 6,
        )
        self.title_label.grid(row=0, column=1, sticky="ew", padx=(11, 0))
        self.collection_label = ctk.CTkLabel(
            gift,
            text=truncate(entry.collection_title, 36),
            font=T.font(9),
            text_color=T.MUTED,
            anchor="w",
            height=14,
        )
        self.collection_label.grid(
            row=1, column=1, sticky="new", padx=(11, 0), pady=(1, 0)
        )

        attributes = ctk.CTkFrame(
            self, fg_color="transparent", width=1, height=m.row_height
        )
        if m.density < 3:
            attributes.grid(row=0, column=2, sticky="nsew", padx=(0, gap))
        attributes.grid_propagate(False)
        attr_inner = ctk.CTkFrame(attributes, fg_color="transparent")
        attr_inner.place(x=0, rely=0.5, anchor="w", relwidth=1.0)
        self.attributes_label = ctk.CTkLabel(
            attr_inner,
            text="—",
            font=T.font(m.attr_size),
            text_color=T.TEXT_SOFT,
            anchor="w",
            height=17,
        )
        self.attributes_label.pack(fill="x")
        self.signature_label = ctk.CTkLabel(
            attr_inner,
            text="",
            font=T.font(m.sub_size),
            text_color=T.DIM,
            anchor="w",
            height=15,
        )
        self.signature_label.pack(fill="x", pady=(1, 0))

        estimate = ctk.CTkFrame(self, fg_color="transparent")
        estimate.grid(row=0, column=3, sticky="e", padx=(0, gap))
        estimate.grid_columnconfigure(0, minsize=_px(self, 20))
        estimate.grid_columnconfigure(1, weight=1)

        self.hammer_slot = ctk.CTkFrame(
            estimate, fg_color="transparent", width=20, height=20
        )
        self.hammer_slot.grid(row=0, column=0, padx=(0, 4))
        self.hammer_slot.grid_propagate(False)
        self.hammer_badge = ctk.CTkFrame(
            self.hammer_slot,
            width=20,
            height=20,
            corner_radius=10,
            fg_color=T.ACCENT,
        )
        self.hammer = ctk.CTkLabel(
            self.hammer_badge,
            text="",
            image=T.icon("hammer", 11, T.ACCENT_TEXT),
            width=20,
            height=20,
            fg_color="transparent",
        )
        self.hammer.pack(expand=True)
        self.price_label = ctk.CTkLabel(
            estimate,
            text=format_stars(entry.price_stars),
            font=T.display_font(m.price_size, "bold"),
            text_color=T.PRICE,
            anchor="e",
            height=m.price_size + 6,
        )
        self.price_label.grid(row=0, column=1, sticky="e")

        actions = ctk.CTkFrame(self, fg_color="transparent")
        actions.grid(row=0, column=4, sticky="e", padx=(0, pad))
        self.buy_button = AppButton(
            actions,
            "Купить",
            lambda: self._on_buy(self.entry),
            variant="auction",
            width=m.buy_width,
            height=m.buy_height,
            font_size=9,
            bold=True,
        )
        self.buy_button.pack(side="left")
        self.more_button = IconButton(
            actions,
            "more",
            self._show_menu,
            size=m.more_size,
            icon_size=15,
            tooltip="Действия с лотом",
            bordered=False,
        )
        self.more_button.pack(side="left", padx=(3, 0))

        self.rule = ctk.CTkFrame(
            self, height=1, fg_color=T.RULE_SOFT, corner_radius=0
        )
        self.rule.place(relx=0, rely=1.0, relwidth=1.0, anchor="sw")

        bind_tree(self, "<Enter>", self._enter)
        bind_tree(self, "<Leave>", self._leave)
        bind_tree(self, "<Button-3>", self._show_menu)
        for widget in (
            self,
            gift,
            self.thumb_shell,
            self.thumb,
            self.title_label,
            self.collection_label,
            self.attributes_label,
            self.signature_label,
            self.price_label,
        ):
            widget.bind("<Double-Button-1>", self._double_click, add="+")
        self.title_label.bind("<Button-1>", lambda _e: self._on_open(self.entry))
        self.thumb.bind("<Button-1>", lambda _e: self._on_open(self.entry))
        self.thumb_shell.bind("<Button-1>", lambda _e: self._on_open(self.entry))
        for label in (
            self.title_label,
            self.collection_label,
            self.attributes_label,
            self.signature_label,
        ):
            label.bind("<Configure>", self._schedule_fit, add="+")
        self.bind("<Configure>", self._schedule_fit, add="+")

        self.update_entry(entry)

    def update_entry(self, entry: MarketEntry) -> None:
        self.entry = entry
        m = MARKET
        attributes_text = entry.attributes_text()
        limit = max(18, int(m.attr_width / 6.2))
        try:
            self.title_label.configure(text=truncate(entry.title(), 64))
            self.collection_label.configure(text=truncate(entry.collection_title, 36))
            self.attributes_label.configure(
                text=truncate(attributes_text, limit) if attributes_text else "—",
                text_color=T.TEXT_SOFT if attributes_text else T.DIM,
            )
            self.signature_label.configure(
                text=truncate(entry.signature_label(), limit),
                text_color=T.BRASS if entry.has_signature() else T.DIM,
            )
            self.price_label.configure(text=format_stars(entry.price_stars))
            self._schedule_fit()
        except Exception:
            pass

    def _schedule_fit(self, _event=None) -> None:
        if self._fit_after is not None:
            return
        try:
            self._fit_after = self.after_idle(self._apply_fits)
        except Exception:
            self._fit_after = None

    def _apply_fits(self) -> None:
        self._fit_after = None
        m = MARKET
        tiny = m.density >= 3
        try:
            if not self.winfo_exists():
                return
            gift_bbox = self.grid_bbox(1, 0)
            attr_bbox = None if tiny else self.grid_bbox(2, 0)
        except Exception:
            return
        if not gift_bbox or (not tiny and not attr_bbox):
            self._retry_fit()
            return
        gift_width = int(gift_bbox[2])
        if gift_width <= 8 or (not tiny and int(attr_bbox[2]) <= 8):
            self._retry_fit()
            return
        self._fit_attempts = 0
        text_width = gift_width - _px(self, 11)
        if m.density < 2:
            text_width -= _px(self, m.thumb_size) + _px(self, 11)
        _fit_label(self.title_label, self.entry.title(), width=text_width)
        _fit_label(self.collection_label, self.entry.collection_title, width=text_width)
        if tiny:
            return
        attr_width = int(attr_bbox[2])
        attributes = self.entry.attributes_text()
        signature = self.entry.signature_label()
        _fit_label(self.attributes_label, attributes or "—", width=attr_width)
        _fit_label(self.signature_label, signature, width=attr_width)

    def _retry_fit(self) -> None:
        if self._fit_attempts >= 20:
            return
        self._fit_attempts += 1
        try:
            self.after(60, self._apply_fits)
        except Exception:
            pass

    def set_position(self, number: int, best: bool) -> None:
        self._best = best
        try:
            self.lot_label.configure(
                text=f"{int(number):03d}",
                text_color=T.BRASS if best else T.DIM,
            )
            self.price_label.configure(text_color=T.BRASS if best else T.PRICE)
            self.thumb_shell.configure(
                border_color=T.BRASS_SOFT if best else T.THUMB_BORDER
            )
            if best:
                self.hammer_badge.place(relx=0.5, rely=0.5, anchor="center")
            else:
                self.hammer_badge.place_forget()
            self.buy_button.set_variant(
                "auction-solid" if best else "auction"
            )
            self._apply_background()
        except Exception:
            pass

    def _apply_background(self) -> None:
        try:
            self.configure(
                fg_color=T.BEST_BG if self._best else T.PAGE,
                border_width=1 if self._best else 0,
                border_color=T.BRASS_SOFT,
            )
        except Exception:
            pass

    def _enter(self, _event=None) -> None:
        if self._hovered:
            return
        self._hovered = True
        try:
            self.configure(
                fg_color=T.BEST_BG if self._best else T.HOVER_BG,
            )
        except Exception:
            pass

    def _leave(self, _event=None) -> None:
        self.after(20, self._check_leave)

    def _check_leave(self) -> None:
        if _pointer_inside(self):
            return
        self._hovered = False
        self._apply_background()

    def _double_click(self, _event=None) -> None:
        self._on_open(self.entry)

    def _show_menu(self, event=None) -> None:
        has_slug = bool(self.entry.slug())
        menu = self._menu
        menu.clear()
        menu.add(
            "Купить за Stars",
            lambda: self._on_buy(self.entry),
            disabled=not has_slug,
        )
        menu.add(
            "Открыть в Telegram",
            lambda: self._on_open(self.entry),
            disabled=not has_slug,
        )
        menu.separator()
        if self._on_copy is not None:
            menu.add(
                "Копировать slug",
                lambda: self._on_copy(self.entry),
                disabled=not has_slug,
            )
        menu.add("Копировать название", self._copy_title)
        menu.show(event)

    def _copy_title(self) -> None:
        try:
            self.clipboard_clear()
            self.clipboard_append(self.entry.title())
        except Exception:
            pass

    def set_image(self, image) -> None:
        if image is None:
            return
        self._image = image
        try:
            self.thumb.configure(image=image, text="")
        except Exception:
            pass


class GiftListHeader(ctk.CTkFrame):
    """Column labels for the auction lots, ruled like a printed catalogue."""

    def __init__(self, master):
        m = MARKET
        super().__init__(
            master,
            fg_color=T.THEAD,
            corner_radius=0,
            height=m.thead_height,
        )
        self.grid_propagate(False)
        self.grid_rowconfigure(0, weight=1)
        pad = _px(self, m.pad)
        gap = _px(self, m.gap)
        self.grid_columnconfigure(0, minsize=_px(self, m.lot_width))
        self.grid_columnconfigure(1, weight=1)
        self.grid_columnconfigure(2, minsize=_px(self, m.attr_width))
        self.grid_columnconfigure(3, minsize=_px(self, m.price_width))
        self.grid_columnconfigure(4, minsize=_px(self, m.action_width))

        columns = [
            (0, "ЛОТ", "w", (pad, gap), m.lot_width),
            (1, "ПОДАРОК", "w", (0, gap), 0),
        ]
        if m.density < 3:
            columns.append((2, "АТРИБУТЫ", "w", (0, gap), 0))
        columns.extend(
            (
                (3, "ЭСТИМЕЙТ", "e", (0, gap), 0),
                (4, "ДЕЙСТВИЯ", "e", (0, pad), 0),
            )
        )
        for index, (column, text, anchor, padx, width) in enumerate(columns):
            label = ctk.CTkLabel(
                self,
                text=text,
                font=T.mono_font(8),
                text_color=T.DIM,
                anchor=anchor,
                width=width,
                height=13,
            )
            label.grid(
                row=0,
                column=column,
                sticky=("w" if anchor == "w" else "e"),
                padx=padx,
            )

        ctk.CTkFrame(self, height=1, fg_color=T.RULE, corner_radius=0).place(
            relx=0, rely=1.0, relwidth=1.0, anchor="sw"
        )


class AccountRow(ctk.CTkFrame):
    def __init__(
        self,
        master,
        label: str,
        details: str,
        *,
        active: bool,
        on_select: Callable[[], None],
        on_delete: Callable[[], None],
        on_connect: Optional[Callable[[], None]] = None,
    ):
        super().__init__(
            master, fg_color=T.BG, corner_radius=0, height=60
        )
        self.pack_propagate(False)
        self._hovered = False
        self._on_select = on_select
        self._on_delete = on_delete
        self._on_connect = on_connect
        self._active = active
        self._menu = ContextMenu(self)

        self.more_button = IconButton(
            self,
            "more",
            self._show_menu,
            size=26,
            icon_size=15,
            tooltip="Действия с аккаунтом",
        )
        self.more_button.pack(side="right", padx=(8, 8))

        if active:
            self.status_badge = ctk.CTkLabel(
                self,
                text="АКТИВЕН",
                font=T.font(8, "bold"),
                text_color=T.SUCCESS,
                fg_color=T.SUCCESS_SOFT,
                corner_radius=3,
                width=62,
                height=18,
            )
            self.status_badge.pack(side="right", padx=(6, 2))
        else:
            self.select_button = AppButton(
                self,
                "Выбрать",
                on_select,
                variant="secondary",
                width=76,
                height=27,
                font_size=9,
            )
            self.select_button.pack(side="right", padx=(6, 2))

        initial = (label.lstrip("@") or "?")[:1].upper()
        self.avatar = ctk.CTkLabel(
            self,
            text=initial,
            width=34,
            height=34,
            corner_radius=17,
            fg_color=T.ACCENT_SOFT if active else T.SURFACE_ALT,
            text_color=T.ACCENT if active else T.TEXT_SOFT,
            font=T.font(12, "bold"),
        )
        self.avatar.pack(side="left", padx=(12, 12))

        self.info = ctk.CTkFrame(self, fg_color="transparent")
        self.info.pack(side="left", fill="both", expand=True)
        info_inner = ctk.CTkFrame(self.info, fg_color="transparent")
        info_inner.place(x=0, rely=0.5, anchor="w", relwidth=1.0)
        self.name_label = ctk.CTkLabel(
            info_inner,
            text=label,
            font=T.font(11, "bold"),
            text_color=T.TEXT,
            anchor="w",
            height=18,
        )
        self.name_label.pack(fill="x")
        self.details_label = ctk.CTkLabel(
            info_inner,
            text=details,
            font=T.font(9),
            text_color=T.MUTED,
            anchor="w",
            height=15,
        )
        self.details_label.pack(fill="x", pady=(1, 0))

        ctk.CTkFrame(
            self, height=1, fg_color=T.BORDER_SOFT, corner_radius=0
        ).place(relx=0, rely=1.0, relwidth=1.0, anchor="sw")

        bind_tree(self, "<Enter>", self._enter)
        bind_tree(self, "<Leave>", self._leave)
        bind_tree(self, "<Button-3>", self._show_menu)
        for widget in (
            self,
            self.avatar,
            self.info,
            info_inner,
            self.name_label,
            self.details_label,
        ):
            widget.bind("<Double-Button-1>", self._double_click, add="+")

    def _enter(self, _event=None) -> None:
        if self._hovered:
            return
        self._hovered = True
        try:
            self.configure(fg_color=T.CARD_SOFT)
        except Exception:
            pass

    def _leave(self, _event=None) -> None:
        self.after(20, self._check_leave)

    def _check_leave(self) -> None:
        if _pointer_inside(self):
            return
        self._hovered = False
        try:
            self.configure(fg_color=T.BG)
        except Exception:
            pass

    def _double_click(self, _event=None) -> None:
        if not self._active:
            self._on_select()

    def _show_menu(self, event=None) -> None:
        menu = self._menu
        menu.clear()
        if not self._active:
            menu.add("Выбрать аккаунт", self._on_select)
        if self._on_connect is not None:
            menu.add("Подключиться", self._on_connect)
        menu.separator()
        menu.add("Удалить аккаунт", self._on_delete, danger=True)
        menu.show(event)


class EmptyState(ctk.CTkFrame):
    def __init__(
        self,
        master,
        title: str,
        text: str,
        action_text: Optional[str] = None,
        action: Optional[Callable[[], None]] = None,
        *,
        icon_name: str = "gift",
    ):
        super().__init__(master, fg_color="transparent")
        box = ctk.CTkFrame(self, fg_color="transparent")
        box.pack(pady=36, expand=True)
        ctk.CTkLabel(
            box,
            text="",
            image=T.icon(icon_name, 27, T.BRASS),
            height=30,
        ).pack(pady=(0, 2))
        ctk.CTkLabel(
            box,
            text=title,
            font=T.display_font(18, "normal"),
            text_color=T.INK,
            height=26,
        ).pack(pady=(8, 2))
        ctk.CTkLabel(
            box,
            text=text,
            font=T.font(11),
            text_color=T.MUTED,
            wraplength=380,
            justify="center",
            height=17,
        ).pack(padx=24)
        if action_text and action:
            AppButton(
                box,
                action_text,
                action,
                variant="auction",
                width=160,
                height=32,
                font_size=10,
                bold=True,
            ).pack(pady=(16, 0))


# ── account selector ───────────────────────────────────────────────────────


class AccountSelector(ctk.CTkFrame):
    def __init__(
        self,
        master,
        command: Callable[[str], None],
        *,
        on_manage: Optional[Callable[[], None]] = None,
    ):
        super().__init__(
            master,
            fg_color=T.PANEL,
            corner_radius=8,
            border_width=1,
            border_color=T.BORDER,
            height=38,
            width=230,
        )
        self._command = command
        self._on_manage = on_manage
        self._values: List[str] = []
        self._value = ""
        self._state = "normal"
        self._compact = False
        self._menu = ContextMenu(self)
        self.pack_propagate(False)

        self.avatar = ctk.CTkLabel(
            self,
            text="?",
            width=24,
            height=24,
            corner_radius=12,
            fg_color=T.AVATAR_BG,
            text_color=T.BRASS,
            font=T.font(9, "bold"),
        )
        self.avatar.pack(side="left", padx=(8, 8))
        self.label = ctk.CTkLabel(
            self,
            text="Нет аккаунтов",
            font=T.font(10),
            text_color=T.MUTED,
            anchor="w",
            height=20,
        )
        self.label.pack(side="left", fill="x", expand=True)
        self.chevron = ctk.CTkLabel(
            self,
            text="",
            image=T.icon("chevron-down", 12, T.DIM),
            width=14,
            height=22,
        )
        self.chevron.pack(side="right", padx=(4, 8))

        for widget in (self, self.avatar, self.label, self.chevron):
            widget.bind("<Button-1>", self._show_menu, add="+")
        self.bind("<Enter>", self._enter, add="+")
        self.bind("<Leave>", self._leave, add="+")
        Tooltip(self, "Активный аккаунт Telegram")
        # Map the popup off-screen while the window settles, so the first
        # click does not pay the initial Toplevel mapping cost.
        self.after(900, self._menu.prewarm)

    def set_compact(self, compact: bool) -> None:
        if compact == self._compact:
            return
        self._compact = compact
        try:
            if compact:
                self.label.pack_forget()
                self.chevron.pack_forget()
                self.avatar.pack_forget()
                self.avatar.pack(side="left", expand=True)
            else:
                self.avatar.pack_forget()
                self.label.pack_forget()
                self.chevron.pack_forget()
                self.avatar.pack(side="left", padx=(8, 8))
                self.label.pack(side="left", fill="x", expand=True)
                self.chevron.pack(side="right", padx=(4, 8))
        except Exception:
            pass

    def _enter(self, _event=None) -> None:
        if self._state == "normal":
            try:
                self.configure(fg_color=T.CARD_HOVER)
            except Exception:
                pass

    def _leave(self, _event=None) -> None:
        try:
            self.configure(fg_color=T.PANEL)
        except Exception:
            pass

    def _show_menu(self, _event=None) -> None:
        if self._state != "normal":
            return
        menu = self._menu
        menu.clear()
        if not self._values:
            menu.add("Нет сохранённых аккаунтов", None)
        for value in self._values:
            menu.add(
                value,
                lambda v=value: self._choose(v),
                checked=value == self._value,
            )
        if self._on_manage is not None:
            menu.separator()
            menu.add("Управление аккаунтами…", self._on_manage)
        menu.show_at(
            self.winfo_rootx(),
            self.winfo_rooty() + self.winfo_height() + 4,
            min_width=self.winfo_width(),
        )

    def _choose(self, value: str) -> None:
        self.set(value)
        if self._command is not None:
            self._command(value)

    def configure(self, **kwargs):  # type: ignore[override]
        values = kwargs.pop("values", None)
        state = kwargs.pop("state", None)
        if values is not None:
            self.set_values(values)
        if state is not None:
            self._state = state
            try:
                self.label.configure(
                    text_color=T.MUTED if state != "normal" else T.TEXT_SOFT
                )
            except Exception:
                pass
        if kwargs:
            super().configure(**kwargs)

    def set_values(self, values: Sequence[str]) -> None:
        self._values = list(values)
        if not self._values:
            self.set("—")
            try:
                self.label.configure(text="Нет аккаунтов", text_color=T.MUTED)
                self.avatar.configure(text="—")
            except Exception:
                pass

    def set(self, value: str) -> None:
        if value not in self._values and self._values:
            value = self._values[0]
        self._value = value
        text = value if value and value != "—" else "Нет аккаунтов"
        try:
            self.label.configure(
                text=truncate(text, 26),
                text_color=T.TEXT_SOFT if self._values else T.MUTED,
            )
            initial = (text.lstrip("@") or "?")[:1].upper()
            if not self._values:
                initial = "—"
            self.avatar.configure(text=initial)
        except Exception:
            pass

    def get(self) -> str:
        return self._value


# ── notifications and dialogs ──────────────────────────────────────────────


class Toast(ctk.CTkFrame):
    def __init__(self, master):
        super().__init__(
            master,
            fg_color=T.TOAST_BG,
            corner_radius=T.RADIUS_LG,
            border_width=1,
            border_color=T.BRASS_SOFT,
            width=380,
            height=58,
        )
        self.pack_propagate(False)
        self._after_id: Optional[str] = None
        self._anim_after: Optional[str] = None
        self._visible = False
        self._target_y = -44

        self.icon = ctk.CTkLabel(
            self,
            text="●",
            font=T.font(9),
            text_color=T.BRASS,
            width=16,
        )
        self.icon.pack(side="left", padx=(14, 8), pady=12)
        self.message = ctk.CTkLabel(
            self,
            text="",
            font=T.font(10),
            text_color=T.TEXT,
            anchor="w",
            justify="left",
            wraplength=290,
        )
        self.message.pack(side="left", fill="both", expand=True, pady=10)
        self.close_button = ctk.CTkButton(
            self,
            text="",
            image=T.icon("close", 9, T.DIM),
            width=22,
            height=22,
            corner_radius=4,
            fg_color="transparent",
            hover_color=T.CARD_HOVER,
            command=self.hide,
        )
        self.close_button.pack(side="right", padx=(0, 6), anchor="n", pady=6)
        self.bind("<Enter>", self._pause, add="+")
        self.bind("<Leave>", self._resume, add="+")
        self.place_forget()

    def show(self, message: str, kind: str = "info") -> None:
        if not self.winfo_exists():
            return
        styles = {
            "info": T.BRASS,
            "success": T.BRASS,
            "error": T.DANGER,
            "warning": T.WARNING,
        }
        color = styles.get(kind, styles["info"])
        try:
            self.icon.configure(text_color=color)
            self.message.configure(text=message)
            self.configure(border_color=T.DANGER if kind == "error" else T.BRASS_SOFT)
        except Exception:
            pass
        self._cancel_timers()
        self.update_idletasks()
        height = max(52, min(150, self.message.winfo_reqheight() + 22))
        try:
            self.configure(height=height)
        except Exception:
            pass
        self.lift()
        self._visible = True
        start = self._target_y + 18
        try:
            self.place(relx=1.0, x=-16, rely=1.0, y=start, anchor="se")
        except Exception:
            return
        self._animate(0, start, self._target_y)
        self._after_id = self.after(5200, self._slide_out)

    def _pause(self, _event=None) -> None:
        if self._after_id is not None:
            try:
                self.after_cancel(self._after_id)
            except Exception:
                pass
            self._after_id = None

    def _resume(self, _event=None) -> None:
        if self._visible:
            self._after_id = self.after(2200, self._slide_out)

    def _cancel_timers(self) -> None:
        for attr in ("_after_id", "_anim_after"):
            value = getattr(self, attr, None)
            if value is not None:
                try:
                    self.after_cancel(value)
                except Exception:
                    pass
                setattr(self, attr, None)

    def _animate(self, step: int, start: int, target: int) -> None:
        if not self._visible:
            return
        steps = 9
        if step >= steps:
            try:
                self.place_configure(y=target)
            except Exception:
                pass
            return
        t = step / float(steps)
        eased = 1.0 - (1.0 - t) ** 3
        value = int(start + (target - start) * eased)
        try:
            self.place_configure(y=value)
        except Exception:
            return
        self._anim_after = self.after(
            14, lambda: self._animate(step + 1, start, target)
        )

    def hide(self) -> None:
        self._visible = False
        self._cancel_timers()
        try:
            self.place_forget()
        except Exception:
            pass

    def _slide_out(self) -> None:
        self._after_id = None
        self.hide()


class ConfirmDialog(ctk.CTkToplevel):
    # Same reason as LoginDialog: custom chrome, no native title bar to tint.
    _deactivate_windows_window_header_manipulation = True

    def __init__(
        self,
        parent,
        title: str,
        message: str,
        confirm_text: str = "Подтвердить",
        cancel_text: str = "Отмена",
        danger: bool = False,
    ):
        super().__init__(parent, fg_color=T.PANEL)
        self.result = False
        self._title = title
        self.withdraw()
        self.transient(parent)
        self.resizable(False, False)
        self.protocol("WM_DELETE_WINDOW", self._cancel)
        self.bind("<Escape>", lambda _e: self._cancel())

        self.surface = ctk.CTkFrame(self, fg_color=T.PANEL, corner_radius=0)
        self.surface.pack(fill="both", expand=True)
        ctk.CTkFrame(
            self.surface, height=2, fg_color=T.BRASS, corner_radius=0
        ).pack(fill="x")

        header = ctk.CTkFrame(self.surface, fg_color="transparent", height=48)
        header.pack(fill="x", padx=20, pady=(14, 0))
        header.pack_propagate(False)
        self.header_icon = ctk.CTkLabel(
            header,
            text="",
            image=T.icon("hammer" if not danger else "alert", 17, T.BRASS if not danger else T.DANGER),
        )
        self.header_icon.pack(side="left", padx=(0, 9))
        title_label = ctk.CTkLabel(
            header,
            text=title,
            font=T.display_font(18, "normal"),
            text_color=T.INK,
            anchor="w",
        )
        title_label.pack(side="left", fill="x", expand=True)
        close = IconButton(header, "close", self._cancel, size=26, icon_size=11)
        close.pack(side="right")
        for widget in (header, title_label):
            widget.bind("<ButtonPress-1>", self._drag, add="+")

        ctk.CTkLabel(
            self.surface,
            text="ПОДТВЕРЖДЕНИЕ",
            font=T.mono_font(8),
            text_color=T.DIM,
            anchor="w",
        ).pack(fill="x", padx=20, pady=(0, 2))

        ctk.CTkLabel(
            self.surface,
            text=message,
            font=T.font(11),
            text_color=T.TEXT_SOFT,
            justify="left",
            anchor="w",
            wraplength=390,
        ).pack(fill="x", padx=20, pady=(8, 0))

        ctk.CTkFrame(
            self.surface, height=1, fg_color=T.RULE, corner_radius=0
        ).pack(fill="x", padx=20, pady=(16, 0))

        buttons = ctk.CTkFrame(self.surface, fg_color="transparent")
        buttons.pack(fill="x", padx=20, pady=(12, 16))
        self.confirm_button = AppButton(
            buttons,
            confirm_text,
            self._confirm,
            variant="danger" if danger else "primary",
            width=120,
            height=34,
            font_size=10,
            bold=True,
        )
        self.confirm_button.pack(side="right")
        AppButton(
            buttons,
            cancel_text,
            self._cancel,
            variant="secondary",
            width=96,
            height=34,
            font_size=9,
        ).pack(side="right", padx=(0, 8))

        self.update_idletasks()
        try:
            scale = float(ctk.ScalingTracker.get_window_scaling(self)) or 1.0
        except Exception:
            scale = 1.0
        height = max(176, int(round((self.surface.winfo_reqheight() + 2) / scale)))
        _center_on_parent(self, parent, 440, height)
        self.after(20, self._activate)

    def _drag(self, _event=None) -> None:
        start_window_drag(self)

    def _activate(self) -> None:
        try:
            install_window_chrome(self, enable_maximize=False)
            self.attributes("-alpha", 0.0)
            if getattr(self.master, "_fullscreen", False):
                self.attributes("-topmost", True)
            self.deiconify()
            self.lift()
            self.grab_set()
            self.focus_force()
            self.after(10, lambda: self._fade(0))
            self.confirm_button.focus_set()
        except Exception:
            try:
                self.deiconify()
            except Exception:
                pass

    def _fade(self, step: int) -> None:
        steps = 6
        if step >= steps:
            try:
                self.attributes("-alpha", 1.0)
            except Exception:
                pass
            return
        try:
            self.attributes("-alpha", (step + 1) / float(steps))
            self.after(16, lambda: self._fade(step + 1))
        except Exception:
            pass

    def _confirm(self) -> None:
        self.result = True
        self._close()

    def _cancel(self) -> None:
        self.result = False
        self._close()

    def _close(self) -> None:
        try:
            self.grab_release()
        except Exception:
            pass
        try:
            self.destroy()
        except Exception:
            pass


def ask_confirm(
    parent,
    title: str,
    message: str,
    confirm_text: str = "Подтвердить",
    danger: bool = False,
) -> bool:
    dialog = ConfirmDialog(
        parent,
        title,
        message,
        confirm_text=confirm_text,
        danger=danger,
    )
    parent.wait_window(dialog)
    return dialog.result


# ── legacy aliases ─────────────────────────────────────────────────────────
GiftCard = GiftRow
