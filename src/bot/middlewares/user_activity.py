"""
📊 Middleware для отслеживания активности пользователей.
Модуль предоставляет production-ready middleware для:
- Отслеживания и награждения активности
- Уведомлений о достижениях и уровнях
- Rate limiting и защиты от спама
- Сбора метрик и observability

Author: Your Team
Version: 2.0.0
"""
from __future__ import annotations

import asyncio
import logging
import random
import time
from abc import ABC, abstractmethod
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from enum import Enum, auto
from typing import (
    Any,
    Awaitable,
    Callable,
    Dict,
    Final,
    List,
    Optional,
    Protocol,
    TypeAlias,
    TypedDict,
    Union,
)

from aiogram import BaseMiddleware, Bot
from aiogram.types import Message, User, CallbackQuery

from src.core.constants import RANDOM_MESSAGE_CHANCE, THROTTLE_RATE_LIMIT_MESSAGES
from src.core.stage_metrics import stage_metrics
from src.core.telegram_outgoing import send_with_backoff
from src.core import i18n
from src.core.container import Container
from src.core.visuals import Visuals
from src.services.throttle_service import ThrottleService
from src.texts.donate_prompts import get_random_donate_phrase

#
#                                 CONFIGURATION
#
logger: Final[logging.Logger] = logging.getLogger(__name__)

@contextmanager
def _timed_activity_stage(stage: str):
    """Record stage latency (p50/p95/p99 via /health/stages) and log slow stages."""
    started = time.monotonic()
    try:
        yield
    finally:
        elapsed = time.monotonic() - started
        stage_metrics.record(stage, elapsed)
        if elapsed >= 1.0:
            logger.warning("[USER_ACTIVITY] Slow stage=%s duration_ms=%.0f", stage, elapsed * 1000)


# Type aliases
HandlerType: TypeAlias = Callable[[Union[Message, CallbackQuery], Dict[str, Any]], Awaitable[Any]]
MiddlewareData: TypeAlias = Dict[str, Any]


@dataclass(frozen=True, slots=True)
class ActivityConfig:
    """
    Конфигурация middleware активности.

    Attributes:
        throttle_seconds: Интервал между начислением наград (в секундах)
        random_phrase_chance: Вероятность отправки случайной фразы (0.0-1.0)
        notification_cooldown: Cooldown между уведомлениями одного типа
        max_notifications_per_message: Максимум уведомлений на одно сообщение
        enable_achievements: Включить проверку достижений
        enable_level_notifications: Включить уведомления о level up
        enable_ticket_notifications: Включить уведомления о билетах
        enable_random_phrases: Включить случайные фразы
        background_processing: Обрабатывать уведомления в фоне
    """
    throttle_seconds: int = THROTTLE_RATE_LIMIT_MESSAGES
    random_phrase_chance: float = RANDOM_MESSAGE_CHANCE
    notification_cooldown: int = 60
    max_notifications_per_message: int = 3
    enable_achievements: bool = True
    enable_level_notifications: bool = True
    enable_ticket_notifications: bool = True
    enable_random_phrases: bool = True
    background_processing: bool = True


#
#                                 DATA MODELS
#

class NotificationType(Enum):
    """Типы уведомлений."""
    STARTER_KIT = auto()
    ONBOARDING = auto()
    LEVEL_UP = auto()
    ACHIEVEMENT = auto()
    TICKET = auto()
    RANDOM_PHRASE = auto()


@dataclass(slots=True)
class LevelUpData:
    """Данные о повышении уровня."""
    old_level: int
    new_level: int
    level_name: str
    bonus_coins: int = 0
    bonus_xp: int = 0


@dataclass(slots=True)
class AchievementData:
    """Данные о достижении."""
    id: str
    name: str
    description: str
    xp_reward: int
    coin_reward: int
    rarity: str = "common"
    icon: str = "🏆"


@dataclass(slots=True)
class TicketData:
    """Данные о билете."""
    code: str
    event_name: Optional[str] = None


@dataclass(slots=True)
class RewardResult:
    """Результат обработки награды."""
    success: bool
    starter_coins: Optional[float] = None
    messages_count: int = 0
    new_xp: int = 0
    new_coins: int = 0
    level_up: Optional[LevelUpData] = None
    ticket: Optional[TicketData] = None
    language: Optional[str] = None
    error: Optional[str] = None


