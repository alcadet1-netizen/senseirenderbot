"""Deliver a completed upgrade receipt. Never invokes the economy service."""

import asyncio
import logging
import time

from aiogram.exceptions import TelegramBadRequest
from aiogram.types import BufferedInputFile, FSInputFile, Message

from src.services.media_file_cache import (
    delete_file_id,
    extract_animation_file_id,
    extract_photo_file_id,
    get_file_id,
    store_file_id,
)
from src.widgets.katana import KatanaUpgrade, to_upgrade_gif, to_upgrade_png
from src.widgets.limits import RENDER_SLOTS

logger = logging.getLogger(__name__)


async def render_receipt(renderer, receipt):
    # Bound queue time, not the thread itself: releasing a slot while its thread
    # still renders would defeat the CPU concurrency bound.
    await asyncio.wait_for(RENDER_SLOTS.acquire(), timeout=2.0)
    task = asyncio.create_task(asyncio.to_thread(renderer, receipt))
    # Release on actual completion, including when the request is cancelled.
    task.add_done_callback(lambda _: RENDER_SLOTS.release())
    return await asyncio.shield(task)


async def send_katana_upgrade(
    message: Message, owner: int, name: str, result: dict, *, animate: bool, container=None
):
    receipt = KatanaUpgrade.from_result(name, result)
    card = receipt.as_card()
    caption = (
        f"{receipt.name} · {receipt.status}\n"
        f"{receipt.before:.2f} → {receipt.after:.2f} см ({receipt.delta:+.2f} см) · {receipt.cost:,.0f} монет"
    )
    text_receipt = caption + f"\n{dict(card.rows)['Клинок']} · Ранг {dict(card.rows)['Ранг']}"
    if animate:
        try:
            # The bundled GIF is static per (model, outcome) — the player's
            # numbers live only in the caption — so its file_id is cacheable.
            # The rendered PNG below embeds the numbers and stays uncached.
            from src.widgets.katana_models import model_index

            receipt_key = (
                f"katana:receipt:{model_index(receipt.after)}:"
                f"{'ok' if receipt.success else 'fail'}"
            )
            cached_id = await get_file_id(container, receipt_key, 'animation')
            if cached_id:
                try:
                    await message.answer_animation(
                        cached_id, caption=caption, parse_mode=None)
                    return
                except TelegramBadRequest:
                    logger.warning(
                        'Cached katana receipt rejected; re-uploading key=%s', receipt_key)
                    await delete_file_id(container, receipt_key)
            started = time.monotonic()
            # A bundled file needs no render slot: the notification must never
            # queue behind other widgets' Pillow work the way /mykatana does not.
            payload = await asyncio.wait_for(asyncio.to_thread(to_upgrade_gif, receipt), timeout=5.0)
            logger.info("Katana GIF served source=bundled seconds=%.3f bytes=%s", time.monotonic()-started, len(payload))
            sent = await message.answer_animation(
                BufferedInputFile(payload, filename="sensei-katana-upgrade.gif"),
                caption=caption,
                parse_mode=None,
            )
            await store_file_id(
                container, receipt_key, 'animation', extract_animation_file_id(sent))
            return
        except (TelegramBadRequest, OSError, ValueError, TimeoutError):
            logger.warning("Katana animation unavailable; falling back to PNG", exc_info=True)
    try:
        payload = await asyncio.wait_for(render_receipt(to_upgrade_png, receipt), timeout=10)
        await message.answer_photo(
            BufferedInputFile(payload, filename="sensei-katana-upgrade.png"),
            caption=caption,
            parse_mode=None,
        )
    except (TelegramBadRequest, OSError, ValueError, TimeoutError):
        logger.warning("Katana image unavailable; falling back to text", exc_info=True)
        await message.answer(text_receipt, parse_mode=None)


async def send_current_katana(message: Message, length: float, *, animate: bool = True, position=None, owner_name=None, container=None):
    from src.widgets.katana_models import model_caption, model_index, model_preview_path, model_animation_path
    caption = model_caption(length)
    if owner_name:
        # Plain-text caption; bound names and prevent injected extra lines.
        name = " ".join(str(owner_name).split())[:80]
        caption = f"🥋 {name}\n{caption}"
    if position is not None:
        caption += f"\n🏆 /topkatana: №{position['rank']} из {position['total']} владельцев катан"
    else:
        caption += "\n🏆 Место в /topkatana сейчас недоступно"
    index = model_index(length)
    # Showcase files are static per model; only the caption is personal.
    animation_key = f'katana:showcase:anim:{index}'
    photo_key = f'katana:showcase:photo:{index}'
    if animate:
        cached_id = await get_file_id(container, animation_key, 'animation')
        if cached_id:
            try:
                await message.answer_animation(
                    cached_id, caption=caption, parse_mode=None)
                return
            except TelegramBadRequest:
                logger.warning(
                    'Cached katana showcase rejected; re-uploading index=%s', index)
                await delete_file_id(container, animation_key)
        try:
            sent = await message.answer_animation(
                FSInputFile(model_animation_path(index)), caption=caption, parse_mode=None,
                width=960, height=640,
            )
            await store_file_id(
                container, animation_key, 'animation', extract_animation_file_id(sent))
            return
        except TelegramBadRequest:
            logger.warning("Katana showcase rejected; falling back to static card")
    cached_photo = await get_file_id(container, photo_key, 'photo')
    if cached_photo:
        try:
            await message.answer_photo(
                cached_photo, caption=caption, parse_mode=None)
            return
        except TelegramBadRequest:
            logger.warning(
                'Cached katana preview rejected; re-uploading index=%s', index)
            await delete_file_id(container, photo_key)
    try:
        sent = await message.answer_photo(
            FSInputFile(model_preview_path(index)), caption=caption, parse_mode=None,
        )
        await store_file_id(
            container, photo_key, 'photo', extract_photo_file_id(sent))
    except TelegramBadRequest:
        await message.answer(caption, parse_mode=None)
