"""Сервис игры «Сенсей Мафия» (Sensei Mafia).

Ведёт одну игру на чат: набор, раздача ролей, пофазный цикл (ночь/день),
доставка ночных действий в ЛС, дневное голосование в чате, вето Даймё,
финальная роспись и статистика. Игровые правила — в
``src/domain/senseimafia`` (чистый движок), здесь только Telegram и таймеры.

Рамки free-tier (docs/free-tier-scaling.md): состояние партии держится в
памяти и дублируется снимком в ``senseimafia_games`` (один документ на
чат, только ``_id``), чтобы перезапуск Render не исчезал партию молча;
активные игры восстанавливаются в ``restore()``. Отправка — через
``send_with_backoff`` (flood-окна Telegram не теряются), топ лидеров
защищён коротким TTL-кэшем, статистика пишется одним ``bulk_write``.
"""

from __future__ import annotations

import asyncio
import html
import logging
import random
import time
from dataclasses import dataclass

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message
from pymongo import UpdateOne

from src.core.telegram_outgoing import send_with_backoff
from src.domain import senseimafia as sm
from src.domain.senseimafia.i18n import DEFAULT_LANG, normalize_lang, t

logger = logging.getLogger(__name__)

# Снимок старше суток не восстанавливается: партия не живёт так долго,
# документ — осиротевший мусор после долгого простоя Render.
SNAPSHOT_STALE_SECONDS = 24 * 3600
# TTL кэша /sm top: команду спамят, Mongo M0 читать «на вес золота».
TOP_CACHE_TTL_SECONDS = 30.0


@dataclass(frozen=True)
class Timings:
    """Длительности фаз (секунды). Тесты подставляют крошечные значения."""

    join: float = 90.0        # окно набора
    night: float = 150.0      # ночь: на все действия
    discuss: float = 60.0     # дневное обсуждение перед голосованием
    monk: float = 45.0        # Монах выбирает защиту перед голосованием
    vote: float = 60.0        # дневное голосование
    veto: float = 25.0        # окно вето Даймё
    last_words: float = 20.0  # последнее слово казнённого/погибших
    # Пауза на смену решения ПОСЛЕ раннего закрытия («все сходились»):
    # правила обещают «голос можно менять» / «можно изменить до конца
    # ночи» — без паузы последний проголосовавший лишался бы права.
    night_grace: float = 10.0
    vote_grace: float = 6.0


# Коды колбэков -> ночные действия. Формат данных: sm:<chat>:<code>:<arg>
NIGHT_CODES: dict[str, sm.NightKind] = {
    "p": sm.NightKind.PROTECT,
    "c": sm.NightKind.CHECK,
    "k": sm.NightKind.KILL,
    "b": sm.NightKind.BLOCK,
    "h": sm.NightKind.HIDE,
    "s": sm.NightKind.VISIT,
    "o": sm.NightKind.ORIGAMI,
    "m": sm.NightKind.MAFIA,
    "r": sm.NightKind.RONIN,
    "n": sm.NightKind.NINJA,
}

CODE_BY_KIND: dict[sm.NightKind, str] = {v: k for k, v in NIGHT_CODES.items()}

def kind_title(kind: sm.NightKind, lang: str) -> str:
    """Заголовок ночного действия («Выберите жертву…») на языке игры."""
    return t(lang, f"night_kind_{kind.value}")


def help_text(lang: str = "ru") -> str:
    return (t(lang, "help_text")
            .replace("NIGHT", sm.premium("🌙"))
            .replace("DAY", sm.premium("☀️")))


def rules_text(lang: str = "ru") -> str:
    return (t(lang, "rules_text")
            .replace("NIGHT", sm.premium("🌙"))
            .replace("DAY", sm.premium("☀️")))


def _esc(text: object) -> str:
    return html.escape(str(text), quote=False)


def _seat_label(player: sm.Player) -> str:
    # Погибшие видны во всех списках (статус, тиммейты, итоги).
    dead = "" if player.alive else " " + sm.premium("💀")
    return f"#{player.seat} {_esc(player.label)}{dead}"


def _fmt_duration(seconds: float, lang: str = "ru") -> str:
    """Человекочитаемая длительность: «45 сек», «10 min»."""
    secs = max(0, int(seconds))
    if secs < 60:
        return f"{secs} {'sec' if lang == 'en' else 'сек'}"
    return f"{round(secs / 60)} {'min' if lang == 'en' else 'мин'}"


# Эмодзи причин смерти для дневного/ночного анонса.
CAUSE_EMOJI = {
    "shogun": "🎴",
    "katana": "⚔️",
    "retaliation": "👑",
    "lynch": "⚖️",
}