@dataclass(slots=True)
class Notification:
    """Уведомление для отправки."""
    type: NotificationType
    user: User
    chat_id: int
    text: str
    priority: int = 0  # Выше = важнее
    silent: bool = False


@dataclass
class ActivityMetrics:
    """Метрики активности для observability."""
    messages_processed: int = 0
    rewards_granted: int = 0
    rewards_throttled: int = 0
    achievements_unlocked: int = 0
    level_ups: int = 0
    notifications_sent: int = 0
    notifications_failed: int = 0
    errors: int = 0
    processing_time_ms: List[float] = field(default_factory=list)

    def record_processing_time(self, duration_ms: float) -> None:
        """Записывает время обработки (хранит последние 1000)."""
        self.processing_time_ms.append(duration_ms)
        if len(self.processing_time_ms) > 1000:
            self.processing_time_ms = self.processing_time_ms[-1000:]

    @property
    def avg_processing_time_ms(self) -> float:
        """Среднее время обработки."""
        if not self.processing_time_ms:
            return 0.0
        return sum(self.processing_time_ms) / len(self.processing_time_ms)

    def to_dict(self) -> Dict[str, Any]:
        """Конвертирует в словарь для логирования/мониторинга."""
        return {
            "messages_processed": self.messages_processed,
            "rewards_granted": self.rewards_granted,
            "rewards_throttled": self.rewards_throttled,
            "achievements_unlocked": self.achievements_unlocked,
            "level_ups": self.level_ups,
            "notifications_sent": self.notifications_sent,
            "notifications_failed": self.notifications_failed,
            "errors": self.errors,
            "avg_processing_time_ms": round(self.avg_processing_time_ms, 2),
        }


#
#                              PROTOCOLS & INTERFACES
#

class NotificationFormatter(Protocol):
    """Протокол для форматтеров уведомлений."""

    def format(self, notification: Notification) -> str:
        """Форматирует уведомление в текст."""
        ...


class NotificationSender(Protocol):
    """Протокол для отправителей уведомлений."""

    async def send(self, bot: Bot, notification: Notification) -> bool:
        """Отправляет уведомление. Возвращает успех."""
        ...


class RewardProcessor(Protocol):
    """Протокол для обработчиков наград."""

    async def process(
        self,
        user_id: int,
        username: Optional[str],
        first_name: str,
        last_name: Optional[str],
        apply_rewards: bool,
        chat_id: Optional[int] = None,
    ) -> RewardResult:
        """Обрабатывает награду за сообщение."""
        ...


#
#                              NOTIFICATION SYSTEM
#

