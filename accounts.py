from __future__ import annotations

import shutil
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from telethon import TelegramClient

from config import APP_DIR, SESSION_PATH, load_settings, save_settings

# Официальный API Telegram Desktop (используется opentele при импорте tdata)
TELEGRAM_DESKTOP_API_ID = 2040
TELEGRAM_DESKTOP_API_HASH = "b18441a1ff607e10a989891a5462e627"


def coerce_api_settings(settings: Dict[str, Any]) -> Dict[str, Any]:
    """Нормализует api_id/api_hash; отклоняет перепутанные поля (hash как число)."""
    settings = dict(settings)
    raw_id = settings.get("api_id")
    raw_hash = settings.get("api_hash")
    try:
        settings["api_id"] = int(raw_id) if raw_id not in (None, "", False) else 0
    except (TypeError, ValueError) as exc:
        raise ValueError("api_id должен быть числом с my.telegram.org/apps") from exc

    if isinstance(raw_hash, (int, float)):
        raise ValueError(
            "api_hash должен быть строкой с my.telegram.org/apps, а не числом. "
            "Не подставляйте сюда api_id."
        )
    if isinstance(raw_hash, bytes):
        settings["api_hash"] = raw_hash.decode("utf-8", errors="replace").strip()
    else:
        settings["api_hash"] = str(raw_hash or "").strip()
    return settings


def ensure_api_credentials(
    settings: Dict[str, Any],
    client: Optional[TelegramClient] = None,
) -> Dict[str, Any]:
    """Для tdata api_id/api_hash не обязательны — подставляем из клиента или Desktop API."""
    settings = dict(settings)
    api_id = int(settings.get("api_id") or 0)
    api_hash = str(settings.get("api_hash") or "").strip()
    if api_id and api_hash:
        return settings

    if client is not None:
        cid = getattr(client, "api_id", None)
        chash = getattr(client, "api_hash", None)
        if cid and chash:
            settings["api_id"] = int(cid)
            settings["api_hash"] = str(chash)
            return settings

    settings["api_id"] = TELEGRAM_DESKTOP_API_ID
    settings["api_hash"] = TELEGRAM_DESKTOP_API_HASH
    return settings


def account_session_path(account_id: str) -> Path:
    return APP_DIR / "sessions" / f"{account_id}.session"


def account_session_file(account: Dict[str, Any]) -> Path:
    """Путь к файлу сессии конкретного аккаунта (включая legacy)."""
    name = str(account.get("session_file") or "").strip()
    if name:
        if account.get("id") == "legacy":
            return APP_DIR / name
        return APP_DIR / "sessions" / name
    return account_session_path(str(account.get("id") or ""))


def _new_account_id(user_id: int) -> str:
    return f"u{user_id}"


