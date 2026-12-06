from __future__ import annotations

from telethon import TelegramClient
from telethon.errors import FloodWaitError, RPCError
from telethon.tl import functions, types

from market_scanner import MarketEntry, format_stars


async def buy_resale_gift(client: TelegramClient, entry: MarketEntry) -> str:
    slug = entry.slug()
    if not slug:
        raise ValueError("У лота нет slug — покупка невозможна")

    to_id = await client.get_input_entity("me")
    invoice = types.InputInvoiceStarGiftResale(slug=slug, to_id=to_id, ton=False)

    form = await client(functions.payments.GetPaymentFormRequest(invoice=invoice))
    form_id = getattr(form, "form_id", None)
    if not form_id:
        raise RuntimeError("Telegram не вернул форму оплаты")

    result = await client(
        functions.payments.SendStarsFormRequest(form_id=form_id, invoice=invoice)
    )

    if isinstance(result, types.payments.PaymentVerificationNeeded):
        raise RuntimeError(
            "Нужна дополнительная проверка оплаты в Telegram — "
            "завершите покупку в официальном клиенте."
        )

    return f"Куплено: {entry.title()} за ★ {format_stars(entry.price_stars)}"


def format_purchase_error(exc: BaseException) -> str:
    if isinstance(exc, FloodWaitError):
        seconds = max(1, int(getattr(exc, "seconds", 1) or 1))
        return f"Telegram ограничил действия — подождите {seconds} с и повторите."
    if isinstance(exc, RPCError):
        code = getattr(exc, "message", None) or str(exc)
        mapping = {
            "STARGIFT_USAGE_LIMITED": "Подарок уже продан или недоступен.",
            "STARGIFT_USER_USAGE_LIMITED": "Достигнут лимит покупок этого типа на аккаунт.",
            "STARGIFT_NOT_FOUND": "Подарок не найден — возможно, его уже купили.",
            "STARGIFT_OWNER_INVALID": "Подарок принадлежит другому пользователю.",
            "STARS_FORM_AMOUNT_MISMATCH": "Цена изменилась — обновите список и попробуйте снова.",
            "FORM_EXPIRED": "Форма оплаты устарела — повторите покупку.",
            "BALANCE_TOO_LOW": "Недостаточно Stars на балансе.",
            "PEER_ID_INVALID": "Не удалось определить получателя (аккаунт).",
        }
        for key, text in mapping.items():
            if key in str(code).upper():
                return text
        return f"Ошибка Telegram: {code}"
    return str(exc) or "Неизвестная ошибка покупки"
