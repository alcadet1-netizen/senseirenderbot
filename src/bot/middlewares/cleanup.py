import logging
import time
from typing import Any, Awaitable, Callable, Dict

from aiogram import BaseMiddleware
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import Message
from src.bot.middlewares.comment_campaign import campaign_message_deleted

logger = logging.getLogger(__name__)

TEXT_TRIGGERS = frozenset({"ежа", "фарм", "фармить", "фарма", "ферма", "ап катана", "\\upkatana"})


class CommandCleanupMiddleware(BaseMiddleware):
    """Middleware для удаления сообщений с командами."""

    async def __call__(
        self,
        handler: Callable[[Message, Dict[str, Any]], Awaitable[Any]],
        event: Message,
        data: Dict[str, Any]
    ) -> Any:
        start = time.time()
        logger.info(f"[CLEANUP] Start processing message from user {event.from_user.id if event.from_user else 'Unknown'}")
        # Выполняем хендлер
        result = await handler(event, data)

        # Delete only the user's invocation, never the bot's result. Exact
        # aliases must not match ordinary conversation.
        if (isinstance(event, Message) and event.text
                and (event.text.startswith('/') or (
                    event.from_user and not event.from_user.is_bot
                    and event.text.lower() in TEXT_TRIGGERS))):
            logger.debug("[CLEANUP] Attempting to delete command message")
            try:
                await event.delete()
                await campaign_message_deleted(data.get("container"), event.chat.id, event.message_id)
                logger.info(f"[CLEANUP] Deleted command message")
            except TelegramBadRequest as e:
                # The invocation already vanished while the handler ran (the
                # user deleted it, auto-delete, etc.) — the goal is achieved.
                if 'message to delete not found' in e.message.casefold():
                    logger.debug("[CLEANUP] Command message already deleted")
                else:
                    logger.error(f"[CLEANUP] Failed to delete command message: {e}")
            except Exception as e:
                logger.error(f"[CLEANUP] Failed to delete command message: {e}")

        duration_ms = (time.time() - start) * 1000
        logger.info(f"[CLEANUP] Finished processing message in {duration_ms:.2f} ms")
        return result
