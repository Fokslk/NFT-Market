from __future__ import annotations

import json
import os
import tempfile
import threading
from pathlib import Path
from typing import Any, Dict

_DEFAULT_HOME = Path.home() / ".cheapest_nft_market"
APP_DIR = Path(
    os.environ.get("CHEAPEST_NFT_MARKET_HOME", str(_DEFAULT_HOME))
).expanduser()
SESSION_PATH = APP_DIR / "session.session"
SETTINGS_PATH = APP_DIR / "settings.json"

DEFAULT_SETTINGS: Dict[str, Any] = {
    "api_id": 0,
    "api_hash": "",
    "display_count": 30,
    "max_collections": 50,
    "per_type_limit": 2,
    "parallel_requests": 10,
    "auto_refresh": False,
    "auto_refresh_list": False,
    "auto_refresh_interval_sec": 60,
    "auto_buy_enabled": False,
    "auto_buy_max_price": 0,
    "auto_buy_max_per_scan": 3,
    "auto_buy_skip_signed": True,
    "active_account_id": "",
    "accounts": [],
    "appearance_mode": "system",
    "window_rect": [],
    "window_maximized": False,
}

# JSON settings are written from the UI thread and from login/account workers.
# The lock keeps a read-modify-write from resurrecting or dropping fields.
_SETTINGS_LOCK = threading.RLock()


def ensure_app_dir() -> None:
    APP_DIR.mkdir(parents=True, exist_ok=True)
    (APP_DIR / "sessions").mkdir(parents=True, exist_ok=True)


def load_settings() -> Dict[str, Any]:
    with _SETTINGS_LOCK:
        return _load_settings_unlocked()


def _load_settings_unlocked() -> Dict[str, Any]:
    ensure_app_dir()
    if not SETTINGS_PATH.exists():
        return dict(DEFAULT_SETTINGS)
    try:
        data = json.loads(SETTINGS_PATH.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return dict(DEFAULT_SETTINGS)
    if not isinstance(data, dict):
        return dict(DEFAULT_SETTINGS)
    merged = dict(DEFAULT_SETTINGS)
    merged["accounts"] = []
    merged.update(data)
    if not isinstance(merged.get("accounts"), list):
        merged["accounts"] = []
    return merged


def save_settings(settings: Dict[str, Any]) -> None:
    with _SETTINGS_LOCK:
        ensure_app_dir()
        payload = _load_settings_unlocked()
        payload.update(settings)
        for key, value in DEFAULT_SETTINGS.items():
            if key not in payload:
                payload[key] = value
        if not isinstance(payload.get("accounts"), list):
            payload["accounts"] = []
        _atomic_write(SETTINGS_PATH, json.dumps(payload, ensure_ascii=False, indent=2))



def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=path.name + ".",
        suffix=".tmp",
        dir=str(path.parent),
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