class MessageBuilder:
    """
    Builder для создания форматированных сообщений.

    Использует Fluent Interface для удобного построения сообщений.

    Example:
        >>> msg = (MessageBuilder()
        ...     .title("🏆 Достижение!")
        ...     .separator()
        ...     .mention(user)
        ...     .blank_line()
        ...     .field("Награда", "+100 XP")
        ...     .build())
    """

    SEPARATOR: Final[str] = "─" * 24

    def __init__(self) -> None:
        self._lines: List[str] = []

    def title(self, text: str, bold: bool = True) -> "MessageBuilder":
        """Добавляет заголовок."""
        formatted = f"<b>{text}</b>" if bold else text
        self._lines.append(formatted)
        return self

    def separator(self, char: str = "─", length: int = 24) -> "MessageBuilder":
        """Добавляет разделитель."""
        self._lines.append(char * length)
        return self

    def blank_line(self) -> "MessageBuilder":
        """Добавляет пустую строку."""
        self._lines.append("")
        return self

    def text(self, text: str) -> "MessageBuilder":
        """Добавляет обычный текст."""
        self._lines.append(text)
        return self

    def bold(self, text: str) -> "MessageBuilder":
        """Добавляет жирный текст."""
        self._lines.append(f"<b>{text}</b>")
        return self

    def italic(self, text: str) -> "MessageBuilder":
        """Добавляет курсивный текст."""
        self._lines.append(f"<i>{text}</i>")
        return self

    def code(self, text: str) -> "MessageBuilder":
        """Добавляет моноширинный текст."""
        self._lines.append(f"<code>{text}</code>")
        return self

    def field(
        self,
        label: str,
        value: Any,
        emoji: str = ""
    ) -> "MessageBuilder":
        """Добавляет поле с меткой и значением."""
        prefix = f"{emoji} " if emoji else ""
        self._lines.append(f"{prefix}{label}: <b>{value}</b>")
        return self

    def mention(self, user: User, prefix: str = "👤") -> "MessageBuilder":
        """Добавляет упоминание пользователя."""
        mention_text = get_user_mention(user)
        self._lines.append(f"{prefix} {mention_text}")
        return self

    def reward(self, xp: int = 0, coins: int = 0) -> "MessageBuilder":
        """Добавляет строки с наградами."""
        if xp > 0:
            self._lines.append(f"⚡ +{format_number(xp)} XP")
        if coins > 0:
            self._lines.append(f"💰 +{format_number(coins)} монет")
        return self

    def level_change(
        self,
        old_level: int,
        new_level: int,
        level_name: str
    ) -> "MessageBuilder":
        """Добавляет информацию о смене уровня."""
        self._lines.append(f"📊 Уровень: <b>{old_level}</b> → <b>{new_level}</b>")
        self._lines.append(f"🏅 Ранг: <i>{level_name}</i>")
        return self

    def build(self) -> str:
        """Собирает финальное сообщение."""
        return "\n".join(self._lines)


class DefaultNotificationFormatter:
    """Форматтер уведомлений по умолчанию."""

    # Эмодзи для разных редкостей достижений
    RARITY_EMOJI: Final[Dict[str, str]] = {
        "common": "🥉",
        "uncommon": "🥈",
        "rare": "🥇",
        "epic": Visuals.diamond(),
        "legendary": "👑",
    }

    # Эмодзи для уровней
    LEVEL_EMOJI: Final[Dict[int, str]] = {
        10: "🌟",
        25: "⭐",
        50: "💫",
        100: "🌠",
    }

    def format_level_up(self, user: User, data: LevelUpData,
                        language: Optional[str] = None) -> str:
        """Форматирует уведомление о повышении уровня."""
        username = user.username or user.full_name or "Sensei User"
        if i18n.normalize(language) == 'en':
            # EN users get the localized chrome; rank names arrive RU later.
            lines = [i18n.tr('en', 'level_up', level=data.new_level)]
            if data.level_name:
                lines.append(i18n.tr('en', 'level_up.name', name=data.level_name))
            lines.append(username)
            return '\n'.join(lines)
        return Visuals.get_level_up_animation(
            level=data.new_level,
            level_name=data.level_name,
            username=username
        )

    def format_achievement(self, user: User, data: AchievementData,
                           language: Optional[str] = None) -> str:
        """Форматирует уведомление о достижении."""
        emoji = self.RARITY_EMOJI.get(data.rarity, "🏆")

        rewards_list = []
        if data.xp_reward > 0:
            rewards_list.append(f"+{data.xp_reward} XP")
        if data.coin_reward > 0:
            rewards_list.append(f"+{data.coin_reward}  💰")

        rewards_str = " ".join(rewards_list)

        raw_name = data.name
        if "💎" in raw_name or data.icon == "💎":
            raw_name = raw_name.replace("💎", "").strip()
            emoji = Visuals.diamond()
        name = Visuals.escape(raw_name)
        description = Visuals.escape(data.description)

        # Line 1: Emoji outside <code> so custom <tg-emoji> renders cleanly
        line1 = name
        if rewards_str:
            line1 += f" | {rewards_str}"

        # Line 2: Description
        line2 = description

        if i18n.normalize(language) == 'en':
            header = i18n.tr('en', 'achievement.unlock')
            return f"{emoji} <code>{header}\n{line1}\n{line2}</code>"
        return f"{emoji} <code>{line1}\n{line2}</code>"

    def format_ticket(self, user: User, data: TicketData,
                      language: Optional[str] = None) -> str:
        """Форматирует уведомление о новом билете."""
        en = i18n.normalize(language) == 'en'
        builder = (
            MessageBuilder()
            .title(i18n.tr('en', 'ticket.title') if en else "🎫 Новый билет!")
            .separator()
            .blank_line()
            .mention(user)
            .blank_line()
            .field(i18n.tr('en', 'ticket.code') if en else "Код", "", "🎟")
        )

        # Код билета отдельно для копирования
        builder.code(data.code)
        builder.blank_line()
        builder.italic("Use it in the next lottery!" if en
                       else "Используй в следующем розыгрыше!")

        return builder.build()

    def _get_level_emoji(self, level: int) -> str:
        """Возвращает эмодзи для уровня."""
        for threshold, emoji in sorted(
            self.LEVEL_EMOJI.items(),
            reverse=True
        ):
            if level >= threshold:
                return emoji
        return "⬆️"


