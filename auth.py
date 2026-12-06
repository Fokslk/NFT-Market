from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Optional, Tuple

from telethon import TelegramClient
from telethon.errors import SessionPasswordNeededError
from telethon.tl import functions, types

TDesktop = None
UseCurrentSession = None
_OPENTELE_ERROR = ""


def _patch_opentele_account_api() -> None:
    """Избежать рекурсии Account.api <-> TDesktop.api при нескольких аккаунтах."""
    try:
        from opentele.td import account as acc_mod
    except Exception:
        return

    if getattr(acc_mod.Account, "_api_patched", False):
        return

    def api_setter(self, value) -> None:
        self._Account__api = value
        owner = self.owner
        if getattr(owner, "_syncing_api", False):
            return
        if owner._TDesktop__api != value:
            owner._syncing_api = True
            try:
                owner._TDesktop__api = value
                for acc in owner.accounts:
                    if acc._Account__api != value:
                        acc._Account__api = value
            finally:
                owner._syncing_api = False

    acc_mod.Account.api = property(acc_mod.Account.api.fget, api_setter)
    acc_mod.Account._api_patched = True


def _patch_opentele_lsk_types() -> None:
    """Telegram Desktop добавил новые ключи карты (0x17+); opentele 1.15 их не читает."""
    try:
        import inspect
        import textwrap

        from PyQt5.QtCore import QByteArray
        from opentele.td import account as acc_mod
        from opentele.td import configs as td_configs
    except Exception:
        return

    extra = {
        "lskCustomEmojiKeys": 0x17,
        "lskSearchSuggestions": 0x18,
        "lskWebviewTokens": 0x19,
        "lskRoundPlaceholder": 0x1A,
        "lskInlineBotsDownloads": 0x1B,
        "lskMediaLastPlaybackPositions": 0x1C,
        "lskBotStorages": 0x1D,
        "lskPrefs": 0x1E,
    }
    for name, value in extra.items():
        setattr(td_configs.lskType, name, value)

    if getattr(acc_mod.MapData, "_lsk_patched", False):
        return

    try:
        source = textwrap.dedent(inspect.getsource(acc_mod.MapData.read))
    except (OSError, TypeError):
        return

    if "lskCustomEmojiKeys" in source:
        acc_mod.MapData._lsk_patched = True
        return

    insert = """
        elif keyType == lskType.lskCustomEmojiKeys:
            map.stream.readUInt64()
            map.stream.readUInt64()
            map.stream.readUInt64()
        elif keyType == lskType.lskSearchSuggestions:
            map.stream.readUInt64()
        elif keyType == lskType.lskRoundPlaceholder:
            map.stream.readUInt64()
        elif keyType == lskType.lskInlineBotsDownloads:
            map.stream.readUInt64()
        elif keyType == lskType.lskMediaLastPlaybackPositions:
            map.stream.readUInt64()
        elif keyType == lskType.lskWebviewTokens:
            _webview_bots = QByteArray()
            _webview_other = QByteArray()
            map.stream >> _webview_bots >> _webview_other
        elif keyType == lskType.lskBotStorages:
            _bot_count = map.stream.readUInt32()
            for _ in range(_bot_count):
                map.stream.readUInt64()
                map.stream.readUInt64()
        elif keyType == lskType.lskPrefs:
            map.stream.readUInt64()
"""
    marker = "        else:\n            raise TDataReadMapDataFailed("
    if marker not in source:
        return
    source = source.replace(marker, insert + marker, 1)

    namespace = dict(vars(acc_mod))
    namespace.update(vars(td_configs))
    namespace["QByteArray"] = QByteArray
    exec(compile(source, "<opentele_mapdata_read_patch>", "exec"), namespace)
    acc_mod.MapData.read = namespace["read"]
    acc_mod.MapData._lsk_patched = True


