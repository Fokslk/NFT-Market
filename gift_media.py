from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Optional

from telethon import TelegramClient

from config import APP_DIR

CACHE_DIR = APP_DIR / "thumbs"
THUMB_SIZE = 84


def get_gift_document(gift: Any):
    attrs = getattr(gift, "attributes", None) or []
    for item in attrs:
        doc = getattr(item, "document", None)
        if doc is not None:
            return doc
    return getattr(gift, "sticker", None)


def gift_has_signature(gift: Any) -> bool:
    return bool(gift_signature_text(gift))


def gift_signature_text(gift: Any) -> str:
    attrs = getattr(gift, "attributes", None) or []
    for item in attrs:
        if type(item).__name__ != "StarGiftAttributeOriginalDetails":
            continue
        message = getattr(item, "message", None)
        if message is None:
            continue
        text = getattr(message, "text", None)
        if text is None and isinstance(message, str):
            text = message
        text = (text or "").strip()
        if text:
            return text
    return ""


def gift_signature_label(gift: Any) -> str:
    if gift_has_signature(gift):
        preview = gift_signature_text(gift)
        if len(preview) > 48:
            preview = preview[:45] + "…"
        return f"Подпись: {preview}"
    return "Без подписи"


def _thumb_cache_path(gift: Any) -> Path:
    slug = getattr(gift, "slug", None) or ""
    gift_id = getattr(gift, "id", 0) or 0
    key = slug if slug else f"id{gift_id}"
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in str(key))
    return CACHE_DIR / f"{safe}.jpg"


async def download_gift_thumbnail(
    client: TelegramClient,
    gift: Any,
) -> Optional[Path]:
    doc = get_gift_document(gift)
    if doc is None:
        return None

    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    target = _thumb_cache_path(gift)
    if target.exists() and target.stat().st_size > 0:
        return target

    # A thumbnail request is only an optimisation: sticker documents and some
    # document types reject `thumb`, so always fall back to the full file.
    data = None
    try:
        data = await client.download_media(doc, file=bytes, thumb=-1)
    except Exception:
        data = None
    if not data:
        try:
            data = await client.download_media(doc, file=bytes)
        except Exception:
            return None
    if not data:
        return None

    tmp = target.with_name(f"{target.name}.{os.getpid()}.tmp")
    try:
        tmp.write_bytes(data)
        os.replace(tmp, target)
    except OSError:
        try:
            tmp.unlink()
        except OSError:
            pass
        return None
    return target


def path_to_ctk_image(path: Path, size: int = THUMB_SIZE):
    try:
        from PIL import Image

        img = Image.open(path).convert("RGBA")
        img.thumbnail((size, size), Image.Resampling.LANCZOS)
        import customtkinter as ctk

        return ctk.CTkImage(light_image=img, dark_image=img, size=(size, size))
    except Exception:
        return None