class TelegramNotificationSender:
    """Отправитель уведомлений через Telegram."""

    def __init__(
        self,
        throttle_service: ThrottleService,
        cooldown_seconds: int = 60
    ):
        self._throttle = throttle_service
        self._cooldown = cooldown_seconds
        self._formatter = DefaultNotificationFormatter()

    async def send(self, bot: Bot, notification: Notification) -> bool:
        """
        Отправляет уведомление в Telegram.

        Args:
            bot: Экземпляр бота
            notification: Уведомление для отправки

        Returns:
            True если успешно отправлено
        """
        # Проверяем cooldown для пользователя и типа уведомления
        cooldown_key = f"{notification.user.id}:{notification.type.name}"

        is_throttled = not await self._throttle.throttle(
            key=cooldown_key,
            limit_seconds=self._cooldown,
            scope="notification_cooldown"
        )

        if is_throttled:
            logger.debug(
                f"Notification throttled for user {notification.user.id}, "
                f"type: {notification.type.name}"
            )
            return False

        try:
            await send_with_backoff(
                bot.send_message,
                chat_id=notification.chat_id,
                text=notification.text,
                parse_mode="HTML",
                disable_notification=notification.silent,
            )
            return True

        except Exception as e:
            logger.warning(
                f"Failed to send notification to chat {notification.chat_id}: {e}"
            )
            return False


class NotificationQueue:
    """
    Очередь уведомлений с приоритетами.

    Позволяет собирать уведомления и отправлять их пакетно,
    с учётом приоритетов и лимитов.
    """

    # A 512MB process must not accumulate unbounded notification bursts.
    MAX_QUEUE_SIZE = 200

    def __init__(self, max_per_batch: int = 3):
        self._queue: List[Notification] = []
        self._max_per_batch = max_per_batch

    def add(self, notification: Notification) -> None:
        """Добавляет уведомление в очередь (низкий приоритет — жертва переполнения)."""
        if len(self._queue) >= self.MAX_QUEUE_SIZE:
            if notification.priority < 0:
                return  # never buffer an endless low-priority burst
            self._queue = [n for n in self._queue if n.priority >= 0]
            if len(self._queue) >= self.MAX_QUEUE_SIZE:
                self._queue.pop(0)  # drop the oldest as a last resort
        self._queue.append(notification)

    def get_batch(self) -> List[Notification]:
        """
        Возвращает пакет уведомлений для отправки.

        Сортирует по приоритету и обрезает до лимита.
        """
        # Сортируем по приоритету (выше = важнее)
        sorted_queue = sorted(
            self._queue,
            key=lambda n: n.priority,
            reverse=True
        )

        # Возвращаем первые N
        batch = sorted_queue[:self._max_per_batch]

        # Очищаем очередь
        self._queue.clear()

        return batch

    def clear(self) -> None:
        """Очищает очередь."""
        self._queue.clear()

    def __len__(self) -> int:
        return len(self._queue)


#
#                                   UTILITIES
#

def get_user_mention(user: User) -> str:
    """
    Формирует кликабельное упоминание пользователя.

    Args:
        user: Объект пользователя Telegram

    Returns:
        HTML-форматированное упоминание
    """
    if user.username:
        return f"@{user.username}"

    name = user.full_name or f"User {user.id}"
    # Экранируем HTML-символы в имени
    safe_name = (
        name
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )
    return f'<a href="tg://user?id={user.id}">{safe_name}</a>'