def _patch_opentele_tgcryptox() -> None:
    """TgCryptoX не принимает PyQt QByteArray — конвертируем в bytes."""
    try:
        from PyQt5.QtCore import QByteArray
        from opentele.td import storage as td_storage
        import tgcrypto as tg
    except Exception:
        return

    if getattr(td_storage.Storage, "_tgcryptox_patched", False):
        return

    @staticmethod
    def aes_decrypt_local(src, auth_key, key128):
        aes_key, aes_iv = auth_key.prepareAES_oldmtp(key128, False)
        data = bytes(src) if isinstance(src, QByteArray) else src
        decrypted = tg.ige256_decrypt(data, aes_key, aes_iv)
        return QByteArray(decrypted)

    @staticmethod
    def aes_encrypt_local(src, auth_key, key128):
        aes_key, aes_iv = auth_key.prepareAES_oldmtp(key128, False)
        data = bytes(src) if isinstance(src, QByteArray) else src
        encrypted = tg.ige256_encrypt(data, aes_key, aes_iv)
        return QByteArray(encrypted)

    td_storage.Storage.aesDecryptLocal = aes_decrypt_local
    td_storage.Storage.aesEncryptLocal = aes_encrypt_local
    td_storage.Storage._tgcryptox_patched = True


def check_opentele() -> tuple[bool, str]:
    global TDesktop, UseCurrentSession, _OPENTELE_ERROR
    try:
        from opentele.api import UseCurrentSession as _ucs
        from opentele.td import TDesktop as _td

        _patch_opentele_tgcryptox()
        _patch_opentele_lsk_types()
        _patch_opentele_account_api()
        TDesktop = _td
        UseCurrentSession = _ucs
        _OPENTELE_ERROR = ""
        return True, ""
    except Exception as exc:
        _OPENTELE_ERROR = str(exc)
        TDesktop = None
        UseCurrentSession = None
        return False, _OPENTELE_ERROR


def opentele_install_hint() -> str:
    return (
        "Для tdata выполните в терминале:\n\n"
        "pip install PyQt5 TgCryptoX\n"
        "pip install opentele --no-deps\n\n"
        "Или запустите install_deps.bat в папке desktop"
    )


OPENTELE_AVAILABLE, _ = check_opentele()


def normalize_phone(phone: str) -> str:
    digits = re.sub(r"\D", "", phone.strip())
    if not digits:
        raise ValueError("Укажите номер телефона")
    if phone.strip().startswith("+"):
        return "+" + digits
    if digits.startswith("8") and len(digits) == 11:
        return "+7" + digits[1:]
    if len(digits) == 10:
        return "+7" + digits
    return "+" + digits


def default_tdata_paths() -> list[Path]:
    appdata = os.environ.get("APPDATA", "")
    if not appdata:
        return []
    roots = [
        Path(appdata) / "Telegram Desktop" / "tdata",
        Path(appdata) / "AyuGram" / "tdata",
        Path(appdata) / "Aygram" / "tdata",
        Path(appdata) / "Augram" / "tdata",
        Path(appdata) / "Kotatogram" / "tdata",
        Path(appdata) / "64Gram" / "tdata",
    ]
    return [p for p in roots if p.is_dir()]


def find_tdata_folder(path: Path) -> Path:
    """Принимает путь к tdata или к папке клиента (Telegram Desktop)."""
    path = path.resolve()
    if path.name.lower() == "tdata" and path.is_dir():
        return path
    nested = path / "tdata"
    if nested.is_dir():
        return nested
    raise ValueError(
        "Не найдена папка tdata. Укажите …\\Telegram Desktop\\tdata "
        "(клиент Telegram/Augram должен быть закрыт)."
    )


async def connect_authorized(client: TelegramClient) -> Tuple[bool, str]:
    await client.connect()
    if not await client.is_user_authorized():
        return False, ""
    me = await client.get_me()
    name = (getattr(me, "first_name", None) or "").strip() or "аккаунт"
    return True, name


def _client_api_credentials(client: TelegramClient) -> Tuple[int, str]:
    api_id = int(client.api_id)
    api_hash = client.api_hash
    if isinstance(api_hash, bytes):
        api_hash = api_hash.decode("utf-8", errors="replace")
    if isinstance(api_hash, (int, float)):
        raise ValueError(
            "Неверный api_hash в клиенте (число вместо строки). "
            "Укажите api_id и api_hash с https://my.telegram.org/apps — поля не должны быть перепутаны."
        )
    api_hash = str(api_hash).strip()
    if not api_id or not api_hash:
        raise ValueError("Укажите api_id и api_hash с https://my.telegram.org/apps")
    return api_id, api_hash


