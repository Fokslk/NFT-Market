from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Dict, List, Optional

from telethon import TelegramClient
from telethon.errors import FloodWaitError, RPCError
from telethon.tl import functions, types

from gift_media import gift_has_signature, gift_signature_label, gift_signature_text


def format_stars(value: int) -> str:
    """1250 -> '1 250' (без запятых, как в клиенте Telegram)."""
    return f"{int(value):,}".replace(",", " ")


@dataclass
class MarketEntry:
    gift: Any
    price_stars: int
    collection_title: str
    gift_type_id: int
    row_key: str

    def title(self) -> str:
        name = getattr(self.gift, "title", None) or self.collection_title or "Gift"
        num = getattr(self.gift, "num", 0) or 0
        if num:
            return f"{name} #{num}"
        return str(name)

    def slug(self) -> str:
        return getattr(self.gift, "slug", "") or ""

    def has_signature(self) -> bool:
        return gift_has_signature(self.gift)

    def signature_text(self) -> str:
        return gift_signature_text(self.gift)

    def signature_label(self) -> str:
        return gift_signature_label(self.gift)

    def attributes_text(self) -> str:
        return format_attributes(self.gift)

    def collection_line(self) -> str:
        num = getattr(self.gift, "num", 0) or 0
        suffix = f" · #{num}" if num else ""
        return f"{self.collection_title}{suffix}"

    def description(self) -> str:
        lines = [
            f"★ {format_stars(self.price_stars)} Stars",
            f"Коллекция: {self.collection_title}",
        ]
        attrs = self.attributes_text()
        if attrs:
            lines.append(attrs)
        issued = getattr(self.gift, "availability_issued", 0) or 0
        total = getattr(self.gift, "availability_total", 0) or 0
        if issued and total:
            lines.append(f"Выпущено: {issued} / {total}")
        slug = self.slug()
        if slug:
            lines.append(f"Slug: {slug}")
        return "\n".join(lines)


def format_attributes(gift) -> str:
    attrs = getattr(gift, "attributes", None) or []
    wanted = (
        "StarGiftAttributeModel",
        "StarGiftAttributePattern",
        "StarGiftAttributeBackdrop",
    )
    parts: List[str] = []
    for item in attrs:
        if type(item).__name__ not in wanted:
            continue
        name = getattr(item, "name", None)
        if name:
            parts.append(str(name))
    if not parts:
        for item in attrs:
            name = getattr(item, "name", None)
            if name:
                parts.append(str(name))
    seen = set()
    unique: List[str] = []
    for part in parts:
        if part not in seen:
            seen.add(part)
            unique.append(part)
    return " · ".join(unique)


def has_resale(base_gift) -> bool:
    return int(getattr(base_gift, "availability_resale", 0) or 0) > 0


def resale_count(base_gift) -> int:
    return int(getattr(base_gift, "availability_resale", 0) or 0)


def is_unique_gift(gift) -> bool:
    return "Unique" in type(gift).__name__ or bool(getattr(gift, "slug", None))


def stars_price(gift) -> Optional[int]:
    amounts = getattr(gift, "resell_amount", None) or []
    best: Optional[int] = None
    for item in amounts:
        amount = int(getattr(item, "amount", 0) or 0)
        if amount <= 0:
            continue
        if best is None or amount < best:
            best = amount
    if best is not None:
        return best
    for field in ("resell_min_stars", "resell_stars", "stars"):
        value = getattr(gift, field, 0) or 0
        if value:
            return int(value)
    return None


def make_row_key(gift, gift_type_id: int) -> str:
    slug = getattr(gift, "slug", None) or ""
    if slug:
        return slug
    num = getattr(gift, "num", 0) or 0
    gift_id = getattr(gift, "id", 0) or 0
    return f"t{gift_type_id}_n{num}_g{gift_id}"