def format_number(value: Union[int, float]) -> str:
    """
    Форматирует число с разделителями тысяч.

    Args:
        value: Число для форматирования

    Returns:
        Отформатированная строка

    Examples:
        >>> format_number(1234567)
        '1 234 567'
        >>> format_number(1234.56)
        '1 234.56'
    """
    if isinstance(value, float):
        return f"{value:,.2f}".replace(",", " ")
    return f"{value:,}".replace(",", " ")


#
#                              ACTIVITY PROCESSOR
#

class ActivityProcessor:
    """
    Процессор активности пользователя.

    Инкапсулирует логику обработки активности, создания уведомлений
    и проверки достижений. Следует принципу Single Responsibility.
    """

    def __init__(
        self,
        container: Container,
        config: ActivityConfig,
        formatter: Optional[DefaultNotificationFormatter] = None,
    ):
        self._container = container
        self._config = config
        self._formatter = formatter or DefaultNotificationFormatter()

    async def process_message(
        self,
        user: User,
        chat_id: int,
        apply_rewards: bool,
    ) -> List[Notification]:
        """
        Обрабатывает сообщение пользователя.

        Args:
            user: Пользователь Telegram
            chat_id: ID чата
            apply_rewards: Применять ли награды

        Returns:
            Список уведомлений для отправки
        """
        notifications: List[Notification] = []

        # Обрабатываем награду за сообщение
        with _timed_activity_stage("reward"):
            result = await self._process_reward(user, apply_rewards, chat_id)

        if not result.success:
            logger.debug(f"Reward processing failed for {user.id}: {result.error}")
            return notifications

        # Onboarding hints ride the reward result (exact message milestones,
        # atomically claimed flags, localized by the chosen language).
        with _timed_activity_stage("onboarding"):
            notifications.extend(
                await self._maybe_onboarding_hints(user, chat_id, result))

        # A new profile is created once; this notice never grants anything.
        if result.starter_coins is not None and not user.is_bot:
            notifications.append(Notification(
                type=NotificationType.STARTER_KIT, user=user, chat_id=chat_id,
                text=self._format_starter_kit(user, result),
                priority=100,
            ))

        # Создаём уведомления
        if result.level_up and self._config.enable_level_notifications:
            notifications.append(
                self._create_level_up_notification(user, chat_id, result.level_up,
                                                  language=result.language)
            )

        if result.ticket and self._config.enable_ticket_notifications:
            notifications.append(
                self._create_ticket_notification(user, chat_id, result.ticket,
                                                 language=result.language)
            )

        # Проверяем достижения
        if self._config.enable_achievements:
            with _timed_activity_stage("achievements"):
                achievement_notifications = await self._check_achievements(
                    user, chat_id, result
                )
            notifications.extend(achievement_notifications)

        return notifications

    async def _process_reward(
        self,
        user: User,
        apply_rewards: bool,
        chat_id: Optional[int] = None,
    ) -> RewardResult:
        """Обрабатывает награду за сообщение."""
        try:
            raw_result = await self._container.economy_service.process_message_reward(
                user_id=user.id,
                username=user.username,
                first_name=user.first_name or "",
                last_name=user.last_name,
                is_bot=user.is_bot or False,
                apply_rewards=apply_rewards,
                chat_id=chat_id,
            )

            if not raw_result or not raw_result.get("success"):
                return RewardResult(
                    success=False,
                    error=raw_result.get("error") if raw_result else "Unknown error"
                )

            # Парсим level up
            level_up_data = None
            if raw_result.get("level_up"):
                old, new, name = raw_result["level_up"]
                level_up_data = LevelUpData(
                    old_level=old,
                    new_level=new,
                    level_name=name,
                )

            # Парсим билет
            ticket_data = None
            if raw_result.get("ticket_created"):
                ticket_data = TicketData(code=raw_result["ticket_created"])

            return RewardResult(
                success=True,
                starter_coins=raw_result.get("starter_coins"),
                messages_count=raw_result.get("messages_count", 0),
                new_xp=raw_result.get("new_xp", 0),
                new_coins=raw_result.get("new_coins", 0),
                level_up=level_up_data,
                ticket=ticket_data,
                language=raw_result.get("language"),
            )

        except Exception as e:
            logger.error(f"Error processing reward for user {user.id}: {e}")
            return RewardResult(success=False, error=str(e))

    # Exact message milestones for one-time hints; flags are claimed
    # atomically in the profile, so parallel updates never duplicate.
    HINT_STEPS = {'dojo': 3, 'daily': 10, 'help': 25}

    async def _maybe_onboarding_hints(self, user: User, chat_id: int,
                                      result: RewardResult) -> List[Notification]:
        hints: List[Notification] = []
        lang = result.language
        for key, milestone in self.HINT_STEPS.items():
            if result.messages_count != milestone:
                continue
            try:
                claimed = await self._container.user_service.mark_hint(user.id, key)
            except Exception:
                logger.debug('Hint claim failed user=%s key=%s', user.id, key)
                continue
            if claimed:
                hints.append(Notification(
                    type=NotificationType.ONBOARDING, user=user, chat_id=chat_id,
                    text=i18n.tr(lang, f'hint.{key}'), priority=2, silent=True,
                ))
        return hints

    @staticmethod
    def _format_starter_kit(user: User, result: RewardResult) -> str:
        """RU keeps the classic Visuals card; EN gets the localized kit."""
        name = user.username or user.full_name or f"User {user.id}"
        if i18n.normalize(result.language) == 'en':
            return Visuals.premiumize(i18n.tr(
                'en', 'starter.title', mention=name,
                coins=int(result.starter_coins or 0)))
        return Visuals.welcome_bonus_message(name, coins=result.starter_coins)

    def _create_level_up_notification(
        self,
        user: User,
        chat_id: int,
        level_up: LevelUpData,
        language: Optional[str] = None,
    ) -> Notification:
        """Создаёт уведомление о повышении уровня."""
        text = self._formatter.format_level_up(user, level_up, language=language)
        return Notification(
            type=NotificationType.LEVEL_UP,
            user=user,
            chat_id=chat_id,
            text=text,
            priority=10,  # Высокий приоритет
        )

    def _create_ticket_notification(
        self,
        user: User,
        chat_id: int,
        ticket: TicketData,
        language: Optional[str] = None,
    ) -> Notification:
        """Создаёт уведомление о новом билете."""
        text = self._formatter.format_ticket(user, ticket, language=language)
        return Notification(
            type=NotificationType.TICKET,
            user=user,
            chat_id=chat_id,
            text=text,
            priority=5,  # Средний приоритет
        )

    async def _check_achievements(
        self,
        user: User,
        chat_id: int,
        result: RewardResult
    ) -> List[Notification]:
        """Проверяет и создаёт уведомления о достижениях."""
        notifications: List[Notification] = []

        try:
            achievements = await self._container.achievement_service.check_and_unlock_achievements(
                user_id=user.id,
                context={
                    "messages_count": result.messages_count,
                    "xp": result.new_xp,
                    "coins": result.new_coins,
                }
            )

            for ach in achievements:
                achievement_data = AchievementData(
                    id=ach.get("id", ""),
                    name=ach.get("name", ""),
                    description=ach.get("description", ""),
                    xp_reward=ach.get("xp_reward", 0),
                    coin_reward=ach.get("coin_reward", 0),
                    rarity=ach.get("rarity", "common"),
                    icon=ach.get("icon", "🏆"),
                )

                text = self._formatter.format_achievement(
                    user, achievement_data, language=result.language)
                notification = Notification(
                    type=NotificationType.ACHIEVEMENT,
                    user=user,
                    chat_id=chat_id,
                    text=text,
                    priority=8,  # Высокий приоритет
                )
                notifications.append(notification)

        except Exception as e:
            logger.error(f"Error checking achievements for user {user.id}: {e}")

        return notifications


