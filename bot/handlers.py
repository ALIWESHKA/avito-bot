import asyncio
import uuid
import logging

from aiogram import Router, Bot
from aiogram.types import Message, CallbackQuery
from aiogram.filters import Command
from aiogram.utils.keyboard import InlineKeyboardBuilder
from aiogram.exceptions import TelegramBadRequest

from bot.config import config
import time

from bot.storage import (
    Subscription, add_subscription, get_user_subscriptions,
    get_subscriptions, deactivate_by_id, update_last_ids,
    subscription_exists, update_interval,
)
from bot.parser import AvitoParser, is_avito_search_url, normalize_url


logger = logging.getLogger(__name__)
router = Router()
parser = AvitoParser(proxy=config.PROXY_URL)

pending_urls: dict[str, dict] = {}
_url_throttle: dict[int, float] = {}
_bot_start: float = time.time()


def format_item(item: dict) -> str:
    return (
        f"<b>{item['title']}</b>\n"
        f"💰 {item['price']}\n"
        f"📍 {item.get('address', '')}\n"
        f"🔗 <a href='{item['url']}'>Открыть на Avito</a>"
    )


@router.message(Command("start"))
async def cmd_start(message: Message):
    await message.answer(
        "👋 <b>Avito Monitor Bot</b>\n\n"
        "Я отслеживаю новые объявления на Avito по вашей ссылке поиска.\n\n"
        "<b>Как работает:</b>\n"
        "1. Откройте Avito, настройте фильтры\n"
        "2. Скопируйте URL из адресной строки\n"
        "3. Отправьте ссылку сюда\n"
        "4. Выберите интервал проверки\n\n"
        "<b>⚠️ Важно:</b>\n"
        "Минимальный интервал — 30с (Avito блокирует частые запросы)",
        parse_mode="HTML"
    )


@router.message(Command("help"))
async def cmd_help(message: Message):
    await message.answer(
        "ℹ️ <b>Команды:</b>\n"
        "/start — Начать\n"
        "/help — Помощь\n"
        "/list — Мои подписки\n"
        "/edit — Изменить интервал\n"
        "/stop — Остановить подписку\n\n"
        "Отправьте ссылку на поиск Avito, чтобы добавить подписку.",
        parse_mode="HTML"
    )


@router.message(Command("list"))
async def cmd_list(message: Message):
    subs = await get_user_subscriptions(message.from_user.id)
    if not subs:
        await message.answer("У вас нет активных подписок.")
        return

    kb = InlineKeyboardBuilder()
    for sub in subs:
        short = sub.url[:35] + "..." if len(sub.url) > 35 else sub.url
        kb.button(text=f"⏱{sub.interval}c {short}", callback_data=f"info|{sub.db_id}")
    kb.adjust(1)
    await message.answer(
        f"📋 <b>Подписки ({len(subs)}):</b>",
        reply_markup=kb.as_markup(),
        parse_mode="HTML"
    )


@router.message(Command("stop"))
async def cmd_stop(message: Message):
    subs = await get_user_subscriptions(message.from_user.id)
    if not subs:
        await message.answer("Нет активных подписок.")
        return

    kb = InlineKeyboardBuilder()
    for sub in subs:
        short = sub.url[:30] + "..." if len(sub.url) > 30 else sub.url
        kb.button(text=f"❌ {short}", callback_data=f"stop|{sub.db_id}")
    kb.adjust(1)
    await message.answer(
        "Выберите подписку для остановки:",
        reply_markup=kb.as_markup()
    )


@router.message(Command("admin"))
async def cmd_admin(message: Message):
    if message.from_user.id != config.ADMIN_ID:
        return
    all_subs = await get_subscriptions(active_only=False)
    active_subs = [s for s in all_subs if s.active]
    users = set(s.user_id for s in all_subs)
    uptime = int(time.time() - _bot_start)
    hours, rem = divmod(uptime, 3600)
    minutes, seconds = divmod(rem, 60)
    await message.answer(
        "<b>Статистика</b>\n\n"
        f"👥 Пользователей: {len(users)}\n"
        f"📋 Всего подписок: {len(all_subs)}\n"
        f"✅ Активных: {len(active_subs)}\n"
        f"⏱ Аптайм: {hours}ч {minutes}м {seconds}с",
        parse_mode="HTML"
    )