class SenseiMafiaService:
    """Одна активная игра на чат; всё состояние — в памяти процесса."""

    def __init__(self, mongo_client=None, timings: Timings | None = None):
        self.timings = timings or Timings()
        self.db = getattr(mongo_client, "database", None) if mongo_client else None
        # Снимки партий: одна коллекция, запросы только по _id (без
        # дополнительных индексов — экономия storage M0).
        self.games_col = (getattr(self.db, "senseimafia_games", None)
                          if self.db is not None else None)
        self._rng = random.Random()

        self._games: dict[int, sm.Game] = {}
        self._tasks: dict[int, asyncio.Task] = {}
        self._lobby_tasks: dict[int, asyncio.Task] = {}
        self._wake: dict[int, asyncio.Event] = {}
        self._lobby_msg: dict[int, int] = {}      # chat -> message_id набора
        self._lobby_pinned: dict[int, int] = {}   # chat -> закреплённое окно
        # chat -> (старт окна epoch, длительность сек): /sm 10 и остаток
        self._lobby_window: dict[int, tuple[float, float]] = {}
        self._lobby_prompt: dict[int, int] = {}   # chat -> «не набралось»
        self._lobby_decision: dict[int, str] = {} # продлить/закрыть (x/z)
        self._lobby_tick: float = 10.0            # период тика отсчёта
        self._lobby_decide_seconds: float = 60.0  # окно решения организатора
        self._discuss_deadline: dict[int, float] = {}  # chat -> дедлайн
        self._discuss_tick: float = 10.0               # тик остатка
        self._vote_deadline: dict[int, float] = {}     # дедлайн голосования
        self._vote_tick: float = 10.0
        self._monk_msg: dict[int, int] = {}            # ЛС Монаха (тик остатка)
        self._monk_deadline: dict[int, float] = {}     # дедлайн окна Монаха
        self._monk_tick: float = 15.0
        self._vote_msg: dict[int, int] = {}       # chat -> message_id голосования
        self._shogun_msg: dict[int, tuple[int, int]] = {}  # chat -> (uid, msg)
        # Ночные подсказки и советы мафии (чат -> uid -> message_id),
        # советы Сёгуна: chat -> message_id отдельного.digest-сообщения.
        self._night_msgs: dict[int, dict[int, int]] = {}
        self._advice_msg: dict[int, int] = {}
        self._night_started: dict[int, float] = {}  # chat -> monotonic старт
        # Обсуждение: chat -> message_id окна «готовы: N/M».
        self._discuss_msg: dict[int, int] = {}
        # Последнее слово: chat -> {allowed, used} (окно живёт в _run).
        self._last_words: dict[int, dict[str, set[int]]] = {}
        # Быстрый режим (/sm quick) для следующих стартов в чате.
        self._quick: set[int] = set()
        self._quick_timings = self._scaled_timings(0.4)
        # Пресет состава (/sm setup N): chat -> размер стола. Живёт между
        # партиями (предпочтение чата), в снимок попадает через game.setup.
        self._setup: dict[int, int] = {}
        # Чаты, где уже объяснили несовпадение пресета (один раз за набор).
        self._setup_warned: set[int] = set()
        self._veto_answer: dict[int, bool] = {}   # chat -> ответ Даймё
        self._drafts: dict[int, tuple[int, int]] = {}  # uid -> (chat, seat) Оригами
        # Кому уже объяснили в чате, что ЛС закрыты (один раз за набор).
        self._lobby_warned: dict[int, set[int]] = {}
        # Кэш /sm top на язык: EN и RU живут раздельно (TTL общий).
        self._top_cache: dict[str, tuple[float, str]] = {}

    # ------------------------------------------------------------------
    # Доступ и утилиты
    # ------------------------------------------------------------------

    def _scaled_timings(self, factor: float) -> Timings:
        """Копия текущих таймингов, умноженная на factor (quick ×0.4)."""
        base = self.timings
        return Timings(
            join=min(base.join, max(40.0, base.join * factor)),
            night=base.night * factor,
            discuss=base.discuss * factor,
            monk=base.monk * factor,
            vote=base.vote * factor,
            veto=base.veto * factor,
            last_words=base.last_words * factor,
            night_grace=base.night_grace * factor,
            vote_grace=base.vote_grace * factor,
        )

    def _tm(self, game: sm.Game) -> Timings:
        """Тайминги партии: быстрый режим (×0.4) или обычные."""
        return self._quick_timings if game.quick else self.timings

    def get_game(self, chat_id: int) -> sm.Game | None:
        return self._games.get(chat_id)

    def has_draft(self, user_id: int) -> bool:
        return user_id in self._drafts

    def _event(self, chat_id: int) -> asyncio.Event:
        ev = self._wake.get(chat_id)
        if ev is None:
            ev = asyncio.Event()
            self._wake[chat_id] = ev
        return ev

    def _signal(self, chat_id: int) -> None:
        self._event(chat_id).set()

    async def _wait(self, chat_id: int, timeout: float, early,
                    grace: float = 0.0, on_tick=None,
                    tick: float = 30.0) -> None:
        """Ждать завершения фазы: ранний выход по early() или по таймеру.

        grace — скользящая пауза после срабатывания early(): окно ещё
        grace секунд живёт, чтобы решение можно было изменить (обещание
        правил); каждый новый сигнал перезапускает паузу.
        on_tick(remaining) — колбэк каждые tick секунд (обновление
        таймера в подсказках); живёт внутри существующей игровой задачи,
        новых фоновых задач не создаёт.
        """
        if timeout <= 0:
            return
        ev = self._event(chat_id)
        deadline = time.monotonic() + timeout
        next_tick = time.monotonic() + tick if on_tick else None
        while True:
            # Не терять отмену: wait_for может «съесть» CancelledError,
            # если сигнал фазы и cancel() пришли в один цикл.
            current = asyncio.current_task()
            if current is not None and current.cancelling():
                raise asyncio.CancelledError()
            ev.clear()
            if early():
                if grace <= 0:
                    return
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return
                try:
                    await asyncio.wait_for(
                        ev.wait(), timeout=min(grace, remaining))
                    continue  # решение изменили — перепроверить условие
                except TimeoutError:
                    return    # пауза истекла — фаза закрыта
            now = time.monotonic()
            remaining = deadline - now
            if remaining <= 0:
                return
            wake = remaining
            if next_tick is not None:
                wake = min(wake, max(0.0, next_tick - now))
            try:
                await asyncio.wait_for(ev.wait(), timeout=wake)
                continue     # сигнал — перепроверить early()
            except TimeoutError:
                pass
            if next_tick is None or time.monotonic() >= deadline:
                # Таймер фазы истёк: ещё раз проверить early() — так
                # на границе ставятся AFK-метки (>2/3 ночи без хода).
                ev.clear()
                early()
                return
            # Тик: обновить подсказки и ждать дальше.
            next_tick += tick
            try:
                await on_tick(max(0.0, deadline - time.monotonic()))
            except Exception:
                logger.exception("senseimafia: on_tick failed chat=%s",
                                 chat_id)

    # ------------------------------------------------------------------
    # Снимки состояния (Mongo) и отправка с учётом flood-окон
    # ------------------------------------------------------------------

    async def _save(self, game: sm.Game) -> None:
        """Снять состояние партии в Mongo. Ошибка БД не должна ронять игру."""
        if self.games_col is None:
            return
        try:
            payload = sm.game_to_doc(game)
            payload.pop("_id", None)
            payload["updated_at"] = time.time()
            if game.phase is sm.Phase.LOBBY:
                win = self._lobby_window.get(game.chat_id)
                if win is not None:
                    payload["lobby_join"] = win[1]
            await self.games_col.update_one(
                {"_id": game.chat_id}, {"$set": payload}, upsert=True)
        except Exception as exc:
            logger.warning("senseimafia: snapshot save failed: %s", exc)

    async def _delete_snapshot(self, chat_id: int) -> None:
        if self.games_col is None:
            return
        try:
            await self.games_col.delete_one({"_id": chat_id})
        except Exception as exc:
            logger.warning("senseimafia: snapshot delete failed: %s", exc)

    async def _dm_msg(self, bot: Bot, user_id: int, text: str,
                      markup: InlineKeyboardMarkup | None = None):
        try:
            # Роль/ночь терять нельзя: ждём flood-окно, а не теряем ЛС.
            return await send_with_backoff(
                bot.send_message, user_id, text,
                reply_markup=markup, parse_mode="HTML")
        except Exception as exc:  # пользователь не писал боту / заблокировал
            logger.warning("senseimafia: DM to %s failed: %s", user_id, exc)
            return None

    async def _dm(self, bot: Bot, user_id: int, text: str,
                  markup: InlineKeyboardMarkup | None = None) -> bool:
        return await self._dm_msg(bot, user_id, text, markup) is not None

    async def _edit(self, bot: Bot, chat_id: int, message_id: int, text: str,
                    markup: InlineKeyboardMarkup | None = None) -> bool:
        """Правка сообщения. False — правка не удалась: вызывающий может
        перепубликовать сообщение (иначе окно выглядело бы «замёрзшим»)."""
        try:
            await send_with_backoff(
                bot.edit_message_text, text=text, chat_id=chat_id,
                message_id=message_id, reply_markup=markup,
                parse_mode="HTML")
            return True
        except Exception as exc:
            if "not modified" in str(exc).lower():
                return True  # содержимое уже актуально
            logger.debug("senseimafia: edit failed: %s", exc)
            return False

    async def _say(self, bot: Bot, chat_id: int, text: str,
                   markup: InlineKeyboardMarkup | None = None) -> int | None:
        try:
            msg = await send_with_backoff(
                bot.send_message, chat_id, text,
                reply_markup=markup, parse_mode="HTML")
            return msg.message_id
        except Exception as exc:
            logger.warning("senseimafia: send to chat %s failed: %s", chat_id, exc)
            return None

    # ------------------------------------------------------------------
    # Набор (lobby)
    # ------------------------------------------------------------------

    async def restart_lobby(self, bot: Bot, chat_id: int, starter: int,
                            name: str, username: str | None,
                            lang: str | None = None) -> str:
        """Новая партия по кнопке с финального сообщения."""
        game = self._games.get(chat_id)
        if game is not None and game.phase is not sm.Phase.ENDED:
            return t(game.lang, "restart_game_running")
        return await self.open_lobby(bot, chat_id, starter, name, username,
                                     lang=lang)

    async def open_lobby(self, bot: Bot, chat_id: int, starter: int,
                         name: str | None = None,
                         username: str | None = None,
                         join_seconds: float | None = None,
                         lang: str | None = None) -> str:
        existing = self._games.get(chat_id)
        if existing is not None and existing.phase is not sm.Phase.ENDED:
            if existing.phase is sm.Phase.LOBBY:
                win = self._lobby_window.get(chat_id)
                if win is not None:
                    left = max(0.0, win[1] - (time.time() - win[0]))
                    return t(existing.lang, "lobby_already_open",
                             dur=_fmt_duration(left, existing.lang))
                return t(existing.lang, "lobby_already_open_nolimit")
            return t(existing.lang, "lobby_game_running")
        game = sm.create_game(chat_id, starter)
        # Язык партии — язык клиента организатора (en* → en).
        game.lang = normalize_lang(lang)
        name = name or t(game.lang, "org_default")
        # Пресет (/sm setup) и быстрый режим (/sm quick) чата — в снимок.
        game.setup = self._setup.get(chat_id)
        game.quick = chat_id in self._quick
        duration = (float(join_seconds) if join_seconds
                    else self._tm(game).join)
        ok, msg = sm.add_player(game, starter, name, username,
                                lang=game.lang)
        if not ok:
            return msg
        self._games[chat_id] = game
        self._lobby_window[chat_id] = (time.time(), duration)
        self._lobby_warned.pop(chat_id, None)  # новый набор — заново
        self._lobby_prompt.pop(chat_id, None)
        self._lobby_decision.pop(chat_id, None)
        self._setup_warned.discard(chat_id)
        await self._save(game)
        text = self._lobby_text(game)
        kb = self._join_kb(game)
        message_id = await self._say(bot, chat_id, text, kb)
        if message_id:
            self._lobby_msg[chat_id] = message_id
            await self._pin(bot, chat_id, message_id)
        task = asyncio.create_task(self._lobby_watch(bot, chat_id))
        self._lobby_tasks[chat_id] = task
        extras = []
        if game.setup is not None:
            extras.append(t(game.lang, "lobby_extra_setup", n=game.setup))
        if game.quick:
            extras.append(t(game.lang, "lobby_extra_quick"))
        extra_line = ("\n" + "\n".join(extras)) if extras else ""
        return t(
            game.lang, "lobby_opened",
            n=len(game.players), mx=sm.MAX_PLAYERS, min=sm.MIN_PLAYERS,
            dur=_fmt_duration(duration, game.lang)) + extra_line

    def _lobby_text(self, game: sm.Game) -> str:
        lang = game.lang
        n = len(game.players)
        bar = "▓" * n + "░" * (sm.MAX_PLAYERS - n)
        players = "\n".join(f"  {_seat_label(p)}"
                            for p in game.players) or "  —"
        org = sm.player_by_user(game, game.started_by)
        org_line = (t(lang, "lobby_org", seat=_seat_label(org))
                    if org else "")
        win = self._lobby_window.get(game.chat_id)
        if win is not None:
            left = max(0.0, win[1] - (time.time() - win[0]))
            if left <= 0:
                # Окно истекло: идёт решение организатора (кнопки x/z).
                window_line = (
                    t(lang, "lobby_time_up_decision")
                    if game.chat_id in self._lobby_prompt
                    else t(lang, "lobby_time_up"))
            else:
                window_line = t(lang, "lobby_closes_in",
                                dur=_fmt_duration(left, lang))
        else:
            window_line = t(lang, "lobby_window_len",
                            dur=_fmt_duration(self._tm(game).join, lang))
        min_hint = (t(lang, "lobby_min_hint")
                    if n >= sm.MIN_PLAYERS else "")
        setup_line = (t(lang, "lobby_setup_line", n=game.setup)
                      if game.setup is not None else "")
        quick_line = t(lang, "lobby_quick_line") if game.quick else ""
        return (
            f"{t(lang, 'lobby_title')}\n"
            f"<code>{bar}</code>\n"
            f"{t(lang, 'lobby_players', n=n, mx=sm.MAX_PLAYERS, min=sm.MIN_PLAYERS)}\n"
            f"{setup_line}{quick_line}{min_hint}{org_line}\n"
            f"{t(lang, 'lobby_seats')}:\n{players}\n\n"
            + t(lang, "lobby_footer", window=window_line)
        )

    def _join_kb(self, game: sm.Game) -> InlineKeyboardMarkup:
        lang = game.lang
        return InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text=t(lang, "btn_join"),
                                  callback_data=f"sm:{game.chat_id}:j:0")],
            [InlineKeyboardButton(text=t(lang, "btn_leave"),
                                  callback_data=f"sm:{game.chat_id}:l:0")],
            [InlineKeyboardButton(text=t(lang, "btn_lang"),
                                  callback_data=f"sm:{game.chat_id}:y:0")],
        ])

    async def _lobby_watch(self, bot: Bot, chat_id: int) -> None:
        """Окно набора: живой отсчёт в сообщении и судьба недобора.

        Тикает внутри СУЩЕСТВУЮЩЕЙ lobby-задачи (новых asyncio-задач нет):
        каждые ``_lobby_tick`` секунд окно перерисовывается с остатком.
        Окно истекло без минимума — организатор получает уведомление с
        кнопками «Продлить/Закрыть»; без решения за ``_lobby_decide_seconds``
        набор закрывается сам.
        """
        try:
            while True:
                # Отсчёт — от старта этой итерации: продление/рестарт
                # даёт полное окно.
                _started, duration = self._lobby_window.get(
                    chat_id, (time.time(), self.timings.join))
                self._lobby_window[chat_id] = (time.time(), duration)
                # Живой отсчёт: правим окно, пока время не вышло.
                while True:
                    now = time.time()
                    start, dur = self._lobby_window.get(
                        chat_id, (now, duration))
                    left = dur - (now - start)
                    if left <= 0:
                        break
                    await asyncio.sleep(min(left, self._lobby_tick))
                    game = self._games.get(chat_id)
                    if game is None or game.phase is not sm.Phase.LOBBY:
                        return
                    await self._refresh_lobby(bot, game)
                game = self._games.get(chat_id)
                if game is None or game.phase is not sm.Phase.LOBBY:
                    return
                if len(game.players) >= sm.MIN_PLAYERS:
                    await self._begin(bot, game)
                    return
                # Не набралось: уведомление организатору с кнопками.
                if not await self._lobby_prompt_not_enough(bot, game):
                    return
                decision = await self._lobby_wait_decision(bot, game)
                if decision == "started":
                    # Минимум набрался, пока ждали решение.
                    await self._begin(bot, game)
                    return
                if decision == "extend":
                    continue  # свежее полное окно набора
                return  # закрыто (кнопкой, таймаутом или извне)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("senseimafia: lobby watch failed chat=%s", chat_id)

    async def _lobby_prompt_not_enough(self, bot: Bot,
                                       game: sm.Game) -> bool:
        """«Набор не набрался» + кнопки решения. False — партия исчезла."""
        chat_id = game.chat_id
        if (self._games.get(chat_id) is not game
                or game.phase is not sm.Phase.LOBBY):
            return False
        org = sm.player_by_user(game, game.started_by)
        mention = (org.mention() if org
                   else t(game.lang, "org_default"))
        kb = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(
                text=t(game.lang, "btn_extend"),
                callback_data=f"sm:{chat_id}:x:0"),
            InlineKeyboardButton(
                text=t(game.lang, "btn_close"),
                callback_data=f"sm:{chat_id}:z:0"),
        ]])
        msg_id = await self._say(
            bot, chat_id,
            t(game.lang, "lobby_not_enough",
              n=len(game.players), min=sm.MIN_PLAYERS, mention=mention,
              dur=_fmt_duration(self._lobby_decide_seconds, game.lang)),
            kb)
        if msg_id is None:
            # Чат недоступен — кнопок не будет: просто ждём таймаут.
            return True
        self._lobby_prompt[chat_id] = msg_id
        await self._refresh_lobby(bot, game)  # окно → «время вышло»
        return True

    async def _lobby_wait_decision(self, bot: Bot, game: sm.Game) -> str:
        """Ждём реакцию организатора (или набор минимума). → статус."""
        chat_id = game.chat_id

        def early() -> bool:
            current = self._games.get(chat_id)
            if current is None or current.phase is not sm.Phase.LOBBY:
                return True  # закрыли извне (stop/cancel)
            if len(current.players) >= sm.MIN_PLAYERS:
                return True  # набралось — стартуем
            return chat_id in self._lobby_decision

        await self._wait(chat_id, self._lobby_decide_seconds, early)

        async def _close_prompt(text: str) -> None:
            prompt_id = self._lobby_prompt.pop(chat_id, None)
            if prompt_id:
                await self._edit(bot, chat_id, prompt_id, text, None)

        current = self._games.get(chat_id)
        if current is None or current.phase is not sm.Phase.LOBBY:
            self._lobby_prompt.pop(chat_id, None)
            self._lobby_decision.pop(chat_id, None)
            return "closed"
        lang = current.lang
        if len(current.players) >= sm.MIN_PLAYERS:
            self._lobby_decision.pop(chat_id, None)
            await _close_prompt(t(lang, "decision_started"))
            return "started"
        decision = self._lobby_decision.pop(chat_id, None)
        if decision == "extend":
            duration = self._lobby_window.get(
                chat_id, (0.0, self.timings.join))[1]
            await _close_prompt(
                t(lang, "decision_extended",
                  dur=_fmt_duration(duration, lang)))
            return "extend"
        if decision == "close":
            await _close_prompt(t(lang, "decision_closed"))
            await self._close_lobby_msg(bot, chat_id,
                                        t(lang, "lobby_closed"))
            current.phase = sm.Phase.ENDED
            await self._drop(chat_id, keep_game=True)
            await self._delete_snapshot(chat_id)
            return "closed"
        # Тишина — авто-закрытие (текст окна как в прежнем поведении).
        await _close_prompt(t(lang, "decision_timeout"))
        await self._close_lobby_msg(
            bot, chat_id,
            t(lang, "decision_auto_close",
              n=len(current.players), min=sm.MIN_PLAYERS),
        )
        current.phase = sm.Phase.ENDED
        await self._drop(chat_id, keep_game=True)
        await self._delete_snapshot(chat_id)
        return "closed"

    async def _clear_lobby_prompt(self, bot: Bot, chat_id: int,
                                  text: str) -> None:
        """Снять сообщение-уведомление о недоборе (stop/cancel)."""
        self._lobby_decision.pop(chat_id, None)
        prompt_id = self._lobby_prompt.pop(chat_id, None)
        if prompt_id:
            await self._edit(bot, chat_id, prompt_id, text, None)

    async def join(self, bot: Bot, chat_id: int, user_id: int,
                   name: str, username: str | None,
                   lang: str | None = None) -> str:
        game = self._games.get(chat_id)
        if game is None or game.phase is not sm.Phase.LOBBY:
            return t(lang or DEFAULT_LANG, "join_no_lobby")
        # Язык личных текстов входящего — его клиент ТГ (если передан).
        personal = normalize_lang(lang) if lang else game.lang
        # Проверяем ЛС до входа: без него игрок не сможет ходить ночью.
        # Текст нейтральный: если набор уже полон, DM не должен врать
        # «вы в игре».
        reachable = await self._dm(
            bot, user_id, t(personal, "join_dm_intro"),
        )
        if not reachable:
            # Причина отказа должна быть видна чату: иначе организатор
            # видит «окно не обновляется» и не понимает, почему.
            logger.info("senseimafia: join rejected, DM closed "
                        "user=%s chat=%s", user_id, chat_id)
            warned = self._lobby_warned.setdefault(chat_id, set())
            if user_id not in warned:
                warned.add(user_id)
                mention = (f"@{_esc(username)}" if username
                           else _esc(name))
                await self._say(
                    bot, chat_id,
                    t(game.lang, "join_dm_blocked_chat", mention=mention),
                )
            return t(personal, "join_dm_blocked")
        ok, msg = sm.add_player(game, user_id, name, username,
                                lang=personal)
        if not ok:
            return msg
        await self._save(game)
        await self._refresh_lobby(bot, game)
        self._signal(chat_id)  # разбудить решение о недоборе (если идёт)
        if len(game.players) >= sm.MAX_PLAYERS:
            lobby_task = self._lobby_tasks.pop(chat_id, None)
            if lobby_task:
                lobby_task.cancel()
            await self._begin(bot, game)
        return msg

    async def leave(self, bot: Bot, chat_id: int, user_id: int,
                    lang: str | None = None) -> str:
        game = self._games.get(chat_id)
        if game is None:
            return t(lang or DEFAULT_LANG, "leave_no_game")
        leaver = sm.player_by_user(game, user_id)
        ok, msg = sm.remove_player(
            game, user_id,
            lang=leaver.lang if leaver is not None else game.lang)
        if ok:
            await self._save(game)
            await self._refresh_lobby(bot, game)
            self._signal(game.chat_id)
        return msg

    async def _pin(self, bot: Bot, chat_id: int, message_id: int) -> None:
        """Закрепить окно набора (молча). Без прав админа — тихо пропуск."""
        try:
            await send_with_backoff(
                bot.pin_chat_message, chat_id=chat_id,
                message_id=message_id, disable_notification=True)
            self._lobby_pinned[chat_id] = message_id
        except Exception as exc:
            logger.debug("senseimafia: pin failed: %s", exc)

    async def _unpin(self, bot: Bot, chat_id: int,
                     message_id: int | None = None) -> None:
        """Снять пин нашего окна (по id — не трогаем чужие закрепы)."""
        target = message_id or self._lobby_pinned.pop(chat_id, None)
        if message_id:
            self._lobby_pinned.pop(chat_id, None)
        if not target:
            return
        try:
            await send_with_backoff(bot.unpin_chat_message, chat_id=chat_id,
                                    message_id=target)
        except Exception as exc:
            logger.debug("senseimafia: unpin failed: %s", exc)

    async def _delete_msg(self, bot: Bot, chat_id: int,
                          message_id: int) -> None:
        try:
            await send_with_backoff(bot.delete_message, chat_id, message_id)
        except Exception as exc:
            logger.debug("senseimafia: delete failed: %s", exc)

    async def _close_lobby_msg(self, bot: Bot, chat_id: int,
                               text: str) -> None:
        """Закрыть сообщение набора: снять пин, клавиатуру и показать
        итог. Если правка невозможна — окно удаляется, чтобы не врать
        кнопками."""
        message_id = self._lobby_msg.pop(chat_id, None)
        await self._unpin(bot, chat_id)
        if message_id:
            if not await self._edit(bot, chat_id, message_id, text, None):
                await self._delete_msg(bot, chat_id, message_id)

    async def _refresh_lobby(self, bot: Bot, game: sm.Game) -> None:
        """Перерисовать закреплённое окно набора на месте. Если правка
        невозможна (сообщение удалено/недоступно) — старое окно удаляется
        и публикуется новое (иначе окна накапливаются)."""
        text = self._lobby_text(game)
        kb = self._join_kb(game)
        message_id = self._lobby_msg.get(game.chat_id)
        if message_id and await self._edit(bot, game.chat_id, message_id,
                                           text, kb):
            return
        if message_id:
            await self._delete_msg(bot, game.chat_id, message_id)
        fresh = await self._say(bot, game.chat_id, text, kb)
        if fresh:
            self._lobby_msg[game.chat_id] = fresh
            await self._pin(bot, game.chat_id, fresh)
            logger.warning("senseimafia: lobby message re-posted chat=%s",
                           game.chat_id)

    async def start_now(self, bot: Bot, chat_id: int, user_id: int,
                        lang: str | None = None) -> str:
        game = self._games.get(chat_id)
        if game is None or game.phase is not sm.Phase.LOBBY:
            return t(lang or DEFAULT_LANG, "start_no_lobby")
        lang = game.lang
        if user_id != game.started_by and not sm.player_by_user(game, user_id):
            return t(lang, "start_not_member")
        if len(game.players) < sm.MIN_PLAYERS:
            return t(lang, "start_need_min", n=sm.MIN_PLAYERS,
                     m=len(game.players))
        task = self._lobby_tasks.pop(chat_id, None)
        if task:
            task.cancel()
        return await self._begin(bot, game)

    # ------------------------------------------------------------------
    # Старт игры и цикл
    # ------------------------------------------------------------------

    async def _begin(self, bot: Bot, game: sm.Game) -> str:
        """ЛС-гейт, раздача ролей и запуск игрового цикла."""
        chat_id = game.chat_id

        # 0. Пресет стола (/sm setup N): состав валиден только при ровно
        #    N игроках. Автостарт при несовпадении не запускается, набор
        #    продолжается; повторно не орём — окно показывает счётчик.
        if game.setup is not None and len(game.players) != game.setup:
            if chat_id not in self._setup_warned:
                self._setup_warned.add(chat_id)
                await self._say(
                    bot, chat_id,
                    t(game.lang, "setup_warn_start", n=game.setup,
                      m=len(game.players)),
                )
            self._lobby_tasks[chat_id] = asyncio.create_task(
                self._lobby_watch(bot, chat_id))
            await self._clear_lobby_prompt(
                bot, chat_id,
                t(game.lang, "lobby_resume_need", n=game.setup))
            await self._refresh_lobby(bot, game)
            return t(game.lang, "setup_need_exact", n=game.setup)

        # 1. Тихая проверка ЛС (sendChatAction — без видимых сообщений).
        #    Без карточки игрок не сможет ходить ночью, поэтому недоступные
        #    выбывают ДО раздачи: колода и победные условия не ломаются.
        #    Сценарий реальный: ЛС закрылись между входом и стартом.
        dropped: list[sm.Player] = []
        for player in list(game.players):
            try:
                await bot.send_chat_action(player.user_id, "typing")
                player.dm_ok = True
            except (TelegramForbiddenError, TelegramBadRequest):
                # Постоянный отказ (ЛС закрыты/заблокированы) — выбывает.
                player.dm_ok = False
                dropped.append(player)
            except Exception as exc:
                # Сетевой сбой не должен выкидывать игрока: карточку
                # доставим отдельно, при неудаче есть /sm me.
                player.dm_ok = True
                logger.warning(
                    "senseimafia: dm probe failed for %s: %s",
                    player.user_id, exc)
        if dropped:
            names = ", ".join(_seat_label(p) for p in dropped)
            for player in dropped:
                sm.remove_player(game, player.user_id)  # фаза ещё LOBBY
            await self._say(
                bot, chat_id,
                t(game.lang, "begin_no_dm_chat", names=names),
            )
            await self._save(game)

        # 2. После проверки недостаточно игроков — набор продолжается.
        if len(game.players) < sm.MIN_PLAYERS:
            await self._say(
                bot, chat_id,
                t(game.lang, "begin_not_enough",
                  n=len(game.players), min=sm.MIN_PLAYERS),
            )
            # Вызывающие уже отменили старое окно набора — следим заново.
            self._lobby_tasks[chat_id] = asyncio.create_task(
                self._lobby_watch(bot, chat_id))
            await self._clear_lobby_prompt(
                bot, chat_id, t(game.lang, "begin_prompt_continue"))
            await self._refresh_lobby(bot, game)
            return t(game.lang, "begin_cancelled_min", min=sm.MIN_PLAYERS)

        # 3. Окно закрыто, роли разданы.
        await self._close_lobby_msg(
            bot, chat_id, t(game.lang, "lobby_roles_dealt"))
        await self._clear_lobby_prompt(
            bot, chat_id, t(game.lang, "begin_prompt_go"))
        sm.start_game(game, rng=self._rng)
        await self._save(game)

        for player in game.players:
            card = sm.role_card(player.role, player.lang)
            team = self._team_lines(game, player)
            text = t(player.lang, "role_dm_head",
                     seat=player.seat, card=card, team=team)
            await self._dm(bot, player.user_id, text)

        await self._say(
            bot, game.chat_id,
            t(game.lang, "chat_begin", n=len(game.players))
            .replace("NIGHT", sm.premium("🌙")),
        )
        self._event(game.chat_id).clear()
        self._tasks[game.chat_id] = asyncio.create_task(self._run(bot, game.chat_id))
        return t(game.lang, "game_started")

    def _team_lines(self, game: sm.Game, player: sm.Player) -> str:
        lang = player.lang
        role = player.role
        mates = [p for p in game.players
                 if p.user_id != player.user_id and p.role in sm.MAFIA_ROLES]
        if role is sm.Role.SHOGUN and mates:
            list_ = ", ".join(_seat_label(p) for p in mates)
            return t(lang, "team_shogun_ronins", list=list_)
        if role is sm.Role.RONIN:
            shogun = next((p for p in game.players if p.role is sm.Role.SHOGUN), None)
            others = [p for p in mates if p.role is sm.Role.RONIN]
            parts = []
            if shogun:
                parts.append(f"{sm.role_title(sm.Role.SHOGUN, lang)}: "
                             f"{_seat_label(shogun)}")
            if others:
                parts.append(
                    f"{sm.role_title(sm.Role.RONIN, lang)}: "
                    + ", ".join(_seat_label(p) for p in others))
            if parts:
                return t(lang, "team_ronin", parts="; ".join(parts))
        if role is sm.Role.SENSEI:
            keeper = next((p for p in game.players if p.role is sm.Role.KEEPER), None)
            if keeper:
                return t(lang, "team_keeper", seat=_seat_label(keeper))
        if role is sm.Role.KEEPER:
            sensei = next((p for p in game.players if p.role is sm.Role.SENSEI), None)
            if sensei:
                return t(lang, "team_sensei", seat=_seat_label(sensei))
        return ""

    async def _run(self, bot: Bot, chat_id: int,
                   resumed_stage: str | None = None) -> None:
        """Игровой цикл. ``resumed_stage`` — вход после рестарта Render:
        первая фаза уже в разгаре и возобновляется по снимку, а не с нуля.
        """
        game = self._games.get(chat_id)
        if game is None:
            return
        try:
            # Рестарт мог застать партию уже решённой (приговор применён,
            # но цикл не успел закрыть игру) — закрываем по свежему снимку.
            if game.winner is None:
                decided = sm.check_winner(game)
                if decided:
                    game.winner = decided
            if game.winner:
                await self._finish(bot, game)
                return
            if resumed_stage is not None and game.phase is sm.Phase.NIGHT:
                await self._announce_night(bot, game)  # переприглашаем всех
                await self._night_phase(bot, game)
                if not game.winner:
                    sm.begin_day(game)
                    # Этап пишется в тот же снимок, что и начало дня:
                    # иначе рестарт в этой микросекунде пропустил бы день.
                    game.day_stage = "discuss"
                    await self._save(game)
                    await self._day_phase(bot, game, stage="discuss")
            elif resumed_stage is not None and game.phase is sm.Phase.DAY:
                if resumed_stage and resumed_stage != "done":
                    await self._day_phase(bot, game, stage=resumed_stage)
                # stage "done" — день уже закрыт, уходим в ночь ниже
            while not game.winner:
                sm.begin_night(game)
                await self._save(game)
                await self._announce_night(bot, game)
                await self._night_phase(bot, game)
                if game.winner:
                    break
                sm.begin_day(game)
                # Этап — в тот же снимок, что и начало дня.
                game.day_stage = "discuss"
                await self._save(game)
                await self._day_phase(bot, game, stage="discuss")
            await self._finish(bot, game)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("senseimafia: game loop failed chat=%s", chat_id)
            await self._say(bot, chat_id,
                            t(getattr(game, "lang", "ru"), "loop_error"))
            await self._drop(chat_id, keep_game=False)

    # ------------------------------------------------------------------
    # Ночь
    # ------------------------------------------------------------------

    async def _announce_night(self, bot: Bot, game: sm.Game) -> None:
        self._clear_night_ui(game.chat_id)
        tm = self._tm(game)
        self._night_started[game.chat_id] = time.monotonic()
        alive = len(sm.alive_players(game))
        await self._say(
            bot, game.chat_id,
            t(game.lang, "night_announce", cycle=game.cycle, alive=alive,
              n=int(tm.night)).replace("NIGHT", sm.premium("🌙")),
        )
        for player in sm.alive_players(game):
            kind = sm.NIGHT_KIND_BY_ROLE.get(player.role)
            if kind is None:
                continue
            prompt = self._night_prompt(game, player, remaining=tm.night)
            if prompt is None:
                continue
            text, kb = prompt
            sent = await self._dm_msg(bot, player.user_id, text, kb)
            if sent is not None:
                self._night_msgs.setdefault(game.chat_id, {})[
                    player.user_id] = sent.message_id
                if player.role is sm.Role.SHOGUN:
                    self._shogun_msg[game.chat_id] = (player.user_id,
                                                      sent.message_id)
        # Ночной чат мафии: отдельное сообщение Сёгуна с советами
        # ронинов и Ниндзы (обновляется вживую, Ниндзя — без имени).
        shogun = next((p for p in sm.alive_players(game)
                       if p.role is sm.Role.SHOGUN), None)
        if shogun is not None:
            sent = await self._dm_msg(bot, shogun.user_id,
                                      self._advice_text(
                                          game, lang=shogun.lang))
            if sent is not None:
                self._advice_msg[game.chat_id] = sent.message_id

    def _advice_text(self, game: sm.Game, lang: str | None = None) -> str:
        """Советы мафии для Сёгуна: ронины поимённо, Ниндзя скрыт."""
        lang = lang or game.lang
        lines = [t(lang, "advice_head"), t(lang, "advice_live"), ""]
        advice: list[str] = []
        for uid, seat in game.ronin_proposals.items():
            rp = sm.player_by_user(game, uid)
            tp = sm.player_by_seat(game, seat)
            if rp is not None and tp is not None:
                advice.append(t(lang, "advice_ronin", a=rp.seat,
                                b=tp.seat, name=_esc(tp.label)))
        if game.ninja_fake:
            tp = sm.player_by_seat(game, game.ninja_fake)
            if tp is not None:
                advice.append(t(lang, "advice_ninja", seat=tp.seat,
                                name=_esc(tp.label)))
        lines += advice or [t(lang, "advice_none")]
        lines += ["", t(lang, "advice_footer")]
        return "\n".join(lines)

    async def _refresh_advice(self, bot: Bot, game: sm.Game) -> None:
        """Пересобрать сообщение советов Сёгуна (новый голос ронина/Ниндзы)."""
        mid = self._advice_msg.get(game.chat_id)
        if mid is None:
            return
        shogun = next((p for p in sm.alive_players(game)
                       if p.role is sm.Role.SHOGUN), None)
        if shogun is None:
            return
        await self._edit(bot, shogun.user_id, mid,
                         self._advice_text(game, lang=shogun.lang),
                         None)

    async def _night_tick(self, bot: Bot, game: sm.Game,
                          left: float) -> None:
        """Тик ночи: обновить «⏱ осталось» в незакрытых подсказках."""
        msgs = self._night_msgs.get(game.chat_id)
        if not msgs:
            return
        for uid, mid in list(msgs.items()):
            if uid in game.night:
                continue  # уже сходил — его подсказку не трогаем
            player = sm.player_by_user(game, uid)
            if player is None or not player.alive:
                continue
            prompt = self._night_prompt(game, player, remaining=left)
            if prompt is None:
                continue
            text, kb = prompt
            await self._edit(bot, uid, mid, text, kb)

    def _night_remaining(self, game: sm.Game) -> float | None:
        start = self._night_started.get(game.chat_id)
        if start is None:
            return None
        return max(0.0, self._tm(game).night
                   - (time.monotonic() - start))

    def _clear_night_ui(self, chat_id: int) -> None:
        self._drafts = {uid: d for uid, d in self._drafts.items()
                        if d[0] != chat_id}
        self._shogun_msg.pop(chat_id, None)
        self._night_started.pop(chat_id, None)
        self._night_msgs.pop(chat_id, None)
        self._advice_msg.pop(chat_id, None)

    async def _night_phase(self, bot: Bot, game: sm.Game) -> None:
        chat_id = game.chat_id
        tm = self._tm(game)
        started = time.monotonic()

        def early() -> bool:
            if sm.night_complete(game):
                return True
            required = sm.night_required(game)
            unacted = required - set(game.night)
            if not unacted:
                return False
            # >2/3 ночи без действия — автопропуск, фаза не ждёт.
            if time.monotonic() - started < tm.night * 2 / 3:
                return False
            game.afk.update(unacted)
            logger.info("senseimafia: night AFK chat=%s users=%s",
                        chat_id, sorted(unacted))
            return True

        await self._wait(chat_id, tm.night, early,
                         grace=tm.night_grace,
                         on_tick=lambda left: self._night_tick(
                             bot, game, left))
        # Никто не сходил вообще (обязательные есть) — все AFK: стоп.
        # Сообщение и финал (роспись, снимок) — через _finish по note.
        required = sm.night_required(game)
        if required and not game.night:
            game.afk.update(required)
            logger.info("senseimafia: night all-AFK chat=%s", chat_id)
            game.winner = sm.WinnerInfo(
                alignment=None, winners=[], draw=True,
                note=t(game.lang, "afk_pause"))
            return
        result = sm.resolve_night(game, rng=self._rng)
        await self._deliver_events(bot, game, result)
        await self._announce_night_results(bot, game, result)
        # Последнее слово погибших утром (окно живёт в этой же задаче).
        if result.deaths:
            await self._last_words_window(
                bot, game, [d.user_id for d in result.deaths])
        winner = sm.check_winner(game)
        if winner:
            game.winner = winner

    def _night_prompt(self, game: sm.Game, player: sm.Player,
                      remaining: float | None = None
                      ) -> tuple[str, InlineKeyboardMarkup] | None:
        kind = sm.NIGHT_KIND_BY_ROLE.get(player.role)
        if kind is None:
            return None
        code = CODE_BY_KIND[kind]
        lang = player.lang
        title = kind_title(kind, lang)
        lines = [f"{title}", ""]
        if remaining is not None:
            lines += [t(lang, "night_left", n=max(0, int(remaining))), ""]
        # Ночной чат мафии: состав (без Ниндзы), живые и кандидаты —
        # приходит каждому мафиози в начале ночи.
        if player.role in (sm.Role.SHOGUN, sm.Role.RONIN, sm.Role.NINJA):
            mafia = [p for p in sm.alive_players(game)
                     if p.role in sm.MAFIA_ROLES]
            cands = [p for p in sm.alive_players(game)
                     if p.role not in sm.MAFIA_ROLES]
            lines += [
                t(lang, "night_mafia_roster",
                  list=", ".join(_seat_label(p) for p in mafia) or "—"),
                t(lang, "night_alive",
                  list=", ".join(_seat_label(p)
                                 for p in sm.alive_players(game))),
                t(lang, "night_cands",
                  list=", ".join(_seat_label(p) for p in cands) or "—"),
                "",
            ]

        # Текущий ход виден всегда: после перезапуска Render подсказки
        # перевыпускаются, игрок должен понимать, что уже принято.
        action = game.night.get(player.user_id)
        if action is not None:
            if action.kind is sm.NightKind.NINJA and action.target == 0:
                choice = t(lang, "night_abstain_choice")
            elif action.target:
                target = sm.player_by_seat(game, action.target)
                choice = (_seat_label(target) if target
                          else f"#{action.target}")
            else:
                choice = "—"
            lines += [
                sm.premium("✅") + " "
                + t(lang, "night_your_move", choice=choice),
                "",
            ]

        if player.role is sm.Role.KATANA_MASTER:
            roster = ", ".join(_seat_label(p) for p in sm.alive_players(game))
            lines += [t(lang, "night_full_roster"), roster, ""]
        if player.role in (sm.Role.SHOGUN, sm.Role.RONIN, sm.Role.NINJA):
            tally = sm.shogun_tally(game, lang)
            if tally:
                lines += [t(lang, "night_tally_head"), *tally, ""]
            else:
                lines += [t(lang, "night_tally_none"), ""]
        if player.role is sm.Role.NINJA:
            lines += [t(lang, "night_ninja_note"), ""]

        rows: list[list[InlineKeyboardButton]] = []
        row: list[InlineKeyboardButton] = []
        # Текущий выбор подсвечен ✅ прямо на кнопке — видно и после
        # восстановления игры, и при повторном открытии подсказки.
        chosen = action.target if action is not None else None
        for target in sm.alive_players(game):
            mark = "✅ " if chosen == target.seat else ""
            row.append(InlineKeyboardButton(
                text=f"{mark}#{target.seat} {target.label}"[:64],
                callback_data=f"sm:{game.chat_id}:{code}:{target.seat}",
            ))
            if len(row) == 2:
                rows.append(row)
                row = []
        if row:
            rows.append(row)
        if player.role is sm.Role.NINJA:
            abstain_mark = "✅ " if chosen == 0 else ""
            rows.append([InlineKeyboardButton(
                text=f"{abstain_mark}{t(lang, 'btn_abstain')}",
                callback_data=f"sm:{game.chat_id}:{code}:0")])
        if not rows:
            return None
        return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=rows)

    async def _deliver_events(self, bot: Bot, game: sm.Game,
                              result: sm.NightResult) -> None:
        for event in result.events:
            uid = event.user_id
            p = event.payload
            recipient = sm.player_by_user(game, uid)
            lang = recipient.lang if recipient is not None else game.lang
            if event.kind == "blocked":
                await self._dm(
                    bot, uid, sm.premium("🌙") + " "
                    + t(lang, "ev_blocked"))
            elif event.kind == "check_result":
                await self._dm(
                    bot, uid,
                    t(lang, "ev_check", target=p["target"],
                      seat=p["seat"], shown=p["shown"]),
                )
            elif event.kind == "keeper_log":
                log = p.get("log") or []
                if log:
                    rows = [
                        t(lang, "ev_keeper_log_row", cycle=e.cycle,
                          name=e.target_name, seat=e.target_seat,
                          shown=e.shown)
                        for e in log
                    ]
                    text = t(lang, "ev_keeper_log_head") + "\n" + "\n".join(rows)
                else:
                    text = t(lang, "ev_keeper_log_empty")
                await self._dm(bot, uid, text)
            elif event.kind == "origami":
                await self._dm(
                    bot, uid,
                    t(lang, "ev_origami", text=_esc(p["text"])),
                )
            elif event.kind == "vassal_intel":
                await self._dm(
                    bot, uid,
                    t(lang, "ev_vassal", role=p["role"], emoji=p["emoji"],
                      seat=p["seat"], name=_esc(p["shogun"])),
                )
            elif event.kind == "kill_blocked":
                key = ("ev_kill_geisha" if p.get("reason") == "geisha"
                       else "ev_kill_samurai")
                await self._dm(bot, uid, t(lang, key))
            elif event.kind == "ninja_view":
                rows = "\n".join(p.get("lines") or [])
                await self._dm(bot, uid, t(lang, "ev_ninja_view", rows=rows))
            elif event.kind == "shogun_promoted":
                await self._dm(bot, uid, t(lang, "ev_shogun_promoted"))
                # Ронины должны знать нового главу.
                for mate in sm.alive_players(game):
                    if mate.role is sm.Role.RONIN and mate.user_id != uid:
                        await self._dm(
                            bot, mate.user_id,
                            t(lang, "ev_shogun_died", seat=p["seat"],
                              name=_esc(p["name"])),
                        )
            elif event.kind == "keeper_promoted":
                await self._dm(bot, uid, t(lang, "ev_keeper_promoted"))

    async def _announce_night_results(self, bot: Bot, game: sm.Game,
                                      result: sm.NightResult) -> None:
        lang = game.lang
        lines = [sm.premium("☀️") + " "
                 + t(lang, "night_results_head", cycle=game.cycle)]
        if result.deaths:
            for death in result.deaths:
                role = death.original_role or death.role
                spec = sm.ROLE_SPECS.get(role) if role else None
                who = f"#{death.seat} {_esc(death.name)}"
                if spec:
                    title = sm.spec_field(spec, "title", lang) or spec.title
                    role_part = t(lang, "night_results_role",
                                  emoji=spec.emoji, title=title)
                else:
                    role_part = ""
                cause = t(lang, f"cause_{death.cause}") if death.cause in (
                    "shogun", "katana", "retaliation", "lynch", "duel"
                ) else t(lang, "cause_default")
                cause_emoji = sm.premium(CAUSE_EMOJI.get(death.cause, "💀"))
                lines.append(
                    t(lang, "night_results_death", who=who, role=role_part,
                      cause_emoji=cause_emoji, cause=cause))
        else:
            lines.append(t(lang, "night_results_peace"))
        lines.append("")
        lines.append(t(lang, "night_results_discuss"))
        await self._say(bot, game.chat_id, "\n".join(lines))

    # ------------------------------------------------------------------
    # День: Монах, голосование, вето
    # ------------------------------------------------------------------

    async def _day_phase(self, bot: Bot, game: sm.Game,
                         stage: str = "discuss") -> None:
        """День из четырёх этапов: discuss → monk → vote → veto.

        Текущий этап пишется в снимок — после рестарта Render день
        возобновляется с того же места, а не начинается заново.
        """
        # 0. Обсуждение: живые жмут «Готов голосовать», досрочно — когда
        #    готовы все (кнопка в чате, готовность в снимке).
        if stage == "discuss":
            game.day_stage = "discuss"
            await self._save(game)
            await self._discuss_step(bot, game)
            stage = "monk"

        # 1. Монах выбирает защиту до открытия голосования.
        if stage == "monk":
            game.day_stage = "monk"
            await self._save(game)
            await self._monk_step(bot, game)
            stage = "vote"

        # 2. Голосование.
        if stage == "vote":
            game.day_stage = "vote"
            await self._save(game)
            await self._vote_step(bot, game)
            if game.winner is not None:
                return  # «все AFK» — партия остановлена на голосовании
            game.day_stage = "veto"
            await self._save(game)
            stage = "veto"

        # 3. Подсчёт, вето и приговор. Голоса в снимке сохраняются,
        # поэтому tally пересчитывается — так день переживает рестарт
        # посреди окна вето.
        tally = sm.tally_votes(game)
        await self._resolve_day(bot, game, tally)

    # ------------------------------------------------------------------
    # Обсуждение (новый этап дня перед Монахом и голосованием)
    # ------------------------------------------------------------------

    def _discuss_text(self, game: sm.Game, closed: bool = False) -> str:
        alive = sm.alive_players(game)
        ready = sum(1 for p in alive if p.user_id in game.discuss_ready)
        tm = self._tm(game)
        lang = game.lang
        if closed:
            return t(lang, "discuss_closed", ready=ready,
                     total=len(alive))
        # Живой остаток: дедлайн ставит _discuss_step, тики его показывают.
        deadline = self._discuss_deadline.get(game.chat_id)
        if deadline is not None:
            left = max(0.0, deadline - time.monotonic())
            time_part = t(lang, "discuss_left", n=int(left))
        else:
            time_part = t(lang, "discuss_secs", n=int(tm.discuss))
        return (
            t(lang, "discuss_head", time=time_part, ready=ready,
              total=len(alive)) + "\n" + t(lang, "discuss_body")
        )

    def _discuss_kb(self, game: sm.Game) -> InlineKeyboardMarkup:
        return InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(
                text=t(game.lang, "btn_ready_vote"),
                callback_data=f"sm:{game.chat_id}:g:0")]])

    async def _discuss_step(self, bot: Bot, game: sm.Game) -> None:
        chat_id = game.chat_id
        tm = self._tm(game)
        self._discuss_deadline[chat_id] = time.monotonic() + tm.discuss
        msg_id = await self._say(bot, chat_id, self._discuss_text(game),
                                 self._discuss_kb(game))
        if msg_id:
            self._discuss_msg[chat_id] = msg_id

        def all_ready() -> bool:
            return all(p.user_id in game.discuss_ready
                       for p in sm.alive_players(game))

        try:
            # Тики обновляют остаток в окне (и кнопка «готовы» зовёт
            # _refresh_discuss — текст один и тот же, дедлайн общий).
            await self._wait(chat_id, tm.discuss, all_ready,
                             on_tick=lambda _left: self._refresh_discuss(
                                 bot, game),
                             tick=self._discuss_tick)
        finally:
            self._discuss_deadline.pop(chat_id, None)
        msg_id = self._discuss_msg.pop(chat_id, None)
        if msg_id:
            await self._edit(bot, chat_id, msg_id,
                             self._discuss_text(game, closed=True), None)

    async def _refresh_discuss(self, bot: Bot, game: sm.Game) -> None:
        """Обновить счётчик «готовы: N/M» в окне обсуждения."""
        mid = self._discuss_msg.get(game.chat_id)
        if mid is None:
            return
        await self._edit(bot, game.chat_id, mid,
                         self._discuss_text(game),
                         self._discuss_kb(game))

    def _monk_text(self, game: sm.Game,
                   remaining: float | None = None,
                   lang: str | None = None) -> str:
        lang = lang or game.lang
        time_part = (t(lang, "monk_left", n=max(0, int(remaining)))
                     if remaining is not None
                     else t(lang, "monk_window",
                            n=int(self._tm(game).monk)))
        return t(lang, "monk_text", cycle=game.cycle,
                 lock=sm.premium("🔒"), time=time_part)

    async def _refresh_monk(self, bot: Bot, game: sm.Game,
                            remaining: float) -> None:
        mid = self._monk_msg.get(game.chat_id)
        if mid is None:
            return
        monk = next((p for p in sm.alive_players(game)
                     if p.role is sm.Role.MONK), None)
        if monk is None:
            return
        candidates = sm.monk_candidates(game)
        rows: list[list[InlineKeyboardButton]] = []
        row: list[InlineKeyboardButton] = []
        for target in candidates:
            row.append(InlineKeyboardButton(
                text=f"#{target.seat} {target.label}"[:64],
                callback_data=f"sm:{game.chat_id}:w:{target.seat}"))
            if len(row) == 2:
                rows.append(row)
                row = []
        if row:
            rows.append(row)
        await self._edit(
            bot, monk.user_id, mid,
            self._monk_text(game, remaining=remaining,
                            lang=monk.lang),
            InlineKeyboardMarkup(inline_keyboard=rows))

    async def _monk_step(self, bot: Bot, game: sm.Game) -> None:
        chat_id = game.chat_id
        monk = next((p for p in sm.alive_players(game)
                     if p.role is sm.Role.MONK), None)
        if monk is not None and game.monk_protected is None:
            candidates = sm.monk_candidates(game)
            if candidates:
                rows: list[list[InlineKeyboardButton]] = []
                row: list[InlineKeyboardButton] = []
                for target in candidates:
                    row.append(InlineKeyboardButton(
                        text=f"#{target.seat} {target.label}"[:64],
                        callback_data=f"sm:{chat_id}:w:{target.seat}"))
                    if len(row) == 2:
                        rows.append(row)
                        row = []
                if row:
                    rows.append(row)
                kb = InlineKeyboardMarkup(inline_keyboard=rows)
                sent = await self._dm_msg(
                    bot, monk.user_id,
                    self._monk_text(game,
                                    remaining=self._tm(game).monk,
                                    lang=monk.lang),
                    kb,
                )
                if sent is not None:
                    self._monk_msg[chat_id] = sent.message_id
                    self._monk_deadline[chat_id] = (
                        time.monotonic() + self._tm(game).monk)
                    try:
                        await self._wait(
                            chat_id, self._tm(game).monk,
                            lambda: game.monk_protected is not None,
                            on_tick=lambda left: self._refresh_monk(
                                bot, game, left),
                            tick=self._monk_tick)
                    finally:
                        self._monk_deadline.pop(chat_id, None)
                        mid = self._monk_msg.pop(chat_id, None)
                        if mid is not None:
                            chosen = sm.player_by_seat(
                                game, game.monk_protected) \
                                if game.monk_protected else None
                            lang = monk.lang
                            tail = (
                                t(lang, "monk_closed_protected",
                                  seat=chosen.seat,
                                  name=_esc(chosen.label))
                                if chosen else t(lang,
                                                 "monk_closed_noanswer"))
                            await self._edit(
                                bot, monk.user_id, mid,
                                t(lang, "monk_closed",
                                  cycle=game.cycle) + tail, None)

    async def _vote_step(self, bot: Bot, game: sm.Game) -> None:
        """Публикует бюллетень, ждёт голосов, закрывает голосование."""
        chat_id = game.chat_id
        kb = self._vote_kb(game)
        tally_text = self._tally_text(game, None)
        self._vote_deadline[chat_id] = (
            time.monotonic() + self._tm(game).vote)
        vote_msg = await self._say(
            bot, chat_id,
            t(game.lang, "vote_open", lock=sm.premium("🔒"),
              tally=tally_text),
            kb,
        )
        if vote_msg:
            self._vote_msg[chat_id] = vote_msg

        alive_ids = [p.user_id for p in sm.alive_players(game)]

        def all_voted() -> bool:
            return all(uid in game.votes for uid in alive_ids)

        try:
            # Живой остаток в бюллетене: тики и каждый голос перерисовывают
            # заголовок «осталось N сек» из общего дедлайна.
            await self._wait(chat_id, self._tm(game).vote, all_voted,
                             grace=self._tm(game).vote_grace,
                             on_tick=lambda _left: self._refresh_vote(
                                 bot, game),
                             tick=self._vote_tick)
        finally:
            self._vote_deadline.pop(chat_id, None)

        # AFK: не проголосовавшие — в флаги (лог + /sm status).
        non_voters = [uid for uid in alive_ids if uid not in game.votes]
        if non_voters:
            game.afk.update(non_voters)
            logger.info("senseimafia: vote AFK chat=%s users=%s",
                        chat_id, non_voters)
            await self._save(game)
        if not game.votes:
            # Никто не голосовал — активности нет: стоп, ничья.
            # Сообщение «⏸ …» выходит из _finish по note (одно сообщение).
            logger.info("senseimafia: vote all-AFK chat=%s", chat_id)
            game.winner = sm.WinnerInfo(
                alignment=None, winners=[], draw=True,
                note=t(game.lang, "afk_pause"))
            vote_msg = self._vote_msg.pop(chat_id, None)
            if vote_msg:
                await self._edit(
                    bot, chat_id, vote_msg,
                    t(game.lang, "vote_closed0"), None)
            return

        # 3. Подсчёт и итог.
        tally = sm.tally_votes(game)
        final_text = self._tally_text(game, tally, closed=True)
        vote_msg = self._vote_msg.pop(chat_id, None)
        if vote_msg:
            await self._edit(bot, chat_id, vote_msg, final_text)

    async def _resolve_day(self, bot: Bot, game: sm.Game,
                           tally: sm.Tally) -> None:
        """Вето Даймё (если применимо), приговор и публикация результата."""
        chat_id = game.chat_id
        veto_used = False
        if tally.top_seat is not None:
            target = sm.player_by_seat(game, tally.top_seat)
            daimyo = next((p for p in sm.alive_players(game)
                           if p.role is sm.Role.DAIMYO and not p.veto_used), None)
            if target is not None and daimyo is not None:
                self._veto_answer.pop(chat_id, None)
                offered = await self._dm(
                    bot, daimyo.user_id,
                    t(daimyo.lang, "veto_offer", seat=target.seat,
                      name=_esc(target.label),
                      n=int(self._tm(game).veto)),
                    InlineKeyboardMarkup(inline_keyboard=[[
                        InlineKeyboardButton(
                            text=t(daimyo.lang, "btn_veto_yes"),
                            callback_data=f"sm:{chat_id}:t:1"),
                        InlineKeyboardButton(
                            text=t(daimyo.lang, "btn_veto_no"),
                            callback_data=f"sm:{chat_id}:t:0"),
                    ]]),
                )
                if offered:
                    await self._wait(
                        chat_id, self._tm(game).veto,
                        lambda: chat_id in self._veto_answer)
                veto_used = self._veto_answer.pop(chat_id, False)

        lines: list[str] = []
        deaths: list[sm.Death] = []
        lang = game.lang
        if tally.top_seat is None:
            if tally.tied:
                lines.append(t(lang, "day_tie"))
            else:
                lines.append(t(lang, "day_noresult"))
        elif veto_used:
            ok, _msg = sm.apply_veto(game, daimyo.user_id)
            if ok:
                lines.append(t(lang, "day_veto", seat=tally.top_seat))
            else:
                veto_used = False
        if not veto_used and tally.top_seat is not None:
            deaths = sm.apply_lynch(game, tally.top_seat, rng=self._rng)
            for death in deaths:
                role = death.original_role or death.role
                spec = sm.ROLE_SPECS.get(role) if role else None
                if spec:
                    title = sm.spec_field(spec, "title", lang) or spec.title
                    role_part = (f" — {spec.emoji} <b>{title}</b>")
                else:
                    role_part = ""
                lines.append(
                    t(lang, "day_lynched", seat=death.seat,
                      name=_esc(death.name), role=role_part)
                )
        # День закрыт: снимок без этапа — после рестарта здесь начинается ночь.
        game.day_stage = ""
        await self._save(game)
        await self._say(bot, chat_id, "\n".join(lines))

        # Последнее слово казнённого (окно живёт в игровой задаче).
        if deaths:
            await self._last_words_window(
                bot, game, [d.user_id for d in deaths])

        winner = sm.check_winner(game)
        if winner:
            game.winner = winner

    def _vote_kb(self, game: sm.Game) -> InlineKeyboardMarkup:
        rows: list[list[InlineKeyboardButton]] = []
        row: list[InlineKeyboardButton] = []
        for target in sm.alive_players(game):
            # Защищённого Монахом показываем с 🔒: кнопка раньше просто
            # отсутствовала, и это «спамило» информацию о защите.
            if target.seat == game.monk_protected:
                text = f"🔒 #{target.seat} {target.label}"
            else:
                text = f"#{target.seat} {target.label}"
            row.append(InlineKeyboardButton(
                text=text[:64],
                callback_data=f"sm:{game.chat_id}:v:{target.seat}"))
            if len(row) == 2:
                rows.append(row)
                row = []
        if row:
            rows.append(row)
        rows.append([InlineKeyboardButton(
            text=t(game.lang, "btn_abstain_short"),
            callback_data=f"sm:{game.chat_id}:a:0")])
        return InlineKeyboardMarkup(inline_keyboard=rows)

    def _tally_text(self, game: sm.Game, tally: sm.TallyResult | None,
                    closed: bool = False) -> str:
        alive_players = sm.alive_players(game)
        alive = len(alive_players)
        voted = sum(1 for p in alive_players if p.user_id in game.votes)
        lang = game.lang
        if tally is None or not tally.counts:
            body = t(lang, "tally_none")
        else:
            rows = sorted(tally.counts.items(), key=lambda kv: (-kv[1], kv[0]))
            parts = []
            for seat, cnt in rows:
                owner = sm.player_by_seat(game, seat)
                if owner is not None:
                    bar = "▓" * min(cnt, 20)
                    parts.append(t(lang, "tally_row", seat=seat,
                                  name=_esc(owner.label), n=cnt, bar=bar))
            body = "\n".join(parts) or t(lang, "tally_none")
            if tally.abstain:
                body += "\n" + t(lang, "tally_abstain",
                                  n=len(tally.abstain))
        if closed:
            header = (sm.premium("📋") + " "
                      + t(lang, "tally_header_open", voted=voted,
                          alive=alive))
        else:
            header = t(lang, "tally_header_live", voted=voted, alive=alive)
            deadline = self._vote_deadline.get(game.chat_id)
            if deadline is not None:
                left = max(0, int(deadline - time.monotonic()))
                header += t(lang, "tally_left", n=left)
        return f"{header}\n{body}"

    async def _refresh_vote(self, bot: Bot, game: sm.Game) -> None:
        """Тик голосования: перерисовать бюллетень с живым остатком."""
        mid = self._vote_msg.get(game.chat_id)
        if mid is None:
            return
        await self._edit(
            bot, game.chat_id, mid,
            t(game.lang, "vote_running")
            + self._tally_text(game, sm.tally_votes(game)),
            self._vote_kb(game))

    # ------------------------------------------------------------------
    # Последнее слово (окно для умерших; живёт в игровой задаче _run)
    # ------------------------------------------------------------------

    async def _last_words_window(self, bot: Bot, game: sm.Game,
                                 dead_uids: list[int]) -> None:
        """Окно последнего слова для только что умерших.

        Окно — await внутри существующей игровой задачи, новых фоновых
        задач нет; закрывается досрочно, когда все написали (или молчат
        до таймера). После закрытия мёртвым в чате больше не писать.
        """
        chat_id = game.chat_id
        uids = list(dict.fromkeys(
            u for u in dead_uids
            if sm.player_by_user(game, u) is not None))
        if not uids:
            return
        tm = self._tm(game)
        state: dict = {
            "allowed": set(uids), "used": set(),
            "deadline": time.monotonic() + tm.last_words,
        }
        self._last_words[chat_id] = state
        mentions = ", ".join(
            _esc(sm.player_by_user(game, u).mention()) for u in uids)
        await self._say(
            bot, chat_id,
            t(game.lang, "last_words_head", n=int(tm.last_words),
              mentions=mentions),
        )
        await self._wait(
            chat_id, tm.last_words,
            lambda: state["used"] >= state["allowed"])
        self._last_words.pop(chat_id, None)
        logger.info("senseimafia: last words closed chat=%s used=%s",
                    chat_id, sorted(state["used"]))

    async def handle_dead_message(self, bot: Bot, message: Message) -> None:
        """Сообщение мёртвого в игровом чате.

        В окне последнего слова — репост с префиксом «💬 Последнее
        слово»; всё остальное — тихое удаление (мёртвым молчать, живут
        наблюдением в ЛС /sm status).
        """
        chat_id = message.chat.id
        user = message.from_user
        if user is None:
            return
        game = self._games.get(chat_id)
        if game is None:
            return
        player = sm.player_by_user(game, user.id)
        if player is None or player.alive:
            return  # не наш игрок или живой — фильтр не должен был пустить
        text = (message.text or "").strip()
        state = self._last_words.get(chat_id)
        try:
            await message.delete()
        except Exception as exc:
            logger.debug("senseimafia: dead msg delete failed: %s", exc)
        if (state is not None and user.id in state["allowed"]
                and user.id not in state["used"] and text):
            state["used"].add(user.id)
            body = _esc(text[:3500])
            await self._say(
                bot, chat_id,
                t(game.lang, "last_words_echo",
                  name=_esc(player.mention()), body=body))
            self._signal(chat_id)

    # ------------------------------------------------------------------
    # Финал и статистика
    # ------------------------------------------------------------------

    async def _finish(self, bot: Bot, game: sm.Game) -> None:
        winner = game.winner
        if winner is None:
            winner = sm.check_winner(game) or sm.WinnerInfo(
                alignment=None, winners=[], draw=True)
            game.winner = winner
        game.phase = sm.Phase.ENDED

        lang = game.lang
        if winner.draw:
            if winner.note:
                # Остановка за неактивность: игра не считается сыгранной.
                head = t(lang, "finish_draw_afk", note=winner.note)
            else:
                head = t(lang, "finish_draw")
        elif winner.town_won:
            head = t(lang, "finish_town")
        else:
            head = t(lang, "finish_mafia")
        parts = []
        for uid in winner.winners:
            p = sm.player_by_user(game, uid)
            if p is None:
                continue
            role = p.original_role or p.role
            emoji = sm.ROLE_SPECS[role].emoji if role else ""
            parts.append(f"{_seat_label(p)} {emoji}".strip())
        names = ", ".join(parts) or "—"
        # Прозрачность: кого отмечали AFK за партию (кроме AFK-остановки —
        # там это и есть причина финиша, она уже в заголовке).
        afk_line = ""
        if game.afk and not winner.note:
            seats = [f"#{p.seat}" for p in game.players
                     if p.user_id in game.afk]
            if seats:
                afk_line = "\n" + t(lang, "finish_afk",
                                     seats=", ".join(seats))
        new_game_btn = t(lang, "btn_new_game")
        kb = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(
                text=new_game_btn,
                callback_data=f"sm:{game.chat_id}:e:0")]])
        await self._say(
            bot, game.chat_id,
            f"{head}\n\n{t(lang, 'finish_winners', names=names)}\n\n"
            f"<b>{t(lang, 'finish_roster')}</b>\n{sm.roster_text(game)}"
            f"{afk_line}\n\n"
            + t(lang, "finish_stats", btn=new_game_btn),
            kb,
        )
        if not winner.note:
            # AFK-остановка — партия не сыграна: статистику не пишем.
            await self._record_stats(game, set(winner.winners))
        await self._delete_snapshot(game.chat_id)
        await self._drop(game.chat_id, keep_game=True)

    async def _record_stats(self, game: sm.Game, winners: set[int]) -> None:
        if self.db is None:
            return
        # Один round-trip на всю роспись: M0 читает/пишет «на вес золота».
        ops = []
        for player in game.players:
            role = player.original_role or player.role
            ops.append(UpdateOne(
                {"_id": player.user_id},
                {
                    "$inc": {
                        "games": 1,
                        "wins": 1 if player.user_id in winners else 0,
                        f"roles.{role.value if role else 'unknown'}": 1,
                    },
                    "$set": {
                        "name": player.name,
                        "username": player.username or "",
                    },
                },
                upsert=True,
            ))
        try:
            await self.db.senseimafia_stats.bulk_write(ops)
        except Exception as exc:
            logger.warning("senseimafia: stats update failed: %s", exc)

    async def top_text(self, lang: str = DEFAULT_LANG) -> str:
        # Короткий TTL-кэш на язык: /sm top спамят, а Mongo M0 читать «на
        # вес золота» (docs/free-tier-scaling.md). Ошибки не кэшируем.
        now = time.monotonic()
        cached = self._top_cache.get(lang)
        if cached is not None and now < cached[0]:
            return cached[1]
        if self.db is None:
            return t(lang, "top_unavailable")
        try:
            cursor = self.db.senseimafia_stats.find(
                {"games": {"$gt": 0}}).sort("wins", -1).limit(10)
            docs = await cursor.to_list(length=10)
        except Exception as exc:
            logger.warning("senseimafia: top failed: %s", exc)
            return t(lang, "top_unavailable")
        if not docs:
            return t(lang, "top_empty")
        lines = [t(lang, "top_head")]
        medals = {1: sm.premium("🥇"), 2: sm.premium("🥈"),
                  3: sm.premium("🥉")}
        for i, doc in enumerate(docs, start=1):
            name = doc.get("username") or doc.get("name") or str(doc.get("_id"))
            prefix = f"@{_esc(name)}" if doc.get("username") else _esc(name)
            place = medals.get(i, f"{i}.")
            lines.append(
                t(lang, "top_row", place=place, name=prefix,
                  wins=doc.get("wins", 0), games=doc.get("games", 0))
            )
        text = "\n".join(lines)
        self._top_cache[lang] = (now + TOP_CACHE_TTL_SECONDS, text)
        return text

    # ------------------------------------------------------------------
    # Статус / стоп / выход из сервиса
    # ------------------------------------------------------------------

    @staticmethod
    def _stage_title(stage: str, lang: str) -> str:
        """Название этапа дня для статуса и /sm me (общее для обоих)."""
        return {
            "discuss": t(lang, "stage_discuss"),
            "monk": t(lang, "stage_monk"),
            "vote": t(lang, "stage_vote"),
            "veto": t(lang, "stage_veto"),
            "": t(lang, "stage_tally"),
        }.get(stage, t(lang, "stage_vote_fallback"))

    def status_text(self, chat_id: int, lang: str | None = None) -> str:
        game = self._games.get(chat_id)
        if game is None:
            return t(lang or DEFAULT_LANG, "status_none")
        lang = lang or game.lang
        if game.phase is sm.Phase.DAY:
            stage = self._stage_title(game.day_stage, lang)
            phase_title = sm.premium("☀️") + " " + t(
                lang, "phase_day_fmt", cycle=game.cycle, stage=stage)
        else:
            phase_title = {
                sm.Phase.LOBBY: sm.premium("📋") + " " + t(lang, "phase_lobby"),
                sm.Phase.NIGHT: sm.premium("🌙") + " " + t(
                    lang, "phase_night", cycle=game.cycle),
                sm.Phase.DAY: sm.premium("☀️") + " " + t(
                    lang, "phase_day", cycle=game.cycle),
                sm.Phase.ENDED: sm.premium("🏁") + " " + t(lang, "phase_ended"),
            }[game.phase]
            if game.phase is sm.Phase.LOBBY:
                if chat_id in self._lobby_prompt:
                    phase_title += t(lang, "lobby_prompt_note")
                else:
                    win = self._lobby_window.get(chat_id)
                    if win is not None:
                        left = max(0.0, win[1] - (time.time() - win[0]))
                        phase_title += t(lang, "lobby_left_note",
                                         fmt=_fmt_duration(left, lang))
                if game.setup is not None:
                    phase_title += t(
                        lang, "lobby_table_note", n=game.setup,
                        maf=sm.setup_mafia_count(game.setup))
                if game.quick:
                    phase_title += t(lang, "lobby_quick_note")
        players = ", ".join(_seat_label(p)
                            for p in game.players) or "—"
        alive = len(sm.alive_players(game))
        # Наблюдательская сводка — только из памяти, без запросов:
        # погибшие видят прогресс, но не роли живых.
        extra = ""
        if game.phase is sm.Phase.NIGHT:
            pending = sorted(sm.night_required(game) - set(game.night))
            if pending:
                names = [
                    _seat_label(p) for p in game.players
                    if p.user_id in pending
                ]
                extra = t(lang, "night_waiting", names=", ".join(names))
            else:
                extra = t(lang, "night_all_done")
        elif game.phase is sm.Phase.DAY and game.day_stage == "vote":
            alive_ids = [p.user_id for p in sm.alive_players(game)]
            voted = sum(1 for uid in alive_ids if uid in game.votes)
            extra = t(lang, "status_voted", voted=voted,
                      alive=len(alive_ids))
            tally = sm.tally_votes(game)
            if tally.counts:
                seat, cnt = max(tally.counts.items(), key=lambda kv: kv[1])
                owner = sm.player_by_seat(game, seat)
                if owner is not None:
                    extra += t(lang, "status_leads",
                               name=_esc(owner.label), n=cnt)
        if chat_id in self._last_words:
            lw = self._last_words[chat_id]
            if "deadline" in lw:
                lw_left = max(0, int(lw["deadline"] - time.monotonic()))
                extra += t(lang, "lw_active_left", n=lw_left)
            else:
                extra += t(lang, "lw_active")
        if game.afk:
            afk_seats = [
                f"#{p.seat}" for p in game.players if p.user_id in game.afk
            ]
            if afk_seats:
                extra += t(lang, "afk_seats", seats=", ".join(afk_seats))
        return t(lang, "status_head", phase=phase_title,
                 n=len(game.players), alive=alive, players=players) \
            + extra

    def find_user_game(self, user_id: int) -> sm.Game | None:
        """Партия, в которой участвует игрок (для /sm me и статуса из ЛС)."""
        for game in self._games.values():
            if any(p.user_id == user_id for p in game.players):
                return game
        return None

    def _my_phase_line(self, game: sm.Game, lang: str | None = None) -> str:
        lang = lang or game.lang
        if game.phase is sm.Phase.LOBBY:
            return t(lang, "me_in_lobby")
        if game.phase is sm.Phase.ENDED:
            return t(lang, "me_ended")
        if game.phase is sm.Phase.NIGHT:
            return t(lang, "me_night", cycle=game.cycle)
        stage = self._stage_title(game.day_stage, lang)
        return t(lang, "me_day", cycle=game.cycle, stage=stage)

    async def send_my_role(self, bot: Bot, user_id: int,
                           lang: str | None = None) -> str:
        """Повторно отправить карточку роли в ЛС (/sm me)."""
        game = self.find_user_game(user_id)
        player = (sm.player_by_user(game, user_id)
                  if game is not None else None)
        if player is None:
            return t(lang or DEFAULT_LANG, "me_none")
        lang = player.lang
        if player.role is None:
            return t(lang, "me_in_lobby_wait")
        card = sm.role_card(player.role, lang)
        team = self._team_lines(game, player)
        alive_note = "" if player.alive else t(lang, "me_out")
        text = (
            t(lang, "me_card_head", seat=player.seat, alive=alive_note)
            + f"\n\n{card}{team}\n\n"
            + self._my_phase_line(game, lang)
        )
        ok = await self._dm(bot, user_id, text)
        if not ok:
            return t(lang, "me_dm_fail")
        return sm.premium("✅") + " " + t(lang, "me_card_sent")

    def status_for_user(self, user_id: int,
                        lang: str | None = None) -> str:
        """Статус партии игрока — работает из ЛС бота.

        В ЛС (ответ не виден чату) добавляем персональные строки: своя
        роль и шанс написать последнее слово — без лишних команд.
        """
        game = self.find_user_game(user_id)
        if game is None:
            return t(lang or DEFAULT_LANG, "me_status_none")
        player = sm.player_by_user(game, user_id)
        lang = player.lang if player is not None else game.lang
        text = self.status_text(game.chat_id, lang=lang)
        extra: list[str] = []
        if player is not None:
            if player.role is None:
                extra.append(t(lang, "me_seat_lobby", seat=player.seat))
            else:
                spec = sm.ROLE_SPECS.get(player.role)
                alive_mark = "" if player.alive else " 💀"
                if spec:
                    stitle = (sm.spec_field(spec, "title", lang)
                              or spec.title)
                    title = f"{spec.emoji} {stitle}"
                else:
                    title = t(lang, "me_unknown_role")
                extra.append(t(lang, "me_role_line", title=title,
                               seat=player.seat, mark=alive_mark))
            if not player.alive:
                lw = self._last_words.get(game.chat_id)
                if (lw is not None and user_id in lw["allowed"]
                        and user_id not in lw["used"]):
                    if "deadline" in lw:
                        lw_left = max(0, int(lw["deadline"]
                                             - time.monotonic()))
                        extra.append(t(lang, "me_lw_left", n=lw_left))
                    else:
                        extra.append(t(lang, "me_lw"))
        if extra:
            text += "\n" + "\n".join(extra)
        return text

    async def my_stats_text(self, user_id: int,
                            lang: str = DEFAULT_LANG) -> str:
        """Личная статистика (/sm stats): один find_one по _id — дёшево
        для Mongo M0; счётчики ролей накапливает _record_stats."""
        if self.db is None:
            return t(lang, "stats_unavailable")
        try:
            doc = await self.db.senseimafia_stats.find_one({"_id": user_id})
        except Exception as exc:
            logger.warning("senseimafia: my stats failed: %s", exc)
            return t(lang, "stats_unavailable")
        if not doc:
            return t(lang, "stats_empty")
        games = int(doc.get("games") or 0)
        wins = int(doc.get("wins") or 0)
        winrate = round(wins * 100 / games) if games else 0
        roles = doc.get("roles") or {}
        best = ""
        if roles:
            key, count = max(roles.items(), key=lambda kv: kv[1])
            try:
                spec = sm.ROLE_SPECS[sm.Role(key)]
                stitle = (sm.spec_field(spec, "title", lang)
                          or spec.title)
                best = t(lang, "stats_best", emoji=spec.emoji,
                         title=stitle, n=count)
            except (ValueError, KeyError):
                pass  # неизвестная роль из старых данных — без блока
        return (
            t(lang, "stats_head", games=games, wins=wins,
              winrate=winrate)
            + best
            + t(lang, "stats_top_ref")
        )

    async def stop(self, bot: Bot, chat_id: int,
                   lang: str | None = None) -> str:
        game = self._games.get(chat_id)
        if game is None:
            return t(lang or DEFAULT_LANG, "stop_none")
        lang = game.lang
        if game.phase is sm.Phase.ENDED:
            await self._drop(chat_id, keep_game=False)
            return t(lang, "stop_state_cleared")
        # Сначала снимаем клавиатуру с окна набора (пока id ещё в памяти),
        # иначе после стопа кнопка «Вступить» останется и будет врать.
        await self._close_lobby_msg(bot, chat_id,
                                    t(lang, "stop_lobby_closed"))
        await self._clear_lobby_prompt(bot, chat_id,
                                       t(lang, "stop_lobby_closed"))
        await self._drop(chat_id, keep_game=False)
        await self._say(bot, chat_id, t(lang, "stop_game_cancelled"))
        return t(lang, "stop_done")

    # ------------------------------------------------------------------
    # Управление партией: setup / quick / cancel / kick
    # ------------------------------------------------------------------

    def setup_text(self, chat_id: int, lang: str | None = None) -> str:
        """Пресеты состава для /sm setup (без запросов — чистый текст)."""
        lang = (self._games[chat_id].lang if chat_id in self._games
                else (lang or DEFAULT_LANG))
        lines = [
            t(lang, "setup_head"),
            t(lang, "setup_rule"),
            "",
        ]
        for n in sm.SETUP_SIZES:
            deck = sm.build_setup(n)
            maf = sum(1 for r in deck if r in sm.MAFIA_ROLES)
            titles = ", ".join(
                sm.spec_field(sm.ROLE_SPECS[r], "title", lang)
                or sm.ROLE_SPECS[r].title
                for r in deck)
            lines.append(t(lang, "setup_row", n=n, maf=maf,
                           titles=titles))
        current = self._setup.get(chat_id)
        if current is None:
            game = self._games.get(chat_id)
            current = game.setup if game is not None else None
        lines.append("")
        lines.append(
            t(lang, "setup_now_table", n=current)
            if current else t(lang, "setup_now_default"))
        return "\n".join(lines)

    async def set_setup(self, bot: Bot, chat_id: int,
                        size: int | None, lang: str | None = None) -> str:
        """Задать/снять пресет стола (до старта, в наборе)."""
        game = self._games.get(chat_id)
        lang = game.lang if game is not None else (lang or DEFAULT_LANG)
        if game is not None and game.phase is not sm.Phase.LOBBY:
            return t(lang, "setup_only_lobby")
        if size is None:
            self._setup.pop(chat_id, None)
            if game is not None:
                game.setup = None
                await self._save(game)
                await self._refresh_lobby(bot, game)
            return t(lang, "setup_cleared")
        try:
            deck = sm.build_setup(size)
        except ValueError:
            return t(lang, "setup_range", min=sm.MIN_PLAYERS,
                     max=sm.MAX_PLAYERS,
                     sizes=", ".join(str(n) for n in sm.SETUP_SIZES))
        maf = sum(1 for r in deck if r in sm.MAFIA_ROLES)
        titles = ", ".join(
            sm.spec_field(sm.ROLE_SPECS[r], "title", lang)
            or sm.ROLE_SPECS[r].title
            for r in deck)
        self._setup[chat_id] = size
        self._setup_warned.discard(chat_id)
        if game is not None:
            game.setup = size
            await self._save(game)
            await self._refresh_lobby(bot, game)
        return t(lang, "setup_applied", n=size, maf=maf,
                 titles=titles)

    async def set_quick(self, bot: Bot, chat_id: int, on: bool,
                        lang: str | None = None) -> str:
        """Быстрый режим /sm quick: все окна ×0.4 до выключения."""
        game = self._games.get(chat_id)
        lang = game.lang if game is not None else (lang or DEFAULT_LANG)
        if game is not None and game.phase is not sm.Phase.LOBBY:
            return t(lang, "quick_only_lobby")
        tm = self._quick_timings
        if on:
            self._quick.add(chat_id)
            if game is not None:
                game.quick = True
                await self._save(game)
                await self._refresh_lobby(bot, game)
            return t(lang, "quick_on",
                     join=_fmt_duration(tm.join, lang),
                     night=int(tm.night), discuss=int(tm.discuss),
                     vote=int(tm.vote), veto=int(tm.veto))
        self._quick.discard(chat_id)
        if game is not None:
            game.quick = False
            await self._save(game)
            await self._refresh_lobby(bot, game)
        return t(lang, "quick_off")

    async def _apply_lang(self, bot: Bot, game: sm.Game,
                          want: str) -> str:
        """Сменить язык партии и перерисовать живые окна фазы.

        Только правки существующих сообщений: новых задач, запросов к
        Mongo и фоновых циклов нет (free-tier). Работает в любой активной
        фазе — смена посреди ночи/дня обновляет подсказки и бюллетень.
        """
        if game.phase is sm.Phase.ENDED:
            return t(game.lang, "lang_ended")
        if game.lang != want:
            game.lang = want
            await self._save(game)  # тот же документ, один $set
            if game.phase is sm.Phase.LOBBY:
                await self._refresh_lobby(bot, game)
            await self._refresh_for_lang(bot, game)
        return t(game.lang, "lang_set")

    async def set_lang(self, bot: Bot, chat_id: int, user_id: int,
                       want: str, lang: str | None = None) -> str:
        """Сменить язык партии (организатор): RU ⇄ EN."""
        game = self._games.get(chat_id)
        if game is None:
            return t(lang or DEFAULT_LANG, "start_no_lobby")
        if user_id != game.started_by:
            return t(game.lang, "lang_only_org")
        if want not in ("ru", "en"):
            return t(game.lang, "lang_bad")
        return await self._apply_lang(bot, game, want)

    def lang_status(self, chat_id: int, user_id: int,
                    user_lang: str | None = None) -> str:
        """Текущие языки: чата (если партия есть) и личный игрока.

        Для ``/sm lang`` без аргументов — показать, что к чему, вместо
        ошибки. Работает и из ЛС (партия ищется по игроку).
        """
        game = (self._games.get(chat_id)
                or self.find_user_game(user_id))
        player = (sm.player_by_user(game, user_id)
                  if game is not None else None)
        mine = (player.lang if player is not None
                else (normalize_lang(user_lang) if user_lang
                      else DEFAULT_LANG))
        if game is None:
            return t(mine, "lang_status_no_game", mine=mine.upper())
        return t(mine, "lang_status", chat=game.lang.upper(),
                 mine=mine.upper())

    async def set_my_lang(self, bot: Bot, chat_id: int, user_id: int,
                          want: str, lang: str | None = None) -> str:
        """Сменить СВОЙ язык интерфейса (любой игрок, не только орг.).

        Личные тексты (подсказки, карточки, тосты) — на языке игрока;
        окно набора и чат остаются на языке партии.
        """
        game = self._games.get(chat_id)
        if game is None:
            return t(lang or DEFAULT_LANG, "start_no_lobby")
        player = sm.player_by_user(game, user_id)
        if player is None:
            return t(game.lang, "night_not_in_game")
        if want not in ("ru", "en"):
            return t(player.lang, "lang_bad")
        if player.lang != want:
            player.lang = want
            await self._save(game)  # тот же документ, один $set
            await self._refresh_player_lang(bot, game, player)
        return t(want, "my_lang_set", name=t(want, "lang_names"))

    async def _refresh_for_lang(self, bot: Bot, game: sm.Game) -> None:
        """Перерисовать ОБЩИЕ окна фазы после смены языка партии.

        Личные окна (ночные подсказки, советы, Монах) следуют за языком
        игрока и обновляются в ``_refresh_player_lang``.
        """
        if game.phase is sm.Phase.DAY:
            if game.day_stage == "discuss":
                await self._refresh_discuss(bot, game)
            elif game.day_stage == "vote":
                await self._refresh_vote(bot, game)

    async def _refresh_player_lang(self, bot: Bot, game: sm.Game,
                                   player: sm.Player) -> None:
        """Перерисовать ЛИЧНЫЕ окна игрока после смены его языка."""
        if not player.alive:
            return
        if game.phase is sm.Phase.NIGHT:
            mid = (self._night_msgs.get(game.chat_id) or {}).get(
                player.user_id)
            if mid is not None:
                prompt = self._night_prompt(
                    game, player, remaining=self._night_remaining(game))
                if prompt is not None:
                    text, kb = prompt
                    await self._edit(bot, player.user_id, mid, text, kb)
            if player.role is sm.Role.SHOGUN:
                await self._refresh_shogun_prompt(bot, game)
                await self._refresh_advice(bot, game)
        elif (game.phase is sm.Phase.DAY
                and game.day_stage == "monk"
                and player.role is sm.Role.MONK):
            mid = self._monk_msg.get(game.chat_id)
            deadline = self._monk_deadline.get(game.chat_id)
            if mid is not None and deadline is not None:
                await self._refresh_monk(
                    bot, game, max(0.0, deadline - time.monotonic()))

    async def cancel_request(self, bot: Bot, chat_id: int,
                             user_id: int, lang: str | None = None) -> str:
        """/sm cancel: подтверждение кнопкой перед отменой партии."""
        game = self._games.get(chat_id)
        if game is None:
            return t(lang or DEFAULT_LANG, "cancel_none")
        lang = game.lang
        if game.phase is sm.Phase.ENDED:
            return t(lang, "cancel_ended")
        if user_id != game.started_by:
            return t(lang, "only_organizer")
        kb = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(
                text=t(lang, "btn_cancel_game"),
                callback_data=f"sm:{chat_id}:d:1"),
            InlineKeyboardButton(
                text=t(lang, "btn_cancel_keep"),
                callback_data=f"sm:{chat_id}:d:0"),
        ]])
        await self._say(bot, chat_id, t(lang, "cancel_ask"), kb)
        return t(lang, "cancel_confirm_return")

    async def kick(self, bot: Bot, chat_id: int, by_user: int,
                   target: str, lang: str | None = None) -> str:
        """/sm kick @user: исключить из набора (только организатор)."""
        game = self._games.get(chat_id)
        if game is None:
            return t(lang or DEFAULT_LANG, "cancel_none")
        lang = game.lang
        if game.phase is not sm.Phase.LOBBY:
            return t(lang, "kick_only_lobby")
        if by_user != game.started_by:
            return t(lang, "kick_only_organizer")
        key = target.lstrip("@").casefold()
        player = next(
            (p for p in game.players
             if (p.username and p.username.casefold() == key)
             or str(p.user_id) == key),
            None)
        if player is None:
            return t(lang, "kick_not_found", target=target)
        if player.user_id == game.started_by:
            return t(lang, "kick_no_organizer")
        ok, msg = sm.remove_player(game, player.user_id, lang=lang)
        if not ok:
            return msg
        await self._save(game)
        await self._refresh_lobby(bot, game)
        logger.info("senseimafia: kick chat=%s user=%s",
                    chat_id, player.user_id)
        return t(lang, "kick_done", name=_esc(player.label))

    def _rehydrate_prefs(self, game: sm.Game) -> None:
        """Предпочтения чата из снимка после рестарта."""
        if game.setup is not None:
            self._setup[game.chat_id] = game.setup
        if game.quick:
            self._quick.add(game.chat_id)

    # ------------------------------------------------------------------
    # Восстановление после рестарта (Render free: сон и деплои)
    # ------------------------------------------------------------------

    async def restore(self, bot: Bot) -> int:
        """Возобновить активные партии из Mongo-снимков.

        Пока процесс спал/перезапускался, игроки видели тишину — партия
        не должна исчезать молча: набор открывается заново с полным окном,
        ночь/день продолжаются с сохранённых ходов. Снимки старше суток
        и из чужих чатов не трогаются (как у банзая).
        """
        if self.games_col is None:
            return 0
        restored = 0
        target = getattr(bot, "game_chat_id", None)
        try:
            async for doc in self.games_col.find({}):
                chat_id = doc.get("_id")
                if chat_id is None or chat_id in self._games:
                    continue
                if target is not None and chat_id != target:
                    continue  # чужие игры не трогаем
                age = time.time() - float(doc.get("updated_at") or 0)
                if age > SNAPSHOT_STALE_SECONDS:
                    await self._delete_snapshot(chat_id)
                    logger.info("senseimafia: stale snapshot %s dropped", chat_id)
                    continue
                game = sm.game_from_doc(doc)
                if game is None or game.phase is sm.Phase.ENDED:
                    await self._delete_snapshot(chat_id)
                    continue
                if game.phase is sm.Phase.LOBBY:
                    raw_join = doc.get("lobby_join")
                    join = (float(raw_join)
                            if isinstance(raw_join, (int, float))
                            and raw_join > 0 else None)
                    ok = await self._resume_lobby(bot, game, join)
                else:
                    ok = await self._resume_active(bot, game)
                if ok:
                    restored += 1
                    logger.info(
                        "senseimafia: game in %s resumed at %s (cycle %s)",
                        chat_id, game.phase.value, game.cycle,
                    )
        except Exception as exc:
            # Бот не должен падать на старте из-за одной партии.
            logger.warning("senseimafia: restore failed: %s", exc)
        return restored

    async def _resume_lobby(self, bot: Bot, game: sm.Game,
                            join_seconds: float | None = None) -> bool:
        """Набор пережил рестарт: полное окно набора заново
        (со своей длительностью, если сбор открывали как /sm 10)."""
        duration = join_seconds or self._tm(game).join
        self._rehydrate_prefs(game)
        self._lobby_window[game.chat_id] = (time.time(), duration)
        message_id = await self._say(
            bot, game.chat_id,
            t(game.lang, "restore_lobby_head")
            + self._lobby_text(game),
            self._join_kb(game),
        )
        if message_id is None:
            # Бота выгнали или ЛС чата недоступно — снимок остаётся
            # до stale-очистки, а игру не тащим.
            return False
        self._games[game.chat_id] = game
        self._lobby_msg[game.chat_id] = message_id
        await self._pin(bot, game.chat_id, message_id)
        self._lobby_tasks[game.chat_id] = asyncio.create_task(
            self._lobby_watch(bot, game.chat_id))
        return True

    async def _resume_active(self, bot: Bot, game: sm.Game) -> bool:
        """Ночь/день возобновляются с сохранённых ходов и этапа."""
        lang = game.lang
        if game.phase is sm.Phase.NIGHT:
            hint = t(lang, "restore_night_hint")
        else:
            hint = {
                "discuss": t(lang, "restore_discuss_hint",
                             btn=t(lang, "btn_ready_vote")),
                "monk": t(lang, "restore_monk_hint"),
                "vote": t(lang, "restore_vote_hint"),
                "veto": t(lang, "restore_veto_hint"),
                "": t(lang, "restore_tally_hint"),
            }.get(game.day_stage, t(lang, "restore_default_hint"))
        announced = await self._say(
            bot, game.chat_id,
            t(lang, "restore_active_head") + hint,
        )
        if announced is None:
            return False
        self._games[game.chat_id] = game
        self._rehydrate_prefs(game)
        self._event(game.chat_id).clear()
        # Для ночи day_stage == "" (это не «день закрыт», а «ночь целиком»):
        # _run отличает фазы по game.phase, этап нужен только дню.
        self._tasks[game.chat_id] = asyncio.create_task(
            self._run(bot, game.chat_id, resumed_stage=game.day_stage))
        return True

    async def _drop(self, chat_id: int, keep_game: bool,
                    keep_snapshot: bool = False) -> None:
        for store in (self._tasks, self._lobby_tasks):
            task = store.pop(chat_id, None)
            if task is not None and task is not asyncio.current_task():
                task.cancel()
        self._wake.pop(chat_id, None)
        self._lobby_msg.pop(chat_id, None)
        self._lobby_window.pop(chat_id, None)
        self._vote_msg.pop(chat_id, None)
        self._shogun_msg.pop(chat_id, None)
        self._veto_answer.pop(chat_id, None)
        self._lobby_warned.pop(chat_id, None)
        self._lobby_prompt.pop(chat_id, None)
        self._lobby_decision.pop(chat_id, None)
        self._night_msgs.pop(chat_id, None)
        self._advice_msg.pop(chat_id, None)
        self._night_started.pop(chat_id, None)
        self._discuss_msg.pop(chat_id, None)
        self._discuss_deadline.pop(chat_id, None)
        self._vote_deadline.pop(chat_id, None)
        self._monk_msg.pop(chat_id, None)
        self._last_words.pop(chat_id, None)
        self._setup_warned.discard(chat_id)
        self._drafts = {uid: d for uid, d in self._drafts.items()
                        if d[0] != chat_id}
        if not keep_game:
            self._games.pop(chat_id, None)
            if not keep_snapshot:
                await self._delete_snapshot(chat_id)

    async def shutdown(self) -> None:
        """Отменить активные игры при остановке процесса.

        Снимки сознательно не трогаем: Render может подняться снова —
        активные партии восстановятся через ``restore()``.
        """
        for chat_id in list(self._games.keys()):
            await self._drop(chat_id, keep_game=False, keep_snapshot=True)

    # ------------------------------------------------------------------
    # Колбэки кнопок
    # ------------------------------------------------------------------

    async def on_callback(self, bot: Bot, *, chat_id: int, code: str,
                          arg: int, user_id: int,
                          message: Message | None = None,
                          user_lang: str | None = None) -> str | None:
        """Единая точка входа для sm:<chat>:<code>:<arg>. Возвращает тост.

        Тосты — на языке нажавшего: язык его игрока, иначе язык клиента
        ТГ (``user_lang``), иначе язык партии.
        """
        game = self._games.get(chat_id)
        if game is None:
            return t(normalize_lang(user_lang) if user_lang
                     else DEFAULT_LANG, "cb_game_over")
        actor = sm.player_by_user(game, user_id)
        lang = (actor.lang if actor is not None
                else (normalize_lang(user_lang) if user_lang
                      else game.lang))

        if code == "j":
            return None  # обрабатывается хендлером (нужны name/username)

        if code == "l":
            # Кнопка «Покинуть набор» в сообщении набора.
            return await self.leave(bot, chat_id, user_id)

        if code == "y":
            # 🌐 RU⇄EN: организатор переключает язык чата, любой
            # игрок — свой личный интерфейс (удобно из набора).
            if user_id == game.started_by:
                want = "en" if game.lang == "ru" else "ru"
                return await self._apply_lang(bot, game, want)
            if actor is None:
                return t(lang, "night_not_in_game")
            want = "en" if actor.lang == "ru" else "ru"
            return await self.set_my_lang(bot, chat_id, user_id, want)

        if code in ("x", "z"):
            # Решение по недобору: продлить (x) / закрыть (z) набор.
            if game.phase is not sm.Phase.LOBBY:
                return t(lang, "cb_lobby_closed")
            if chat_id not in self._lobby_prompt:
                return t(lang, "cb_window_open")
            if user_id != game.started_by:
                return t(lang, "only_organizer")
            self._lobby_decision[chat_id] = (
                "extend" if code == "x" else "close")
            self._signal(chat_id)
            return (t(lang, "cb_extend_ok") if code == "x"
                    else t(lang, "cb_close_ok"))

        if code in NIGHT_CODES:
            if NIGHT_CODES[code] is sm.NightKind.ORIGAMI:
                return await self._origami_target(bot, game, user_id, arg)
            return await self._night_callback(bot, game, user_id, code, arg,
                                              message)

        if code in ("v", "a"):
            return await self._vote_callback(bot, game, user_id,
                                             0 if code == "a" else arg)

        if code == "w":
            # Кнопки прошлых дней протухли: ответ принимается только на
            # своём этапе, иначе защита сработала бы посреди голосования.
            if game.phase is not sm.Phase.DAY or game.day_stage != "monk":
                return t(lang, "cb_not_monk")
            ok, msg = sm.submit_monk(game, user_id, arg)
            if ok:
                self._signal(chat_id)
                await self._save(game)
                if message is not None:
                    await self._edit(
                        bot, user_id, message.message_id,
                        f"{sm.premium('✅')} {msg}", None)
            return msg

        if code == "t":
            return await self._veto_callback(bot, game, user_id, arg)

        if code == "g":
            # «Готов голосовать» — этап обсуждения.
            if (game.phase is not sm.Phase.DAY
                    or game.day_stage != "discuss"):
                return t(lang, "cb_discuss_over")
            player = sm.player_by_user(game, user_id)
            if player is None or not player.alive:
                return t(lang, "cb_only_alive")
            if user_id in game.discuss_ready:
                game.discuss_ready.discard(user_id)
                msg = t(lang, "cb_ready_off")
            else:
                game.discuss_ready.add(user_id)
                msg = t(lang, "cb_ready_on")
            self._signal(chat_id)
            await self._save(game)
            await self._refresh_discuss(bot, game)
            return msg

        if code == "d":
            # Подтверждение /sm cancel (кнопка в чате).
            if game.phase is sm.Phase.ENDED:
                return t(lang, "cb_cancel_ended")
            if user_id != game.started_by:
                return t(lang, "only_organizer")
            if arg != 1:
                if message is not None:
                    await self._edit(
                        bot, chat_id, message.message_id,
                        t(lang, "cb_not_confirmed"), None)
                return t(lang, "cancel_kept")
            edited = False
            if message is not None:
                edited = await self._edit(
                    bot, chat_id, message.message_id,
                    t(lang, "cancel_done"), None)
            await self._close_lobby_msg(bot, chat_id,
                                        t(lang, "cancel_done"))
            await self._clear_lobby_prompt(bot, chat_id,
                                           t(lang, "cancel_done"))
            await self._drop(chat_id, keep_game=False)
            if not edited:
                await self._say(bot, chat_id, t(lang, "cancel_done"))
            return t(lang, "cancel_done")

        return None

    async def _night_callback(self, bot: Bot, game: sm.Game, user_id: int,
                              code: str, arg: int,
                              message: Message | None) -> str | None:
        kind = NIGHT_CODES[code]
        ok, msg = sm.submit_night(game, user_id, kind, arg)
        if ok:
            game.afk.discard(user_id)      # игрок активен — снять AFK
            self._signal(game.chat_id)
            await self._save(game)  # ход переживает рестарт Render
            # Новые голоса обновляют счётчик и советы Сёгуна.
            if kind in (sm.NightKind.RONIN, sm.NightKind.NINJA):
                await self._refresh_shogun_prompt(bot, game)
                await self._refresh_advice(bot, game)
        return msg

    async def _origami_target(self, bot: Bot, game: sm.Game, user_id: int,
                              seat: int) -> str:
        actor = sm.player_by_user(game, user_id)
        lang = actor.lang if actor is not None else game.lang
        if actor is None or not actor.alive or actor.role is not sm.Role.ORIGAMI:
            return t(lang, "cb_not_origami")
        if game.phase is not sm.Phase.NIGHT:
            return t(lang, "cb_not_night")
        target = sm.player_by_seat(game, seat)
        if target is None or not target.alive or seat == actor.seat:
            return t(lang, "cb_bad_target")
        if seat in actor.origami_sent:
            return t(lang, "cb_already_sent")
        self._drafts[user_id] = (game.chat_id, seat)
        await self._dm(
            bot, user_id,
            t(lang, "cb_origami_dm", target=_seat_label(target)),
        )
        return t(lang, "cb_origami_pick")

    async def _refresh_shogun_prompt(self, bot: Bot, game: sm.Game) -> None:
        """Пересобрать сообщение Сёгуна со счётом предложений ронинов."""
        stored = self._shogun_msg.get(game.chat_id)
        if stored is None:
            return
        shogun_uid, message_id = stored
        # Если Сёгун уже сделал выбор — его решение не перетираем.
        action = game.night.get(shogun_uid)
        if action is not None and action.kind is sm.NightKind.MAFIA:
            return
        shogun = sm.player_by_user(game, shogun_uid)
        if shogun is None or not shogun.alive:
            return
        prompt = self._night_prompt(
            game, shogun, remaining=self._night_remaining(game))
        if prompt is None:
            return
        text, kb = prompt
        await self._edit(bot, shogun_uid, message_id, text, kb)

    async def submit_origami_text(self, bot: Bot, user_id: int,
                                  text: str,
                                  lang: str | None = None) -> str | None:
        """Текст анонимного письма из ЛС. None — черновика не было."""
        draft = self._drafts.pop(user_id, None)
        if draft is None:
            return None
        chat_id, seat = draft
        game = self._games.get(chat_id)
        if game is None or game.phase is not sm.Phase.NIGHT:
            if game is not None:
                _p = sm.player_by_user(game, user_id)
                return t(_p.lang if _p is not None else game.lang,
                         "cb_night_over")
            return t(normalize_lang(lang) or DEFAULT_LANG, "cb_night_over")
        ok, msg = sm.submit_night(game, user_id, sm.NightKind.ORIGAMI,
                                  seat, text=text)
        if ok:
            self._signal(chat_id)
            await self._save(game)
        return msg

    async def _vote_callback(self, bot: Bot, game: sm.Game, user_id: int,
                             seat: int) -> str:
        voter = sm.player_by_user(game, user_id)
        lang = voter.lang if voter is not None else game.lang
        if game.phase is not sm.Phase.DAY or game.day_stage != "vote":
            return t(lang, "cb_vote_not_active")
        ok, msg = sm.cast_vote(game, user_id, seat)
        if ok:
            self._signal(game.chat_id)
            await self._save(game)
            vote_msg = self._vote_msg.get(game.chat_id)
            if vote_msg:
                tally = sm.tally_votes(game)
                await self._edit(
                    bot, game.chat_id, vote_msg,
                    t(game.lang, "vote_running")
                    + self._tally_text(game, tally),
                    self._vote_kb(game),
                )
        return msg

    async def _veto_callback(self, bot: Bot, game: sm.Game, user_id: int,
                             arg: int) -> str:
        chat_id = game.chat_id
        lang = game.lang
        if chat_id in self._veto_answer:
            return t(lang, "cb_answer_taken")
        player = sm.player_by_user(game, user_id)
        if (player is None or not player.alive
                or player.role is not sm.Role.DAIMYO or player.veto_used):
            return t(lang, "cb_veto_only_daimyo")
        # Протухшая кнопка из прошлого дня не должна врать «отменено».
        if game.phase is not sm.Phase.DAY or game.day_stage != "veto":
            return t(lang, "cb_veto_window")
        self._veto_answer[chat_id] = bool(arg)
        self._signal(chat_id)
        return (t(lang, "cb_veto_cancelled") if arg
                else t(lang, "cb_veto_kept"))