def list_accounts(settings: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    data = settings if settings is not None else load_settings()
    accounts = data.get("accounts") or []
    return [a for a in accounts if isinstance(a, dict) and a.get("id")]


def find_account(settings: Dict[str, Any], account_id: str) -> Optional[Dict[str, Any]]:
    for item in list_accounts(settings):
        if item.get("id") == account_id:
            return item
    return None


def get_active_account_id(settings: Dict[str, Any]) -> str:
    active = str(settings.get("active_account_id") or "").strip()
    accounts = list_accounts(settings)
    if active and find_account(settings, active):
        return active
    if accounts:
        return str(accounts[0]["id"])
    return ""


def get_active_account(settings: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    account_id = get_active_account_id(settings)
    if not account_id:
        return None
    return find_account(settings, account_id)


def set_active_account(settings: Dict[str, Any], account_id: str) -> Dict[str, Any]:
    if account_id and not find_account(settings, account_id):
        raise ValueError("Аккаунт не найден")
    settings = dict(settings)
    settings["active_account_id"] = account_id
    save_settings(settings)
    return settings


def remove_account(settings: Dict[str, Any], account_id: str) -> Dict[str, Any]:
    settings = dict(settings)
    account = find_account(settings, account_id)
    accounts = [a for a in list_accounts(settings) if a.get("id") != account_id]
    settings["accounts"] = accounts
    if settings.get("active_account_id") == account_id:
        settings["active_account_id"] = accounts[0]["id"] if accounts else ""
    save_settings(settings)

    if account is not None:
        path = account_session_file(account)
        for suffix in ("", "-journal", "-wal", "-shm"):
            candidate = Path(str(path) + suffix)
            if candidate.exists():
                try:
                    candidate.unlink()
                except OSError:
                    pass
    return settings


async def register_client_account(
    settings: Dict[str, Any],
    client: TelegramClient,
    *,
    phone: str = "",
    label: str = "",
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    me = await client.get_me()
    if me is None:
        raise RuntimeError("Не удалось получить профиль")

    user_id = int(me.id)
    account_id = _new_account_id(user_id)
    name = (label or getattr(me, "first_name", None) or "").strip()
    if not name:
        name = (getattr(me, "username", None) or "").strip()
    if not name:
        name = f"ID {user_id}"

    username = (getattr(me, "username", None) or "").strip()
    display = f"@{username}" if username else name

    sessions_dir = APP_DIR / "sessions"
    sessions_dir.mkdir(parents=True, exist_ok=True)
    target = account_session_path(account_id)

    session = client.session
    if hasattr(session, "save"):
        try:
            session.save()
        except Exception:
            pass

    current = Path(str(getattr(session, "filename", "") or ""))
    if current.is_file() and current.resolve() != target.resolve():
        target.parent.mkdir(parents=True, exist_ok=True)
        # SQLite keeps sidecar files next to the main session. They must travel
        # with it, otherwise a copied session can lose its latest state.
        for suffix in ("", "-journal", "-wal", "-shm"):
            source = Path(str(current) + suffix)
            destination = Path(str(target) + suffix)
            if not source.is_file():
                continue
            try:
                shutil.copy2(source, destination)
            except OSError:
                pass

    settings = dict(settings)
    accounts = [a for a in list_accounts(settings) if a.get("id") != account_id]
    accounts.append(
        {
            "id": account_id,
            "user_id": user_id,
            "name": name,
            "display": display,
            "phone": phone.strip(),
            "session_file": target.name,
            "last_used": int(time.time()),
        }
    )
    settings["accounts"] = accounts
    settings["active_account_id"] = account_id
    save_settings(settings)
    return settings, find_account(settings, account_id) or {}


def migrate_legacy_session(settings: Dict[str, Any]) -> Dict[str, Any]:
    if list_accounts(settings):
        return settings
    if not SESSION_PATH.exists():
        return settings
    settings = dict(settings)
    settings.setdefault("accounts", [])
    settings["active_account_id"] = ""
    legacy_id = "legacy"
    settings["accounts"] = [
        {
            "id": legacy_id,
            "user_id": 0,
            "name": "Сохранённый",
            "display": "Сохранённый аккаунт",
            "phone": "",
            "session_file": SESSION_PATH.name,
            "last_used": int(time.time()),
        }
    ]
    settings["active_account_id"] = legacy_id
    save_settings(settings)
    return settings


PHONE_LOGIN_SESSION_PREFIX = "_phone_login"
TDATA_IMPORT_SESSION_PREFIX = "_tdata_import"


def _clear_temp_sessions(prefix: str) -> None:
    sessions_dir = APP_DIR / "sessions"
    if not sessions_dir.is_dir():
        return
    for path in sessions_dir.glob(f"{prefix}*"):
        if not path.is_file():
            continue
        try:
            path.unlink()
        except OSError:
            pass


def clear_phone_login_session() -> None:
    """Удалить все временные сессии входа по телефону."""
    _clear_temp_sessions(PHONE_LOGIN_SESSION_PREFIX)


def clear_tdata_import_session() -> None:
    """Удалить временную сессию, созданную при импорте tdata."""
    _clear_temp_sessions(TDATA_IMPORT_SESSION_PREFIX)


def new_phone_login_session_path() -> Path:
    sessions_dir = APP_DIR / "sessions"
    sessions_dir.mkdir(parents=True, exist_ok=True)
    return sessions_dir / f"{PHONE_LOGIN_SESSION_PREFIX}_{int(time.time() * 1000)}"


def make_phone_login_client(settings: Dict[str, Any]) -> TelegramClient:
    """Отдельная временная сессия для входа по номеру (не трогает активный аккаунт)."""
    settings = coerce_api_settings(settings)
    api_id = int(settings["api_id"])
    api_hash = str(settings["api_hash"])
    if not api_id or not api_hash:
        raise ValueError(
            "Укажите api_id и api_hash с https://my.telegram.org/apps "
            "(вкладка «Телефон» в окне входа)"
        )
    session_path = new_phone_login_session_path()
    client = TelegramClient(str(session_path), api_id, api_hash)
    if not isinstance(client.api_hash, str):
        raise ValueError(
            "Неверный api_hash (ожидается строка с my.telegram.org/apps). "
            "Проверьте, что api_id и api_hash не перепутаны."
        )
    return client


def make_client(settings: Dict[str, Any], account: Optional[Dict[str, Any]] = None) -> TelegramClient:
    settings = ensure_api_credentials(settings)
    api_id = int(settings.get("api_id") or 0)
    api_hash = str(settings.get("api_hash") or "").strip()

    account = account or get_active_account(settings)
    if account:
        session = account_session_file(account)
    else:
        session = SESSION_PATH

    return TelegramClient(str(session), api_id, str(api_hash))


def account_label(account: Dict[str, Any]) -> str:
    return str(account.get("display") or account.get("name") or account.get("id"))


async def finalize_login(
    settings: Dict[str, Any],
    client: TelegramClient,
    *,
    phone: str = "",
) -> Tuple[Dict[str, Any], TelegramClient, str]:
    settings = ensure_api_credentials(settings, client)
    settings, account = await register_client_account(settings, client, phone=phone)
    save_settings(settings)
    try:
        await client.disconnect()
    except Exception:
        pass

    new_client = make_client(settings, account)
    try:
        await new_client.connect()
        if not await new_client.is_user_authorized():
            raise RuntimeError("Сессия не сохранилась — войдите снова")

        me = await new_client.get_me()
        name = (getattr(me, "first_name", None) or "").strip() or account_label(account)
        return settings, new_client, name
    except Exception:
        try:
            await new_client.disconnect()
        except Exception:
            pass
        raise