#
#                              ENHANCED MIDDLEWARE
#

class EnhancedUserActivityMiddleware(BaseMiddleware):
    """
    Улучшенный middleware для обработки активности пользователя.

    Основные возможности:
    - Продвинутая система уведомлений с приоритетами
    - Сбор метрик и observability
    - Конфигурируемое поведение через ActivityConfig
    - Фоновая обработка уведомлений
    - Улучшенная обработка ошибок
    - Rate limiting и защита от спама
    """

    def __init__(
        self,
        container: Container,
        config: Optional[ActivityConfig] = None,
    ):
        self.container = container
        self.throttle = container.throttle_service
        self.config = config or ActivityConfig()
        self.metrics = ActivityMetrics()
        self._notification_queue = NotificationQueue(
            max_per_batch=self.config.max_notifications_per_message
        )

        # Инициализируем sender при первом использовании
        self._sender: Optional[TelegramNotificationSender] = None

    async def __call__(
        self,
        handler: HandlerType,
        event: Union[Message, CallbackQuery],
        data: MiddlewareData,
    ) -> Any:
        """
        Основной метод middleware.

        Args:
            handler: Следующий обработчик в цепочке
            event: Сообщение от пользователя
            data: Данные middleware

        Returns:
            Результат выполнения следующего обработчика
        """
        start_time = time.time()
        logger.debug(f"[USER_ACTIVITY] Start processing message from user {event.from_user.id if event.from_user else 'Unknown'}")

        try:
            # Проверяем валидность события
            if not self._is_valid_event(event):
                return await handler(event, data)

            # Обрабатываем активность
            await self._process_user_activity(event, data)

            # Обновляем метрики
            self._update_metrics(success=True, processing_time=start_time)

        except Exception as e:
            self._update_metrics(success=False, error=e)
            logger.error(f"Error in activity middleware: {e}", exc_info=True)

        # Всегда продолжаем обработку
        duration_ms = (time.time() - start_time) * 1000
        stage_metrics.record('user_activity.total', duration_ms / 1000)
        logger.debug(f"[USER_ACTIVITY] Finished processing message from user {event.from_user.id if event.from_user else 'Unknown'} in {duration_ms:.2f} ms")
        return await handler(event, data)

    def _is_valid_event(self, event: Union[Message, CallbackQuery]) -> bool:
        """Проверяет валидность события для обработки."""
        # Get the underlying Message object
        message = event.message if isinstance(event, CallbackQuery) else event

        if not isinstance(message, Message):
            return False

        if (not message.from_user or message.from_user.is_bot or
                message.from_user.id == 777000 or message.sender_chat or message.is_automatic_forward):
            return False

        # Join updates are handled by events.py for the actual new members.
        # Do not register the inviter or race the welcome handler here.
        if message.new_chat_members:
            return False

        # Игнорируем служебные сообщения
        if message.content_type and message.content_type in ["migrate_to_chat_id", "migrate_from_chat_id"]:
            return False

        return True

    async def _process_user_activity(
        self,
        event: Union[Message, CallbackQuery],
        data: MiddlewareData
    ) -> None:
        """Обрабатывает активность пользователя."""
        # Extract message and user info based on event type
        if isinstance(event, CallbackQuery):
            message = event.message
            user = event.from_user
            bot = event.bot
        else:
            message = event
            user = event.from_user
            bot = event.bot

        # Skip processing for commands to avoid delay in command responses
        if message.text and message.text.startswith('/'):
            logger.debug("[USER_ACTIVITY] Skipping processing for command")
            return

        user_id = user.id
        chat_id = message.chat.id

        # Используем контейнер, переданный в конструкторе
        container = self.container
        if not container:
            logger.error(f"Container is not initialized in UserActivityMiddleware for user {user_id}")
            return

        # Активность в чате и проверка разбана независимы: выполняем их
        # параллельно. Награда по-прежнему начисляется строго после обоих
        # этапов — throttle остаётся после разбана, порядок не меняется.
        async def _update_chat_activity():
            with _timed_activity_stage("chat_activity"):
                await container.chat_activity_service.update_user_activity(chat_id, user_id)

        async def _check_unban():
            with _timed_activity_stage("unban_check"):
                return await container.moderation_service.unban_if_active_in_chat(
                    bot=bot,
                    chat_id=chat_id,
                    user_id=user_id
                )

        async with asyncio.TaskGroup() as _tg:
            _tg.create_task(_update_chat_activity())
            _unban_task = _tg.create_task(_check_unban())
        unban_check = _unban_task.result()
        if unban_check["success"]:
            logger.info(f"🔓 User {user_id} auto-unbanned on message activity (was banned in DB, active in chat)")

        # Проверяем throttle для наград
        # Награды начисляем только в групповых чатах (не в лс)
        # Для callback queries проверяем чат сообщения, на которое пришел callback
        is_private = message.chat.type == "private"
        can_reward = False

        if not is_private:
            with _timed_activity_stage("reward_throttle"):
                can_reward = await self.throttle.throttle(
                    key=str(user_id),
                    limit_seconds=self.config.throttle_seconds,
                    scope="message_rewards"
                )
        logger.debug(f"[THROTTLE_CHECK] User {user_id} can_reward={can_reward} (throttle_seconds={self.config.throttle_seconds})")

        # Создаём процессор активности
        processor = ActivityProcessor(container, self.config)

        logger.debug(f"[USER_ACTIVITY] About to process message for user {user_id}, apply_rewards={can_reward}")
        # Обрабатываем сообщение и получаем уведомления
        notifications = await processor.process_message(
            user=user,
            chat_id=chat_id,
            apply_rewards=can_reward
        )
        logger.debug(f"[USER_ACTIVITY] Finished processing message for user {user_id}, got {len(notifications)} notifications")

        # Добавляем уведомления в очередь
        for notification in notifications:
            self._notification_queue.add(notification)

        # Отправляем уведомления
        with _timed_activity_stage("notifications"):
            await self._send_notifications(bot)

        # Обрабатываем случайные фразы
        if self.config.enable_random_phrases and random.random() < self.config.random_phrase_chance:
            with _timed_activity_stage("random_phrase"):
                await self._handle_random_phrase(message, user, chat_id)

    async def _send_notifications(self, bot: Bot) -> None:
        """Отправляет накопленные уведомления."""
        if not self._sender:
            self._sender = TelegramNotificationSender(
                self.throttle,
                cooldown_seconds=self.config.notification_cooldown
            )

        # Получаем пакет уведомлений
        batch = self._notification_queue.get_batch()

        if not batch:
            return

        if self.config.background_processing:
            # Фоновая обработка
            asyncio.create_task(self._send_notification_batch(bot, batch))
        else:
            # Синхронная обработка
            await self._send_notification_batch(bot, batch)

    async def _send_notification_batch(
        self,
        bot: Bot,
        batch: List[Notification]
    ) -> None:
        """Отправляет пакет уведомлений."""
        for notification in batch:
            try:
                success = await self._sender.send(bot, notification)
                if success:
                    self.metrics.notifications_sent += 1
                else:
                    self.metrics.notifications_failed += 1
            except Exception as e:
                logger.error(f"Failed to send notification: {e}")
                self.metrics.notifications_failed += 1

    async def _handle_random_phrase(
        self,
        event: Union[Message, CallbackQuery],
        user: User,
        chat_id: int
    ) -> None:
        """Обрабатывает отправку случайной фразы."""
        # Extract message for getting the bot
        message = event.message if isinstance(event, CallbackQuery) else event

        try:
            phrase = get_random_donate_phrase()
            if phrase:
                notification = Notification(
                    type=NotificationType.RANDOM_PHRASE,
                    user=user,
                    chat_id=chat_id,
                    text=phrase,
                    priority=-1,  # Низкий приоритет
                    silent=True,
                )

                if self._sender:
                    await self._sender.send(message.bot, notification)

        except Exception as e:
            logger.debug(f"Failed to send random phrase: {e}")

    def _update_metrics(
        self,
        success: bool = True,
        processing_time: Optional[float] = None,
        error: Optional[Exception] = None
    ) -> None:
        """Обновляет метрики middleware."""
        self.metrics.messages_processed += 1

        if not success:
            self.metrics.errors += 1

        if processing_time:
            duration_ms = (time.time() - processing_time) * 1000
            self.metrics.record_processing_time(duration_ms)

    def get_metrics(self) -> Dict[str, Any]:
        """Возвращает текущие метрики."""
        return self.metrics.to_dict()

    def reset_metrics(self) -> None:
        """Сбрасывает метрики."""
        self.metrics = ActivityMetrics()


# Для обратной совместимости - экспортируем оригинальный middleware
UserActivityMiddleware = EnhancedUserActivityMiddleware