@router.message(Command("edit"))
async def cmd_edit(message: Message):
    subs = await get_user_subscriptions(message.from_user.id)
    if not subs:
        await message.answer("У вас нет активных подписок.")
        return
    kb = InlineKeyboardBuilder()
    for sub in subs:
        short = sub.url[:30] + "..." if len(sub.url) > 30 else sub.url
        kb.button(text=f"⏱ {sub.interval}c {short}", callback_data=f"edit|{sub.db_id}")
    kb.adjust(1)
    await message.answer(
        "Выберите подписку для изменения интервала:",
        reply_markup=kb.as_markup()
    )


@router.callback_query(lambda c: c.data.startswith("edit|"))
async def cb_edit(callback: CallbackQuery):
    sub_id = int(callback.data.split("|", 1)[1])
    kb = InlineKeyboardBuilder()
    kb.button(text="🚀 30 сек", callback_data=f"edit_int|{sub_id}|30")
    kb.button(text="⏱ 60 сек", callback_data=f"edit_int|{sub_id}|60")
    kb.button(text="🐢 5 мин", callback_data=f"edit_int|{sub_id}|300")
    kb.button(text="◀️ Назад", callback_data=f"list")
    kb.adjust(1)
    await callback.message.edit_text(
        "Выберите новый интервал:",
        reply_markup=kb.as_markup()
    )
    await callback.answer()


@router.callback_query(lambda c: c.data.startswith("edit_int|"))
async def cb_edit_interval(callback: CallbackQuery):
    _, sub_id_str, interval_str = callback.data.split("|")
    await update_interval(int(sub_id_str), int(interval_str))
    try:
        await callback.message.edit_text(f"✅ Интервал изменён на {interval_str} сек.")
    except TelegramBadRequest:
        pass
    await callback.answer("Готово!")


@router.callback_query(lambda c: c.data == "list")
async def cb_back_to_list(callback: CallbackQuery):
    subs = await get_user_subscriptions(callback.from_user.id)
    if not subs:
        await callback.message.edit_text("Нет активных подписок.")
        return
    kb = InlineKeyboardBuilder()
    for sub in subs:
        short = sub.url[:30] + "..." if len(sub.url) > 30 else sub.url
        kb.button(text=f"⏱ {sub.interval}c {short}", callback_data=f"edit|{sub.db_id}")
    kb.adjust(1)
    await callback.message.edit_text(
        "Выберите подписку для изменения интервала:",
        reply_markup=kb.as_markup()
    )
    await callback.answer()


@router.message()
async def handle_text(message: Message):
    if not message.text or message.text.startswith("/"):
        return

    now_t = time.time()
    last = _url_throttle.get(message.from_user.id, 0)
    if now_t - last < 3:
        return
    _url_throttle[message.from_user.id] = now_t

    try:
        text = message.text.strip()
        url = normalize_url(text)

        if not is_avito_search_url(url):
            await message.answer(
                "❌ Это не ссылка Avito.\n\n"
                "Откройте Avito, настройте поиск и скопируйте URL из адресной строки.\n"
                "Пример: <code>https://www.avito.ru/moskva/kvartiry</code>",
                parse_mode="HTML"
            )
            return

        exists = await subscription_exists(message.from_user.id, url)
        if exists:
            await message.answer("⚠️ Эта ссылка уже отслеживается.")
            return

        key = uuid.uuid4().hex[:8]
        pending_urls[key] = {
            "url": url,
            "user_id": message.from_user.id,
            "chat_id": message.chat.id,
            "created_at": time.time(),
        }

        kb = InlineKeyboardBuilder()
        kb.button(text="🚀 30 сек", callback_data=f"i|{key}|30")
        kb.button(text="⏱ 60 сек", callback_data=f"i|{key}|60")
        kb.button(text="🐢 5 мин", callback_data=f"i|{key}|300")
        kb.adjust(1)

        await message.answer(
            "✅ Ссылка принята! Выберите интервал:",
            reply_markup=kb.as_markup()
        )

        _clean_stale_pending()
    except Exception as e:
        logger.exception("handle_text error")
        await message.answer(f"❌ Ошибка: {e}")


def _clean_stale_pending():
    now = time.time()
    stale = [k for k, v in pending_urls.items() if now - v.get("created_at", 0) > 300]
    for k in stale:
        del pending_urls[k]