async def send_phone_code(client: TelegramClient, phone: str) -> Tuple[str, str]:
    await client.connect()
    if await client.is_user_authorized():
        raise ValueError(
            "Временная сессия входа уже авторизована. Нажмите «1. Отправить код» ещё раз."
        )

    normalized = normalize_phone(str(phone))
    phone_digits = str(re.sub(r"\D", "", normalized))
    if not phone_digits:
        raise ValueError("Укажите номер телефона")

    api_id, api_hash = _client_api_credentials(client)
    client._phone = phone_digits
    client._phone_code_hash.clear()

    sent = await client(
        functions.auth.SendCodeRequest(
            phone_digits,
            api_id,
            api_hash,
            types.CodeSettings(),
        )
    )
    phone_code_hash = getattr(sent, "phone_code_hash", None)
    if isinstance(phone_code_hash, (int, float)):
        phone_code_hash = str(int(phone_code_hash))
    else:
        phone_code_hash = str(phone_code_hash or "").strip()
    if not phone_code_hash:
        raise RuntimeError("Telegram не вернул phone_code_hash — попробуйте снова")
    client._phone_code_hash[phone_digits] = phone_code_hash
    return normalized, phone_code_hash


async def sign_in_with_code(
    client: TelegramClient,
    phone: str,
    code: str,
    phone_code_hash: str,
    cloud_password: Optional[str] = None,
) -> str:
    phone_digits = str(re.sub(r"\D", "", normalize_phone(str(phone))))
    code = str(code).strip().replace(" ", "").replace("-", "")
    if not code:
        raise ValueError("Введите код из Telegram")
    if not phone_code_hash:
        raise ValueError("Сначала нажмите «1. Отправить код»")
    phone_code_hash = str(phone_code_hash).strip()

    await client.connect()
    try:
        await client.sign_in(
            phone=phone_digits,
            code=code,
            phone_code_hash=phone_code_hash,
        )
    except SessionPasswordNeededError:
        password = (cloud_password or "").strip()
        if not password:
            raise ValueError("Нужен облачный пароль (двухэтапная аутентификация)")
        await client.sign_in(password=password)

    if not await client.is_user_authorized():
        raise RuntimeError("Вход не завершён — проверьте код и повторите")

    me = await client.get_me()
    return (getattr(me, "first_name", None) or "").strip() or "аккаунт"


async def login_from_tdata(
    tdata_path: Path,
    session_path: Path,
    api_id: Optional[int] = None,
    api_hash: Optional[str] = None,
) -> TelegramClient:
    ok, err = check_opentele()
    if not ok:
        raise RuntimeError(
            f"Библиотека tdata недоступна: {err}\n\n{opentele_install_hint()}"
        )

    folder = find_tdata_folder(Path(tdata_path))
    try:
        tdesk = TDesktop(str(folder))
    except BaseException as exc:
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        message = str(exc)
        if "No account has been loaded" in message:
            raise ValueError(
                "В tdata не найден аккаунт. Закройте Telegram/Augram полностью, "
                "проверьте путь к папке tdata (не к родительской папке клиента). "
                "Если в клиенте задан локальный пароль — попробуйте вход по телефону."
            ) from exc
        if "incorrect password" in message.lower() or "Bad decrypt" in message:
            raise ValueError(
                "Не удалось расшифровать tdata (неверный пароль или повреждённые данные). "
                "Закройте клиент и повторите, либо войдите по телефону."
            ) from exc
        raise ValueError(f"Ошибка чтения tdata: {message}") from exc

    if not tdesk.isLoaded():
        raise ValueError(
            "tdata не загружена. Закройте Telegram/Augram, проверьте путь "
            "и что в клиенте выполнен вход."
        )

    session_path.parent.mkdir(parents=True, exist_ok=True)

    to_telethon_kwargs = {
        "session": str(session_path),
        "flag": UseCurrentSession,
    }
    try:
        from opentele.api import API

        if api_id and api_hash:
            api = API.TelegramDesktop.Generate(
                system="windows",
                unique_id=f"{api_id}_{session_path.name}",
            )
        else:
            api = API.TelegramDesktop.Generate(
                system="windows",
                unique_id=session_path.name,
            )
        to_telethon_kwargs["api"] = api
    except Exception:
        pass

    client = await tdesk.ToTelethon(**to_telethon_kwargs)
    await client.connect()
    if not await client.is_user_authorized():
        try:
            await client.disconnect()
        except Exception:
            pass
        raise RuntimeError("Сессия из tdata не авторизована")
    return client