def parse_resale_response(
    base, title: str, resale: types.payments.ResaleStarGifts
) -> List[MarketEntry]:
    found: List[MarketEntry] = []
    type_id = int(base.id)
    for gift in resale.gifts or []:
        if getattr(gift, "resale_ton_only", False):
            continue
        price = stars_price(gift)
        if price is None or price <= 0:
            continue
        if not is_unique_gift(gift):
            continue
        row_key = make_row_key(gift, type_id)
        found.append(MarketEntry(gift, int(price), str(title), type_id, row_key))
    return found


async def fetch_resale(
    client: TelegramClient,
    gift_type_id: int,
    limit: int,
    stars_only: bool = True,
) -> Optional[types.payments.ResaleStarGifts]:
    try:
        return await client(
            functions.payments.GetResaleStarGiftsRequest(
                gift_id=gift_type_id,
                offset="",
                limit=limit,
                sort_by_price=True,
                stars_only=stars_only,
            )
        )
    except FloodWaitError:
        raise
    except RPCError:
        if stars_only:
            return await client(
                functions.payments.GetResaleStarGiftsRequest(
                    gift_id=gift_type_id,
                    offset="",
                    limit=limit,
                    sort_by_price=True,
                    stars_only=False,
                )
            )
        raise


class MarketScanner:
    def __init__(
        self,
        client: TelegramClient,
        settings: Dict[str, Any],
        on_status: Optional[Callable[[str], None]] = None,
        on_entries: Optional[Callable[[List[MarketEntry]], None]] = None,
        on_entries_async: Optional[
            Callable[[List[MarketEntry]], Awaitable[None]]
        ] = None,
        on_progress: Optional[Callable[[int, int, int], None]] = None,
    ):
        self.client = client
        self.settings = settings
        self.on_status = on_status
        self.on_entries = on_entries
        self.on_entries_async = on_entries_async
        self.on_progress = on_progress
        self._entries_map: Dict[str, MarketEntry] = {}
        self._cancelled = False
        self._scan_loop: Optional[asyncio.AbstractEventLoop] = None
        self._active_tasks: List[asyncio.Task] = []
        self._catalog_hash = 0
        self._catalog_gifts: Optional[List[Any]] = None
        self._last_error = ""
        self._errors = 0

    def cancel(self) -> None:
        self._cancelled = True
        loop = self._scan_loop
        tasks = list(self._active_tasks)
        if not loop or loop.is_closed() or not tasks:
            return

        def _cancel_tasks() -> None:
            for task in tasks:
                if not task.done():
                    task.cancel()

        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None

        if running is loop:
            _cancel_tasks()
        else:
            loop.call_soon_threadsafe(_cancel_tasks)

    def _status(self, text: str) -> None:
        if self.on_status:
            self.on_status(text)

    def _progress(self, done: int, total: int, found: int) -> None:
        if self.on_progress:
            self.on_progress(done, total, found)

    async def _wait_cancellable(self, seconds: float) -> None:
        remaining = max(0.0, float(seconds))
        while remaining > 0 and not self._cancelled:
            step = min(1.0, remaining)
            await asyncio.sleep(step)
            remaining -= step

    async def _flood_guard(self, factory: Callable[[], Awaitable[Any]]) -> Any:
        while True:
            try:
                return await factory()
            except FloodWaitError as exc:
                seconds = max(1, int(getattr(exc, "seconds", 1) or 1))
                self._status(f"Telegram ограничил запросы — пауза {seconds} с")
                await self._wait_cancellable(seconds)
                if self._cancelled:
                    raise asyncio.CancelledError

    async def _emit_entries(self) -> List[MarketEntry]:
        display_count = max(1, min(200, int(self.settings.get("display_count", 30))))
        sorted_entries = sorted(self._entries_map.values(), key=lambda e: e.price_stars)
        trimmed = sorted_entries[:display_count]
        items = list(trimmed)
        if self.on_entries:
            self.on_entries(items)
        if self.on_entries_async:
            await self.on_entries_async(items)
        return trimmed

    async def _load_catalog(self) -> List[Any]:
        request_hash = self._catalog_hash if self._catalog_gifts is not None else 0
        catalog = await self._flood_guard(
            lambda: self.client(functions.payments.GetStarGiftsRequest(hash=request_hash))
        )
        if isinstance(catalog, types.payments.StarGiftsNotModified):
            if self._catalog_gifts is None:
                catalog = await self._flood_guard(
                    lambda: self.client(
                        functions.payments.GetStarGiftsRequest(hash=0)
                    )
                )
            if isinstance(catalog, types.payments.StarGiftsNotModified):
                raise RuntimeError("Telegram не вернул каталог подарков — повторите позже")
            self._catalog_hash = int(getattr(catalog, "hash", 0) or 0)
            self._catalog_gifts = list(getattr(catalog, "gifts", None) or [])
            return self._catalog_gifts

        if isinstance(catalog, types.payments.StarGifts):
            self._catalog_hash = int(getattr(catalog, "hash", 0) or 0)
            self._catalog_gifts = list(getattr(catalog, "gifts", None) or [])
            return self._catalog_gifts

        raise RuntimeError("Неизвестный ответ каталога подарков")

    async def scan(self) -> List[MarketEntry]:
        if self._cancelled:
            self._status("Сканирование остановлено")
            return []
        self._scan_loop = asyncio.get_running_loop()
        self._active_tasks = []
        self._entries_map.clear()
        self._errors = 0
        self._last_error = ""

        self._status("Получаем каталог подарков…")
        try:
            gift_types = await self._load_catalog()
        except asyncio.CancelledError:
            self._status("Сканирование остановлено")
            return []
        except Exception as exc:
            self._last_error = str(exc)
            raise

        if self._cancelled:
            self._status("Сканирование остановлено")
            return []

        gift_types = [g for g in gift_types if has_resale(g)]
        gift_types.sort(key=resale_count, reverse=True)

        max_collections = max(1, min(300, int(self.settings.get("max_collections", 50))))
        gift_types = gift_types[:max_collections]

        per_type = max(1, min(50, int(self.settings.get("per_type_limit", 2))))
        batch_size = max(2, min(24, int(self.settings.get("parallel_requests", 10))))

        total = len(gift_types)
        done = 0
        sem = asyncio.Semaphore(batch_size)
        self._progress(0, total, 0)
        if total:
            self._status(f"Сканируем коллекции: 0/{total}")

        async def process_one(base) -> None:
            nonlocal done
            if self._cancelled:
                return
            type_id = int(base.id)
            title = getattr(base, "title", None) or f"Gift {type_id}"
            try:
                async with sem:
                    if self._cancelled:
                        return
                    resale = await self._flood_guard(
                        lambda: fetch_resale(self.client, type_id, per_type, True)
                    )
                    if self._cancelled:
                        return
                    if resale is not None:
                        for entry in parse_resale_response(base, title, resale):
                            self._entries_map[entry.row_key] = entry
                        if not self._cancelled:
                            self._progress(done, total, len(self._entries_map))
                            await self._emit_entries()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._errors += 1
                self._last_error = str(exc)
            finally:
                done += 1
                if not self._cancelled:
                    self._progress(done, total, len(self._entries_map))
                    self._status(f"Сканируем коллекции: {done}/{total}")

        tasks = [asyncio.create_task(process_one(base)) for base in gift_types]
        self._active_tasks = tasks
        try:
            await asyncio.gather(*tasks, return_exceptions=True)
        finally:
            self._active_tasks = []

        if self._cancelled:
            self._status(f"Сканирование остановлено: {len(self._entries_map)} лотов")
            return await self._emit_entries()

        if self._errors == total and total > 0 and not self._entries_map:
            raise RuntimeError(
                f"Не удалось получить лоты: {self._last_error or 'неизвестная ошибка'}"
            )

        suffix = f", ошибок: {self._errors}" if self._errors else ""
        self._status(f"Готово: {len(self._entries_map)} лотов{suffix}")
        return await self._emit_entries()