@router.callback_query(lambda c: c.data.startswith("i|"))
async def cb_interval(callback: CallbackQuery):
    _, key, interval_str = callback.data.split("|")

    data = pending_urls.pop(key, None)
    if not data:
        await callback.answer("Ссылка устарела, отправьте заново.", show_alert=True)
        return

    sub = Subscription(
        user_id=callback.from_user.id,
        chat_id=callback.message.chat.id,
        url=data["url"],
        interval=int(interval_str),
    )
    await add_subscription(sub)

    try:
        await callback.message.edit_text(
            f"✅ Подписка создана!\n"
            f"⏱ Интервал: {interval_str} сек\n\n"
            f"Новые объявления будут приходить в этот чат."
        )
    except TelegramBadRequest:
        pass
    await callback.answer("Готово!")


@router.callback_query(lambda c: c.data.startswith("stop|"))
async def cb_stop(callback: CallbackQuery):
    db_id = int(callback.data.split("|", 1)[1])
    await deactivate_by_id(db_id)
    try:
        await callback.message.edit_text("✅ Подписка остановлена.")
    except TelegramBadRequest:
        pass
    await callback.answer()


@router.callback_query(lambda c: c.data.startswith("info|"))
async def cb_info(callback: CallbackQuery):
    db_id = int(callback.data.split("|", 1)[1])
    subs = await get_user_subscriptions(callback.from_user.id)
    sub = next((s for s in subs if s.db_id == db_id), None)
    if not sub:
        await callback.answer("Не найдена")
        return

    text = (
        f"📋 <b>Подписка</b>\n"
        f"⏱ {sub.interval} сек\n"
        f"📊 Найдено: {len(sub.last_ids)}\n"
        f"🔗 {sub.url[:50]}..."
    )
    kb = InlineKeyboardBuilder()
    kb.button(text="❌ Остановить", callback_data=f"stop|{sub.db_id}")
    await callback.message.edit_text(
        text,
        reply_markup=kb.as_markup(),
        parse_mode="HTML"
    )
    await callback.answer()


async def monitor_loop(bot: Bot):
    logger.info("Monitor loop started")
    last_check: dict[int, float] = {}
    errors: dict[int, int] = {}
    notified: set[int] = set()

    while True:
        try:
            subs = await get_subscriptions(active_only=True)
            now = asyncio.get_event_loop().time()

            for sub in subs:
                last = last_check.get(sub.db_id, 0)
                if now - last < sub.interval:
                    continue

                try:
                    items = await parser.parse_listings(sub.url)
                    last_check[sub.db_id] = now
                    errors[sub.db_id] = 0
                    notified.discard(sub.db_id)

                    if not items:
                        continue

                    new_ids = [x["id"] for x in items]

                    if not sub.last_ids:
                        await update_last_ids(sub.user_id, sub.url, new_ids)
                        continue

                    known = set(sub.last_ids)
                    fresh = [x for x in items if x["id"] not in known]

                    if not fresh:
                        continue

                    for item in fresh:
                        try:
                            msg = format_item(item)
                            img = item.get("image", "")
                            if img and img.startswith("http"):
                                try:
                                    await bot.send_photo(
                                        sub.chat_id, img,
                                        caption=msg,
                                        parse_mode="HTML"
                                    )
                                except Exception:
                                    await bot.send_message(
                                        sub.chat_id, msg,
                                        parse_mode="HTML",
                                        disable_web_page_preview=False
                                    )
                            else:
                                await bot.send_message(
                                    sub.chat_id, msg,
                                    parse_mode="HTML",
                                    disable_web_page_preview=False
                                )
                        except Exception as e:
                            logger.warning(f"Send failed: {e}")

                    await update_last_ids(sub.user_id, sub.url, new_ids)

                except Exception as e:
                    logger.warning(f"Parse error #{errors.get(sub.db_id, 0) + 1}: {e}")
                    err_count = errors.get(sub.db_id, 0) + 1
                    errors[sub.db_id] = err_count
                    if err_count >= 5 and sub.db_id not in notified and config.ADMIN_ID:
                        notified.add(sub.db_id)
                        try:
                            short_url = sub.url[:40] + "..." if len(sub.url) > 40 else sub.url
                            await bot.send_message(
                                config.ADMIN_ID,
                                f"⚠️ <b>5 ошибок подряд</b>\n"
                                f"Подписка #{sub.db_id}\n"
                                f"{short_url}",
                                parse_mode="HTML"
                            )
                        except Exception:
                            pass

            await asyncio.sleep(1)
        except Exception as e:
            logger.error(f"Monitor error: {e}")
            await asyncio.sleep(5)
