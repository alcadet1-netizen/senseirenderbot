"""Двуязычные тексты «Сенсей Мафия» (ru/en).

Каждый пользовательский текст — запись ``TEXTS[key] = {"ru": …, "en": …}``
с шаблонами ``str.format``. Язык партии хранится в ``game.lang``
("ru" | "en") и выбирается организатором: ``/sm lang`` или кнопка 🌐
в наборе; по умолчанию — язык клиента организатора (``en*`` → en).

Чистый домен: без Telegram и БД. Покрытие контролируется тестом
``test_i18n_every_key_has_both_languages``.
"""

from __future__ import annotations

import re

from .emoji import premium

LANGS: tuple[str, ...] = ("ru", "en")
DEFAULT_LANG = "ru"


def normalize_lang(value: str | None) -> str:
    """Приводим язык клиента/команды к 'en' или 'ru'."""
    if value and value.lower().startswith("en"):
        return "en"
    return "ru"


TEXTS: dict[str, dict[str, str]] = {}


# Подписи кнопок: Bot API не отдаёт entities в caption — там остаётся
# обычный символ (см. docstring emoji.py).
_PLAIN_KEYS = frozenset({"btn_join"})
# Не трогаем 🥷, уже вставленный в <a href="tg://emoji?id=..."> (варнинг
# от двойной вложенности при подстановке kwargs).
_PREWRAPPED = re.compile(r"(?<!>)🥷")


def t(lang: str, key: str, **kwargs) -> str:
    """Локализованный шаблон; при отсутствии перевода — русский.

    Каждый 🥷 в тексте заменяется на премиум-эмодзи (случайный id из
    набора) — все игровые тексты уходят с parse_mode=HTML.
    """
    entry = TEXTS.get(key)
    if entry is None:
        raise KeyError(f"unknown i18n key: {key}")
    template = entry.get(lang) or entry.get("ru")
    if template is None:
        raise KeyError(f"i18n key has no russian text: {key}")
    out = template.format(**kwargs) if kwargs else template
    if key not in _PLAIN_KEYS and "🥷" in out:
        out = _PREWRAPPED.sub(lambda _: premium("🥷"), out)
    return out


TEXTS.update({
    # ——— Общее ———
    "restart_game_running": {
        "ru": "Партия ещё идёт — дождитесь окончания или /sm stop.",
        "en": "A game is still running — wait for it to finish or /sm stop."},
    "leave_no_game": {
        "ru": "Сейчас нет активной игры.",
        "en": "No active game right now."},
    # ——— Набор ———
    "lobby_already_open": {
        "ru": "Набор уже открыт — осталось {dur}. /sm join, чтобы "
              "вступить (второй набор не откроется).",
        "en": "A lobby is already open — {dur} left. /sm join to join "
              "(a second lobby won't open)."},
    "lobby_already_open_nolimit": {
        "ru": "Набор уже открыт — /sm join, чтобы вступить "
              "(второй набор не откроется).",
        "en": "A lobby is already open — /sm join to join "
              "(a second lobby won't open)."},
    "lobby_game_running": {
        "ru": "Игра уже идёт. Дождитесь её окончания или /sm stop.",
        "en": "A game is already running. Wait for it to finish or /sm stop."},
    "lobby_opened": {
        "ru": "🥷 Набор на «Сенсей Мафия» открыт! Игроков: {n}/{mx}.\n"
              "Нужно от {min}. Закроется через {dur} "
              "(/sm go — начать сразу).",
        "en": "🥷 SENSEI MAFIA lobby is open! Players: {n}/{mx}.\n"
              "Needs at least {min}. Closes in {dur} "
              "(/sm go to start now)."},
    "lobby_extra_setup": {
        "ru": "⚙️ Стол: {n} игроков (пресет).",
        "en": "⚙️ Table: {n} players (preset)."},
    "lobby_extra_quick": {
        "ru": "⚡ Быстрый режим (таймеры ×0.4).",
        "en": "⚡ Quick mode (timers ×0.4)."},
    "lobby_title": {
        "ru": "🥷 <b>Набор на SENSEI MAFIA</b>",
        "en": "🥷 <b>SENSEI MAFIA lobby</b>"},
    "lobby_players": {
        "ru": "Игроков: <b>{n}</b>/{mx} (минимум {min})",
        "en": "Players: <b>{n}</b>/{mx} (minimum {min})"},
    "lobby_org": {
        "ru": "Организатор: {seat}\n", "en": "Organizer: {seat}\n"},
    "lobby_seats": {"ru": "У стола:", "en": "At the table:"},
    "lobby_closes_in": {
        "ru": "Набор закроется через {dur}.", "en": "Lobby closes in {dur}."},
    "lobby_window_len": {
        "ru": "Окно набора — {dur}.", "en": "Lobby window — {dur}."},
    "lobby_time_up": {
        "ru": "⏰ Время набора вышло.", "en": "⏰ Lobby time is up."},
    "lobby_time_up_decision": {
        "ru": "⏰ Время вышло — решение за организатором.",
        "en": "⏰ Time is up — the organizer decides."},
    "lobby_min_hint": {
        "ru": "✅ Минимум набран — можно начинать: /sm go "
              "(или дождитесь автостарта).\n",
        "en": "✅ Minimum reached — you can start: /sm go "
              "(or wait for auto-start).\n"},
    "lobby_setup_line": {
        "ru": "⚙️ Стол: {n} игроков (пресет).\n",
        "en": "⚙️ Table: {n} players (preset).\n"},
    "lobby_quick_line": {"ru": "⚡ Быстрый режим.\n", "en": "⚡ Quick mode.\n"},
    "lobby_footer": {
        "ru": "Роли придут в ЛС после старта. {window} "
              "Кнопка ниже или /sm join.",
        "en": "Roles arrive in DMs after the start. {window} "
              "Use the button below or /sm join."},
    "btn_join": {"ru": "🥷 Вступить в игру", "en": "🥷 Join the game"},
    "btn_leave": {"ru": "❌ Покинуть набор", "en": "❌ Leave the lobby"},
    "btn_lang": {"ru": "🌐 Язык: RU", "en": "🌐 Language: EN"},
    "lobby_not_enough": {
        "ru": "🙅 <b>Набор не набрался:</b> {n}/{min} игроков.\n"
              "{mention}, продлить окно или закрыть набор? Без ответа — "
              "закроется автоматически через {dur}.",
        "en": "🙅 <b>Not enough players:</b> {n}/{min}.\n"
              "{mention}, extend the window or close the lobby? Without "
              "an answer it closes automatically in {dur}."},
    "btn_extend": {"ru": "⏱ Продлить набор", "en": "⏱ Extend lobby"},
    "btn_close": {"ru": "❌ Закрыть", "en": "❌ Close"},
    "decision_started": {
        "ru": "✅ Достаточно игроков — стартуем!",
        "en": "✅ Enough players — starting!"},
    "decision_extended": {
        "ru": "✅ Набор продлён: ещё {dur}.",
        "en": "✅ Lobby extended: {dur} more."},
    "decision_closed": {
        "ru": "❌ Набор закрыт организатором.",
        "en": "❌ Lobby closed by the organizer."},
    "decision_timeout": {
        "ru": "⏰ Организатор не ответил — набор закрыт.",
        "en": "⏰ No answer from the organizer — lobby closed."},
    "decision_auto_close": {
        "ru": "🙅 Набор закрыт: {n} игрок(ов) — нужно минимум {min}. "
              "Игра отменена.",
        "en": "🙅 Lobby closed: {n} players — need at least {min}. "
              "Game cancelled."},
    "lobby_closed": {"ru": "❌ Набор закрыт.", "en": "❌ Lobby closed."},
    "join_no_lobby": {
        "ru": "Сейчас нет открытого набора. Начните: /sm start",
        "en": "No open lobby right now. Start one: /sm start"},
    "join_dm_intro": {
        "ru": "🥷 <b>Личка SENSEI MAFIA</b>\n"
              "Сюда придут ваша роль и ночные способности. "
              "Открытые ЛС обязательны для игры.",
        "en": "🥷 <b>SENSEI MAFIA DMs</b>\n"
              "Your role and night abilities arrive here. "
              "Open DMs are required to play."},
    "join_dm_blocked_chat": {
        "ru": "📩 {mention} не может вступить: ЛС с ботом закрыты. "
              "Нажмите /start в личке бота и повторите кнопку.",
        "en": "📩 {mention} can't join: DMs with the bot are closed. "
              "Press /start in the bot's DM and try the button again."},
    "join_dm_blocked": {
        "ru": "📩 ЛС с ботом закрыты: откройте личку бота (/start) "
              "и повторите.",
        "en": "📩 DMs with the bot are closed: open the bot's DM "
              "(/start) and retry."},
    # ——— Язык ———
    "lang_show": {
        "ru": "🌐 Язык партии: {lang}. Смена: /sm lang en|ru "
              "или кнопка 🌐 в наборе.",
        "en": "🌐 Game language: {lang}. Switch: /sm lang en|ru "
              "or the 🌐 button in the lobby."},
    "lang_set": {
        "ru": "🌐 Язык партии: русский.",
        "en": "🌐 Game language: English."},
    "lang_not_organizer": {
        "ru": "🌐 Язык меняет только организатор.",
        "en": "🌐 Only the organizer changes the language."},
    "lang_no_game": {
        "ru": "🌐 Сначала откройте набор: /sm start",
        "en": "🌐 Open a lobby first: /sm start"},
    "lang_bad_value": {
        "ru": "🌐 Укажите язык: /sm lang ru или /sm lang en",
        "en": "🌐 Specify the language: /sm lang ru or /sm lang en"},
    # ——— Набор: engine-ответы ———
    "add_not_lobby": {
        "ru": "Набор игроков уже закрыт.", "en": "The lobby is already closed."},
    "add_already": {"ru": "Вы уже в игре.", "en": "You are already in the game."},
    "add_full": {
        "ru": "Стол заполнен ({mx} игроков).",
        "en": "The table is full ({mx} players)."},
    "add_ok": {
        "ru": "Вы присоединились. Ваш номер за столом — #{seat}.",
        "en": "You joined. Your seat is #{seat}."},
    "remove_not_lobby": {
        "ru": "Выйти можно только во время набора.",
        "en": "You can leave only during the lobby."},
    "remove_not_in": {
        "ru": "Вы не участвуете в наборе.",
        "en": "You are not in the lobby."},
    "remove_ok": {"ru": "Вы вышли из набора.", "en": "You left the lobby."},
    # ——— Справка ———
    "help_text": {
        "ru": (
            "🥷 <b>SENSEI MAFIA</b> — игра для чата\n\n"
            "Команды:\n"
            "• /sm start — открыть набор игроков (по умолчанию 90 сек)\n"
            "• /sm start 10 (или /sm 10) — набор на 10 минут, от 1 до 60\n"
            "• /sm join — вступить в игру\n"
            "• /sm go — начать сразу (нужно от 5 игроков)\n"
            "• /sm setup [N] — пресеты состава (5,6,8,10,12,15)\n"
            "• /sm quick — быстрый режим: все таймеры ×0.4\n"
            "• /sm lang [ru|en] — язык партии (организатор)\n"
            "• /sm kick @user — исключить игрока из набора\n"
            "• /sm cancel — отменить партию (с подтверждением)\n"
            "• /sm roles — каталог всех 15 ролей\n"
            "• /sm rules — правила, фазы и условия победы\n"
            "• /sm status — текущая игра; из ЛС — ещё и ваша роль\n"
            "• /sm me — повторно прислать свою роль в ЛС\n"
            "• /sm stats — ваша статистика: победы, любимая роль\n"
            "• /sm stop — отменить игру (организатор или админ)\n"
            "• /sm top — таблица лидеров\n\n"
            "Игра идёт по очереди: NIGHT ночь (способности в ЛС, чат "
            "мафии) → DAY день (обсуждение → голосование в чате, "
            "последнее слово)."),
        "en": (
            "🥷 <b>SENSEI MAFIA</b> — a game for your chat\n\n"
            "Commands:\n"
            "• /sm start — open the player lobby (90 sec by default)\n"
            "• /sm start 10 (or /sm 10) — a 10-minute lobby, 1 to 60\n"
            "• /sm join — join the game\n"
            "• /sm go — start now (needs at least 5 players)\n"
            "• /sm setup [N] — seat presets (5,6,8,10,12,15)\n"
            "• /sm quick — quick mode: all timers ×0.4\n"
            "• /sm lang [ru|en] — game language (organizer)\n"
            "• /sm kick @user — remove a player from the lobby\n"
            "• /sm cancel — cancel the game (with confirmation)\n"
            "• /sm roles — catalogue of all 15 roles\n"
            "• /sm rules — rules, phases and win conditions\n"
            "• /sm status — current game; in DMs also your role\n"
            "• /sm me — resend your role in DMs\n"
            "• /sm stats — your stats: wins, favourite role\n"
            "• /sm stop — cancel the game (organizer or admin)\n"
            "• /sm top — leaderboard\n\n"
            "The game alternates: NIGHT night (abilities in DMs, mafia "
            "chat) → DAY day (discussion → open vote, last words).")},
    "rules_text": {
        "ru": (
            "📜 <b>Правила SENSEI MAFIA</b>\n\n"
            "<b>Фазы.</b> После раздачи ролей наступает NIGHT ночь: "
            "каждый с способностью получает ЛС с кнопками. Затем DAY "
            "день: обсуждение (закрывается досрочно, когда все готовы), "
            "защита Монаха и открытое голосование; после казни и утром — "
            "последнее слово. Победа определяется после каждой фазы.\n\n"
            "<b>Победа города</b> — устранить Сёгуна и всех ронинов.\n"
            "<b>Победа мафии</b> — сравняться по числу с живыми "
            "горожанами.\n"
            "<b>Особые роли</b> (Мастер катаны, Тень) побеждают, если "
            "выжили к концу игры.\n\n"
            "<b>Ключевые механики.</b>\n"
            "• Император даёт два голоса; если его убивает Сёгун — Сёгун "
            "погибает вместе с ним (то же при ударе Мастера катаны).\n"
            "• Самурай защищает от ночного убийства, самозащита — один "
            "раз за игру, повтор цели снимается при ≤4 игроках.\n"
            "• Гейша блокирует способность; заблокированный Сёгун не "
            "убивает.\n"
            "• Тень скрывает роль от проверок Сенсея.\n"
            "• Хранитель видит все проверки Сенсея и наследует его роль.\n"
            "• Ниндзя видит ночное голосование мафии, его голос "
            "фальшивый.\n"
            "• Вассал, пересекшись с Сёгуном у одной цели, узнаёт его "
            "роль и ник.\n"
            "• Монах запрещает голосовать за своего подопечного в этот "
            "день.\n"
            "• Кто-то молчит >2/3 ночи — его ход пропускается (AFK); нет "
            "активности у всей партии — пауза «нет активности».\n"
            "• Даймё один раз за игру отменяет голосование и становится "
            "обычным жителем.\n\n"
            "Полное описание ролей: /sm roles"),
        "en": (
            "📜 <b>SENSEI MAFIA rules</b>\n\n"
            "<b>Phases.</b> After the roles are dealt comes the NIGHT "
            "night: everyone with an ability gets a DM with buttons. "
            "Then the DAY day: discussion (closes early when everyone "
            "is ready), the Monk's protection and an open vote; after "
            "the execution and in the morning — last words. The winner "
            "is decided after every phase.\n\n"
            "<b>Town wins</b> by eliminating the Shogun and all ronins.\n"
            "<b>Mafia wins</b> by matching the number of living "
            "townspeople.\n"
            "<b>Neutral roles</b> (Katana Master, Shadow) win if they "
            "survive to the end of the game.\n\n"
            "<b>Key mechanics.</b>\n"
            "• The Emperor has two votes; if the Shogun kills him — the "
            "Shogun dies together with him (same for the Katana "
            "Master).\n"
            "• The Samurai protects from a night kill; self-protection "
            "once per game; the repeat-target rule lifts at ≤4 "
            "players.\n"
            "• The Geisha blocks an ability; a blocked Shogun doesn't "
            "kill.\n"
            "• The Shadow hides a role from the Sensei's checks.\n"
            "• The Keeper sees all Sensei checks and inherits his role.\n"
            "• The Ninja sees the mafia night vote; his vote is "
            "fake.\n"
            "• The Vassal who meets the Shogun on the same target "
            "learns his role and nickname.\n"
            "• The Monk forbids voting for his charge that day.\n"
            "• Silence for >2/3 of the night skips your move (AFK); no "
            "activity from the whole game — an \"idle\" pause.\n"
            "• The Daimyo once per game cancels a vote and becomes a "
            "plain villager.\n\n"
            "Full role descriptions: /sm roles")},
})


TEXTS.update({
    # ——— Старт партии ———
    "begin_no_dm_chat": {
        "ru": "🚫 Без ЛС не играют: {names}. Откройте личку бота "
              "(/start) и вступите заново.",
        "en": "🚫 No DMs — no game: {names}. Open the bot's DM "
              "(/start) and join again."},
    "begin_not_enough": {
        "ru": "⏸ Старт отменён: после проверки ЛС осталось {n} из {min} "
              "нужных. Набор продолжается.",
        "en": "⏸ Start cancelled: after the DM check {n} of {min} needed "
              "remain. The lobby continues."},
    "begin_prompt_continue": {
        "ru": "↻ Набор продолжается — старт отменён.",
        "en": "↻ Lobby continues — start cancelled."},
    "begin_cancelled_min": {
        "ru": "Старт отменён: нужно минимум {min} игроков с открытыми ЛС.",
        "en": "Start cancelled: needs at least {min} players with open DMs."},
    "lobby_roles_dealt": {
        "ru": "🥷 Набор закрыт. Роли разданы!",
        "en": "🥷 Lobby closed. Roles dealt!"},
    "begin_prompt_go": {
        "ru": "✅ Набор набран — игра начинается!",
        "en": "✅ Lobby full — the game begins!"},
    "role_dm_head": {
        "ru": "🥷 <b>Игра начинается!</b>\nВы за столом: <b>#{seat}</b>\n\n"
              "{card}\n{team}\n\n"
              "Наступит ночь — держите ЛС открытым. "
              "Карточка не пришла? /sm me.",
        "en": "🥷 <b>The game begins!</b>\nYour seat: <b>#{seat}</b>\n\n"
              "{card}\n{team}\n\n"
              "Night is coming — keep your DMs open. "
              "No card? /sm me."},
    "chat_begin": {
        "ru": "🥷 <b>Игра началась!</b> Игроков: {n}. Роли отправлены "
              "в ЛС (не пришла — /sm me). Наступает NIGHT первая "
              "ночь…",
        "en": "🥷 <b>The game has started!</b> Players: {n}. Roles sent "
              "in DMs (missing — /sm me). NIGHT the first night "
              "begins…"},
    "team_shogun_ronins": {
        "ru": "\n👥 <b>Ваши ронины:</b> {list}",
        "en": "\n👥 <b>Your ronins:</b> {list}"},
    "team_ronin": {
        "ru": "\n👥 <b>Ваша мафия:</b> {parts}",
        "en": "\n👥 <b>Your mafia:</b> {parts}"},
    "team_keeper": {
        "ru": "\n📜 <b>Ваш помощник — Хранитель:</b> {seat}",
        "en": "\n📜 <b>Your helper — the Keeper:</b> {seat}"},
    "team_sensei": {
        "ru": "\n🥋 <b>Ваш наставник — Сенсей:</b> {seat}",
        "en": "\n🥋 <b>Your mentor — the Sensei:</b> {seat}"},
    "loop_error": {
        "ru": "⚠️ Игра остановлена из-за внутренней ошибки.",
        "en": "⚠️ The game stopped due to an internal error."},
    # ——— Ночь: анонс и советы ———
    "night_announce": {
        "ru": "NIGHT <b>Ночь {cycle}</b> · живых: {alive}\n"
              "Игроки со способностями — действуйте в ЛС. "
              "Осталось {n} сек.",
        "en": "NIGHT <b>Night {cycle}</b> · alive: {alive}\n"
              "Players with abilities — act in your DMs. "
              "{n} sec left."},
    "advice_head": {
        "ru": "🗡️ <b>Советы мафии</b>",
        "en": "🗡️ <b>Mafia advice</b>"},
    "advice_live": {
        "ru": "Голоса ронинов и Ниндзы обновляются вживую.",
        "en": "Ronin and Ninja proposals update live."},
    "advice_ronin": {
        "ru": "🗡️ Ронин #{a} советует #{b} {name}",
        "en": "🗡️ Ronin #{a} proposes #{b} {name}"},
    "advice_ninja": {
        "ru": "❓ Советует #{seat} {name} — источник неизвестен",
        "en": "❓ Proposes #{seat} {name} — source unknown"},
    "advice_none": {"ru": "Советов пока нет.", "en": "No advice yet."},
    "advice_footer": {
        "ru": "Окончательный выбор жертвы — в сообщении с кнопками.",
        "en": "The final victim pick is in the message with buttons."},
})


TEXTS.update({
    # ——— Ночь: заголовки действий ———
    "night_kind_protect": {
        "ru": "🗡 Выберите, кого защитить этой ночью",
        "en": "🗡 Choose whom to protect tonight"},
    "night_kind_check": {
        "ru": "🥋 Выберите, кого проверить этой ночью",
        "en": "🥋 Choose whom to check tonight"},
    "night_kind_kill": {
        "ru": "⚔️ Выберите жертву этой ночью",
        "en": "⚔️ Choose tonight's victim"},
    "night_kind_block": {
        "ru": "🌸 Выберите, кого заблокировать этой ночью",
        "en": "🌸 Choose whom to block tonight"},
    "night_kind_hide": {
        "ru": "🌑 Выберите, чью роль скрыть этой ночью",
        "en": "🌑 Choose whose role to hide tonight"},
    "night_kind_visit": {
        "ru": "🏮 Выберите, кого посетить этой ночью",
        "en": "🏮 Choose whom to visit tonight"},
    "night_kind_origami": {
        "ru": "🦢 Выберите, кому отправить анонимное письмо",
        "en": "🦢 Choose whom to send an anonymous letter to"},
    "night_kind_mafia": {
        "ru": "🎴 Выберите жертву (финальное решение Сёгуна)",
        "en": "🎴 Choose the victim (the Shogun's final call)"},
    "night_kind_ronin": {
        "ru": "🗡 Предложите Сёгуну жертву",
        "en": "🗡 Propose a victim to the Shogun"},
    "night_kind_ninja": {
        "ru": "🥷 Ваш голос фальшивый — выберите цель наблюдения",
        "en": "🥷 Your vote is fake — choose an observation target"},
    # ——— Ночь: подсказка ———
    "night_left": {
        "ru": "⏱ Осталось ≈{n} сек.", "en": "⏱ ≈{n} sec left."},
    "night_mafia_roster": {
        "ru": "👥 <b>Состав мафии:</b> {list}",
        "en": "👥 <b>Mafia roster:</b> {list}"},
    "night_alive": {
        "ru": "🩸 <b>Живые:</b> {list}", "en": "🩸 <b>Alive:</b> {list}"},
    "night_cands": {
        "ru": "🎯 <b>Кандидаты:</b> {list}",
        "en": "🎯 <b>Candidates:</b> {list}"},
    "night_abstain_choice": {"ru": "воздержание", "en": "abstain"},
    "night_your_move": {
        "ru": "✅ Ваш ход: <b>{choice}</b> — можно изменить до конца "
              "ночи.",
        "en": "✅ Your move: <b>{choice}</b> — changeable until the "
              "night ends."},
    "night_full_roster": {
        "ru": "<b>Полный список участников:</b>",
        "en": "<b>Full participant list:</b>"},
    "night_tally_head": {
        "ru": "<b>Счётчик предложений:</b>",
        "en": "<b>Proposal counter:</b>"},
    "night_tally_none": {
        "ru": "Предложений ронинов пока нет.",
        "en": "No ronin proposals yet."},
    "night_ninja_note": {
        "ru": "Ваш голос не влияет на решение — он только в счётчике.",
        "en": "Your vote doesn't affect the decision — it only shows "
              "in the counter."},
    "btn_abstain": {"ru": "🚫 Воздержаться", "en": "🚫 Abstain"},
    # ——— Ночь: события в ЛС ———
    "ev_blocked": {
        "ru": "🌙 Вы заблокированы этой ночью — ваша способность не "
              "сработает.",
        "en": "🌙 You are blocked tonight — your ability won't fire."},
    "ev_check": {
        "ru": "🥋 Результат проверки: <b>{target}</b> (#{seat}) — "
              "<b>{shown}</b>",
        "en": "🥋 Check result: <b>{target}</b> (#{seat}) — "
              "<b>{shown}</b>"},
    "ev_keeper_log_head": {
        "ru": "📜 <b>Журнал проверок Сенсея:</b>",
        "en": "📜 <b>Sensei's check log:</b>"},
    "ev_keeper_log_row": {
        "ru": "• ночь {cycle}: {name} (#{seat}) — {shown}",
        "en": "• night {cycle}: {name} (#{seat}) — {shown}"},
    "ev_keeper_log_empty": {
        "ru": "📜 Журнал проверок Сенсея пока пуст.",
        "en": "📜 The Sensei's check log is empty so far."},
    "ev_origami": {
        "ru": "🕊 <b>Анонимное сообщение:</b>\n«{text}»",
        "en": "🕊 <b>Anonymous message:</b>\n\"{text}\""},
    "ev_vassal": {
        "ru": "🏮 <b>Пересечение ночью!</b>\nК вашей цели приходил "
              "Сёгун: {role} {emoji} #{seat} — {name}.",
        "en": "🏮 <b>A meeting at night!</b>\nThe Shogun visited your "
              "target: {role} {emoji} #{seat} — {name}."},
    "ev_kill_geisha": {
        "ru": "🌸 Ваше ночное убийство сорвано: Гейша заблокировала "
              "вас.",
        "en": "🌸 Your night kill was foiled: the Geisha blocked you."},
    "ev_kill_samurai": {
        "ru": "🗡 Жертва была под защитой Самурая — нападение сорвано.",
        "en": "🗡 The victim was under the Samurai's protection — the "
              "attack failed."},
    "ev_ninja_view": {
        "ru": "🥷 <b>Ночное голосование мафии:</b>\n{rows}",
        "en": "🥷 <b>The mafia night vote:</b>\n{rows}"},
    "ev_shogun_promoted": {
        "ru": "🎴 <b>Вы становитесь новым Сёгуном!</b>\nТеперь вы "
              "принимаете финальное решение о ночном убийстве.",
        "en": "🎴 <b>You are the new Shogun!</b>\nYou now make the "
              "final decision on the night kill."},
    "ev_shogun_died": {
        "ru": "🎴 Сёгун погиб. Новым Сёгуном становится #{seat} {name}.",
        "en": "🎴 The Shogun is dead. #{seat} {name} becomes the new "
              "Shogun."},
    "ev_keeper_promoted": {
        "ru": "📜 <b>Сенсей погиб — вы занимаете его место!</b>\n"
              "Теперь вы Сенсей: каждую ночь проверяйте одного игрока.",
        "en": "📜 <b>The Sensei is dead — you take his place!</b>\n"
              "You are now the Sensei: check one player every night."},
    # ——— Причины смерти ———
    "cause_shogun": {
        "ru": "убит по решению Сёгуна",
        "en": "killed by the Shogun's order"},
    "cause_katana": {
        "ru": "сражён Мастером катаны",
        "en": "slain by the Katana Master"},
    "cause_retaliation": {
        "ru": "погиб вместе с Императором",
        "en": "died together with the Emperor"},
    "cause_lynch": {
        "ru": "казнён по решению города",
        "en": "executed by the town"},
    "cause_duel": {"ru": "погиб в столкновении", "en": "died in the clash"},
    "cause_default": {"ru": "погиб", "en": "died"},
    # ——— Итог ночи ———
    "night_results_head": {
        "ru": "☀️ <b>Наступает день {cycle}.</b>",
        "en": "☀️ <b>Day {cycle} begins.</b>"},
    "night_results_death": {
        "ru": "💀 {who}{role} ({cause_emoji} {cause}).",
        "en": "💀 {who}{role} ({cause_emoji} {cause})."},
    "night_results_role": {"ru": " — {emoji} <b>{title}</b>",
                           "en": " — {emoji} <b>{title}</b>"},
    "night_results_peace": {
        "ru": "Ночь прошла без жертв.",
        "en": "The night passed without victims."},
    "night_results_discuss": {
        "ru": "Обсуждайте и голосуйте.",
        "en": "Discuss and vote."},
    # ——— Счётчик/Ниндзя (engine) ———
    "tally_for": {
        "ru": "  за #{seat} {name} — {n}",
        "en": "  for #{seat} {name} — {n}"},
    "ninja_shogun_votes": {
        "ru": "Сёгун голосует за #{seat} {name}",
        "en": "The Shogun votes for #{seat} {name}"},
    "ninja_no_votes": {"ru": "Пока нет голосов.", "en": "No votes yet."},
    "check_hidden": {
        "ru": "скрыто Тенью 🌑", "en": "hidden by the Shadow 🌑"},
    # ——— Роспись ролей ———
    "roster_alive": {"ru": "жив", "en": "alive"},
    "roster_dead": {"ru": "погиб", "en": "dead"},
    "roster_note_shogun": {
        "ru": " — стал Сёгуном после гибели предыдущего",
        "en": " — became Shogun after the previous one fell"},
    "roster_note_keeper": {
        "ru": " — занял место Сенсея",
        "en": " — took the Sensei's place"},
    "roster_note_veto": {
        "ru": " — использовал вето", "en": " — used the veto"},
})


TEXTS.update({
    # ——— Обсуждение ———
    "discuss_closed": {
        "ru": "🗣 Обсуждение завершено (готовы: {ready}/{total}). "
              "Переходим к голосованию.",
        "en": "🗣 Discussion finished ({ready}/{total} ready). Moving "
              "to the vote."},
    "discuss_left": {"ru": "осталось {n} сек", "en": "{n} sec left"},
    "discuss_secs": {"ru": "{n} сек", "en": "{n} sec"},
    "discuss_head": {
        "ru": "🗣 <b>Обсуждение</b> ({time}) · готовы: "
              "<b>{ready}/{total}</b>",
        "en": "🗣 <b>Discussion</b> ({time}) · ready: "
              "<b>{ready}/{total}</b>"},
    "discuss_body": {
        "ru": "Обсуждайте в чате. Когда все готовы — перейдём к "
              "голосованию досрочно.",
        "en": "Discuss in the chat. When everyone is ready — we'll "
              "move to the vote early."},
    "btn_ready_vote": {"ru": "🗣 Готов голосовать",
                       "en": "🗣 Ready to vote"},
    # ——— Монах ———
    "monk_text": {
        "ru": "🧘 <b>День {cycle}.</b> Выберите игрока, на которого "
              "накладывается защита: за него нельзя голосовать в этот "
              "день. Он будет отмечен {lock} в бюллетене. Повторно "
              "того же игрока защитить нельзя. {time}",
        "en": "🧘 <b>Day {cycle}.</b> Choose a player to protect: no "
              "one can vote for them today. They'll be marked {lock} "
              "on the ballot. Protecting the same player twice is not "
              "allowed. {time}"},
    "monk_left": {"ru": "Осталось ≈{n} сек.", "en": "≈{n} sec left."},
    "monk_window": {"ru": "Окно: {n} сек.", "en": "Window: {n} sec."},
    "monk_closed": {
        "ru": "🧘 Окно Монаха закрыто (день {cycle}).",
        "en": "🧘 The Monk's window closed (day {cycle})."},
    "monk_closed_protected": {
        "ru": " ✅ Защита: #{seat} {name}.",
        "en": " ✅ Protected: #{seat} {name}."},
    "monk_closed_noanswer": {"ru": " Ответа не было.",
                             "en": " No answer was given."},
    # ——— Голосование ———
    "vote_open": {
        "ru": "🗳 <b>Голосование открыто</b>. Голос можно менять; "
              "защищённого Монахом нельзя — он отмечен {lock}.\n\n"
              "{tally}",
        "en": "🗳 <b>The vote is open.</b> You can change your vote; "
              "the Monk's protected player can't be voted — they are "
              "marked {lock}.\n\n{tally}"},
    "vote_closed0": {"ru": "🗳 Голосование закрыто (0 голосов).",
                     "en": "🗳 The vote is closed (0 votes)."},
    "vote_running": {"ru": "🗳 <b>Голосование идёт</b>\n\n",
                     "en": "🗳 <b>Voting in progress</b>\n\n"},
    "tally_none": {"ru": "Пока ни одного голоса.",
                   "en": "No votes yet."},
    "tally_row": {
        "ru": "  #{seat} {name} — {n} {bar}",
        "en": "  #{seat} {name} — {n} {bar}"},
    "tally_abstain": {
        "ru": "🚫 Воздержались: {n}", "en": "🚫 Abstained: {n}"},
    "tally_header_open": {
        "ru": "📋 Итог голосования ({voted}/{alive}):",
        "en": "📋 Vote results ({voted}/{alive}):"},
    "tally_header_live": {
        "ru": "Живых: {alive} · проголосовали: <b>{voted}/{alive}</b>",
        "en": "Alive: {alive} · voted: <b>{voted}/{alive}</b>"},
    "tally_left": {"ru": " · осталось <b>{n}</b> сек",
                   "en": " · <b>{n}</b> sec left"},
    "btn_abstain_short": {"ru": "🚫 Воздержаться", "en": "🚫 Abstain"},
    # ——— Вето и приговор ———
    "veto_offer": {
        "ru": "🏯 Город склоняется к казни #{seat} {name}.\n"
              "Отменить результат голосования? Один раз за игру. "
              "Окно: {n} сек.",
        "en": "🏯 The town leans towards executing #{seat} {name}.\n"
              "Cancel the vote result? Once per game. "
              "Window: {n} sec."},
    "btn_veto_yes": {"ru": "🏯 Отменить голосование",
                     "en": "🏯 Cancel the vote"},
    "btn_veto_no": {"ru": "Оставить", "en": "Keep it"},
    "day_tie": {"ru": "🤝 Ничья в голосовании — казни нет.",
                "en": "🤝 A tie — no execution."},
    "day_noresult": {
        "ru": "Голосование не дало результата — казни нет.",
        "en": "The vote produced no result — no execution."},
    "day_veto": {
        "ru": "🏯 <b>Даймё отменил голосование!</b> #{seat} остаётся "
              "в игре. Даймё больше не имеет способностей.",
        "en": "🏯 <b>The Daimyo cancelled the vote!</b> #{seat} stays "
              "in the game. The Daimyo has no abilities left."},
    "day_lynched": {
        "ru": "⚖️ Казнён #{seat} {name}{role}.",
        "en": "⚖️ Executed #{seat} {name}{role}."},
    # ——— Последнее слово ———
    "last_words_head": {
        "ru": "💬 <b>Последнее слово</b> — {n} сек: {mentions}\n"
              "Один message от каждого; мёртвым в этом чате больше не "
              "писать (наблюдение — /sm status).",
        "en": "💬 <b>Last words</b> — {n} sec: {mentions}\n"
              "One message each; the dead must stay silent in this "
              "chat (spectate via /sm status)."},
    "last_words_echo": {
        "ru": "💬 <b>Последнее слово</b> {name}:\n{body}",
        "en": "💬 <b>Last words</b> {name}:\n{body}"},
    # ——— Финал ———
    "finish_draw_afk": {"ru": "⏸ <b>{note}</b>", "en": "⏸ <b>{note}</b>"},
    "finish_draw": {
        "ru": "🤝 <b>Ничья!</b> За столом не осталось ни одного "
              "игрока.",
        "en": "🤝 <b>Draw!</b> No players left at the table."},
    "finish_town": {"ru": "🏆 <b>Побеждает мирный город!</b>",
                    "en": "🏆 <b>The peaceful town wins!</b>"},
    "finish_mafia": {"ru": "🏆 <b>Побеждает мафия!</b>",
                     "en": "🏆 <b>The mafia wins!</b>"},
    "finish_winners": {"ru": "Победители: {names}",
                       "en": "Winners: {names}"},
    "finish_roster": {"ru": "📜 Роспись ролей:", "en": "📜 Role roster:"},
    "finish_afk": {"ru": "😴 AFK за партию: {seats}",
                   "en": "😴 AFK this game: {seats}"},
    "finish_stats": {
        "ru": "📊 Свои результаты: /sm top — либо кнопка "
              "«{btn}» ниже.",
        "en": "📊 Your results: /sm top — or the \"{btn}\" button "
              "below."},
    "btn_new_game": {"ru": "🔁 Новая партия", "en": "🔁 New game"},
    # ——— Топ ———
    "top_unavailable": {
        "ru": "Таблица лидеров пока недоступна.",
        "en": "The leaderboard is not available right now."},
    "top_empty": {
        "ru": "Пока ни одной игры — станьте первыми: /sm start",
        "en": "No games yet — be the first: /sm start"},
    "top_head": {"ru": "🏆 <b>Топ игроков SENSEI MAFIA</b>",
                 "en": "🏆 <b>SENSEI MAFIA top players</b>"},
    "top_row": {
        "ru": "{place} {name} — {wins} побед из {games} игр",
        "en": "{place} {name} — {wins} wins out of {games} games"},
})


TEXTS.update({
    # ——— Старт ———
    "start_no_lobby": {
        "ru": "Нет открытого набора. /sm start — открыть набор.",
        "en": "No open lobby. /sm start — open one."},
    "start_not_member": {
        "ru": "Вы не участвуете в наборе.",
        "en": "You are not in the lobby."},
    "start_need_min": {
        "ru": "Нужно минимум {n} игроков, сейчас {m}.",
        "en": "At least {n} players are required, currently {m}."},
    "setup_warn_start": {
        "ru": "⏸ Старт отменён: стол настроен на {n} игроков, сейчас "
              "{m}. /sm setup off — снять настройку.",
        "en": "⏸ Start cancelled: the table is set for {n} players, "
              "currently {m}. /sm setup off — clear the setting."},
    "lobby_resume_need": {
        "ru": "↻ Набор продолжается — нужно ровно {n} игроков.",
        "en": "↻ The lobby continues — exactly {n} players needed."},
    "setup_need_exact": {
        "ru": "Нужно ровно {n} игроков под настройку "
              "(/sm setup off — снять).",
        "en": "Exactly {n} players required by the preset "
              "(/sm setup off — clear it)."},
    "game_started": {"ru": "Игра запущена!", "en": "Game started!"},
    "afk_pause": {
        "ru": "Партия приостановлена: нет активности. Ничья.",
        "en": "Game suspended: no activity. Draw."},
    # ——— Управление партией ———
    "stop_none": {"ru": "Активной игры нет.", "en": "No active game."},
    "stop_done": {"ru": "Игра остановлена.", "en": "Game stopped."},
    "stop_lobby_closed": {"ru": "🛑 Набор отменён.",
                          "en": "🛑 Lobby cancelled."},
    "stop_game_cancelled": {"ru": "🛑 Игра отменена организатором.",
                            "en": "🛑 Game cancelled by the organizer."},
    "stop_state_cleared": {
        "ru": "Игра уже завершена — состояние очищено.",
        "en": "The game already ended — state cleared."},
    "setup_head": {"ru": "⚙️ <b>Пресеты состава</b> — /sm setup N:",
                   "en": "⚙️ <b>Roster presets</b> — /sm setup N:"},
    "setup_rule": {
        "ru": "Мафия = ⌊N/3⌋ (минимум 1), остальные — город и особые "
              "роли.",
        "en": "Mafia = ⌊N/3⌋ (minimum 1), the rest are town and "
              "special roles."},
    "setup_row": {"ru": "<b>{n}</b> игроков (мафия {maf}): {titles}",
                  "en": "<b>{n}</b> players (mafia {maf}): {titles}"},
    "setup_now_table": {"ru": "Сейчас: стол на {n} игроков.",
                        "en": "Currently: table for {n} players."},
    "setup_now_default": {
        "ru": "Сейчас: обычная колода (/sm setup off — снять).",
        "en": "Currently: default deck (/sm setup off — clear)."},
    "setup_only_lobby": {
        "ru": "Настроить состав можно только до старта (в наборе).",
        "en": "You can configure the roster only before the start "
              "(in the lobby)."},
    "setup_cleared": {
        "ru": "⚙️ Настройка состава снята — обычная колода.",
        "en": "⚙️ Roster preset cleared — default deck."},
    "setup_range": {
        "ru": "Стол возможен от {min} до {max} игроков. Пресеты: "
              "{sizes} (/sm setup — показать составы).",
        "en": "Table size ranges from {min} to {max} players. "
              "Presets: {sizes} (/sm setup — show rosters)."},
    "setup_applied": {
        "ru": "⚙️ Стол на <b>{n}</b> игроков (мафия {maf}):\n"
              "{titles}\nПресет применится при старте.",
        "en": "⚙️ Table for <b>{n}</b> players (mafia {maf}):\n"
              "{titles}\nThe preset applies at the start."},
    "quick_only_lobby": {
        "ru": "Быстрый режим задаётся до старта (в наборе).",
        "en": "Quick mode is set before the start (in the lobby)."},
    "quick_on": {
        "ru": "⚡ Быстрый режим включён: набор {join}, ночь {night} сек, "
              "обсуждение {discuss} сек, голосование {vote} сек, вето "
              "{veto} сек. /sm quick off — выключить.",
        "en": "⚡ Quick mode on: lobby {join}, night {night} sec, "
              "discussion {discuss} sec, vote {vote} sec, veto {veto} "
              "sec. /sm quick off — turn it off."},
    "quick_off": {
        "ru": "⚡ Быстрый режим выключен — обычные тайминги.",
        "en": "⚡ Quick mode off — default timings."},
    "cancel_none": {"ru": "Активной игры нет.", "en": "No active game."},
    "cancel_ended": {
        "ru": "Партия уже завершена — отменять нечего.",
        "en": "The game already ended — nothing to cancel."},
    "only_organizer": {
        "ru": "Действие доступно только организатору.",
        "en": "Only the organizer can do this."},
    "btn_cancel_game": {"ru": "🚫 Отменить партию",
                        "en": "🚫 Cancel the game"},
    "btn_cancel_keep": {"ru": "❌ Оставить", "en": "❌ Keep it"},
    "cancel_ask": {
        "ru": "⚠️ <b>Отменить партию?</b> Действие необратимо.",
        "en": "⚠️ <b>Cancel the game?</b> This cannot be undone."},
    "cancel_confirm_return": {
        "ru": "Подтвердите отмену кнопкой в чате.",
        "en": "Confirm the cancellation with the button in the chat."},
    "cancel_not_confirmed": {"ru": "❌ Отмена не подтверждена.",
                             "en": "❌ Cancellation not confirmed."},
    "cancel_kept": {"ru": "Партия оставлена.", "en": "The game was kept."},
    "cancel_done": {"ru": "🚫 Партия отменена.",
                    "en": "🚫 Game cancelled."},
    "kick_only_lobby": {
        "ru": "Исключить можно только во время набора.",
        "en": "You can kick only during the lobby."},
    "kick_only_organizer": {
        "ru": "Исключать из набора может только организатор.",
        "en": "Only the organizer can kick from the lobby."},
    "kick_not_found": {"ru": "Игрок {target} не найден в наборе.",
                       "en": "Player {target} not found in the lobby."},
    "kick_no_organizer": {
        "ru": "Организатора исключить нельзя.",
        "en": "The organizer cannot be kicked."},
    "kick_done": {"ru": "🚫 {name} исключён из набора.",
                  "en": "🚫 {name} was kicked from the lobby."},
})


TEXTS.update({
    # ——— Статус ———
    "status_none": {
        "ru": "Активной игры нет. /sm start — открыть набор.",
        "en": "No active game. /sm start — open a lobby."},
    "stage_discuss": {"ru": "обсуждение", "en": "discussion"},
    "stage_monk": {"ru": "Монах выбирает защиту",
                   "en": "the Monk picks a protection"},
    "stage_vote": {"ru": "идёт голосование", "en": "voting in progress"},
    "stage_veto": {"ru": "вето Даймё", "en": "the Daimyo's veto"},
    "stage_tally": {"ru": "подведение итогов", "en": "tallying results"},
    "stage_vote_fallback": {"ru": "голосование", "en": "vote"},
    "phase_day_fmt": {"ru": "☀️ день {cycle} — {stage}",
                      "en": "☀️ day {cycle} — {stage}"},
    "phase_lobby": {"ru": "📋 набор игроков", "en": "📋 player lobby"},
    "phase_night": {"ru": "🌙 ночь {cycle} — ждём ходы",
                    "en": "🌙 night {cycle} — waiting for moves"},
    "phase_day": {"ru": "☀️ день {cycle}", "en": "☀️ day {cycle}"},
    "phase_ended": {"ru": "🏁 завершена", "en": "🏁 finished"},
    "lobby_prompt_note": {
        "ru": " · ⏰ не набралось — решение организатора",
        "en": " · ⏰ not enough players — organizer's call"},
    "lobby_left_note": {"ru": " · осталось {fmt}",
                        "en": " · {fmt} left"},
    "lobby_table_note": {
        "ru": " · ⚙️ стол на {n} (мафия {maf})",
        "en": " · ⚙️ table for {n} (mafia {maf})"},
    "lobby_quick_note": {"ru": " · ⚡ быстрый", "en": " · ⚡ quick"},
    "night_waiting": {
        "ru": "\\n⏳ Ждём ходы: {names}", "en": "\\n⏳ Waiting for: {names}"},
    "night_all_done": {
        "ru": "\\n✅ Все действия приняты — ночь закроется.",
        "en": "\\n✅ All actions in — the night will close."},
    "status_voted": {
        "ru": "\\n🗳 Проголосовали: <b>{voted}/{alive}</b>",
        "en": "\\n🗳 Voted: <b>{voted}/{alive}</b>"},
    "status_leads": {
        "ru": " · 📈 Лидирует: {name} ({n})",
        "en": " · 📈 Leading: {name} ({n})"},
    "lw_active_left": {
        "ru": "\\n💬 Идёт последнее слово (~{n} сек)…",
        "en": "\\n💬 Last words in progress (~{n} sec)…"},
    "lw_active": {"ru": "\\n💬 Идёт последнее слово…",
                  "en": "\\n💬 Last words in progress…"},
    "afk_seats": {"ru": "\\n😴 AFK: {seats}", "en": "\\n😴 AFK: {seats}"},
    "status_head": {
        "ru": "ℹ️ <b>Статус SENSEI MAFIA</b>\\nФаза: {phase}\\n"
              "Игроков: {n} (живых: {alive})\\nУ стола: {players}",
        "en": "ℹ️ <b>SENSEI MAFIA status</b>\\nPhase: {phase}\\n"
              "Players: {n} (alive: {alive})\\nAt the table: {players}"},
    # ——— /sm me ———
    "me_in_lobby": {
        "ru": "Сейчас: набор игроков — роли ещё не разданы.",
        "en": "Now: the lobby — roles not dealt yet."},
    "me_ended": {
        "ru": "Игра завершена — роспись ролей уже опубликована.",
        "en": "The game ended — the role roster is already posted."},
    "me_night": {"ru": "Сейчас: ночь {cycle}.", "en": "Now: night {cycle}."},
    "me_day": {"ru": "Сейчас: день {cycle} — {stage}.",
               "en": "Now: day {cycle} — {stage}."},
    "me_none": {
        "ru": "Вы не участвуете в активной игре. Начните: /sm start",
        "en": "You are not in an active game. Start one: /sm start"},
    "me_in_lobby_wait": {
        "ru": "Вы в наборе, роли раздаются при старте игры. Подождите "
              "начала или /sm status.",
        "en": "You're in the lobby; roles are dealt at the start. "
              "Wait for the start or /sm status."},
    "me_card_head": {
        "ru": "🥷 <b>Ваша роль в SENSEI MAFIA</b>\\n"
              "За столом: <b>#{seat}</b>{alive}",
        "en": "🥷 <b>Your SENSEI MAFIA role</b>\\n"
              "At the table: <b>#{seat}</b>{alive}"},
    "me_out": {"ru": " (выведен из игры)", "en": " (out of the game)"},
    "me_unknown_role": {"ru": "неизвестна", "en": "unknown"},
    "me_dm_fail": {
        "ru": "📩 Не удалось отправить ЛС — откройте личку бота "
              "(/start) и повторите /sm me.",
        "en": "📩 Couldn't send a DM — open the bot's private chat "
              "(/start) and retry /sm me."},
    "me_card_sent": {
        "ru": "✅ Карточка роли отправлена в ЛС.",
        "en": "✅ Role card sent to your DMs."},
    "me_status_none": {
        "ru": "Активной игры нет. /sm start — открыть набор в чате.",
        "en": "No active game. /sm start — open a lobby in the chat."},
    "me_seat_lobby": {
        "ru": "🪑 Вы за столом: #{seat} — роли придут при старте "
              "(/sm me).",
        "en": "🪑 You're at the table: #{seat} — roles come at the "
              "start (/sm me)."},
    "me_role_line": {
        "ru": "🎫 Ваша роль: <b>{title}</b> · #{seat}{mark}",
        "en": "🎫 Your role: <b>{title}</b> · #{seat}{mark}"},
    "me_lw_left": {
        "ru": "💬 Можно написать последнее слово в чат (~{n} сек).",
        "en": "💬 You can write your last words in the chat "
              "(~{n} sec)."},
    "me_lw": {"ru": "💬 Можно написать последнее слово в чат.",
              "en": "💬 You can write your last words in the chat."},
    # ——— Статистика ———
    "stats_unavailable": {
        "ru": "📊 Статистика пока недоступна.",
        "en": "📊 Stats are not available right now."},
    "stats_empty": {
        "ru": "Пока ни одной игры — начните: /sm start (в игровом чате).",
        "en": "No games yet — start one: /sm start (in a game chat)."},
    "stats_best": {
        "ru": "\\n🎱 Частая роль: {emoji} {title} — {n} игр",
        "en": "\\n🎱 Most played role: {emoji} {title} — {n} games"},
    "stats_head": {
        "ru": "📊 <b>Ваша статистика SENSEI MAFIA</b>\\n"
              "Игр: <b>{games}</b> · Побед: <b>{wins}</b> "
              "(<b>{winrate}%</b>)",
        "en": "📊 <b>Your SENSEI MAFIA stats</b>\\n"
              "Games: <b>{games}</b> · Wins: <b>{wins}</b> "
              "(<b>{winrate}%</b>)"},
    "stats_top_ref": {"ru": "\\n\\nТаблица лидеров: /sm top",
                      "en": "\\n\\nLeaderboard: /sm top"},
    # ——— Восстановление ———
    "restore_lobby_head": {
        "ru": "🔄 <b>Набор восстановлен после перезапуска сервера.</b>\\n",
        "en": "🔄 <b>Lobby restored after a server restart.</b>\\n"},
    "restore_night_hint": {
        "ru": "Подсказки по способностям перевыпущены в ЛС — ходы можно "
              "менять до конца ночи.",
        "en": "Ability prompts were re-sent to DMs — you can change "
              "moves until the night ends."},
    "restore_discuss_hint": {
        "ru": "Обсуждение продолжается — кнопка «{btn}» в чате.",
        "en": "The discussion continues — the \"{btn}\" button is in "
              "the chat."},
    "restore_monk_hint": {
        "ru": "День продолжается с этапа Монаха.",
        "en": "The day continues from the Monk's stage."},
    "restore_vote_hint": {
        "ru": "Голосование открыто заново — ваши голоса сохранены.",
        "en": "The vote reopened — your votes are saved."},
    "restore_veto_hint": {
        "ru": "Открыт вопрос вето Даймё.",
        "en": "The Daimyo's veto question is open."},
    "restore_tally_hint": {
        "ru": "День уже подведён — продолжаем.",
        "en": "The day is already tallied — continuing."},
    "restore_default_hint": {
        "ru": "Продолжаем с текущего этапа.",
        "en": "Continuing from the current stage."},
    "restore_active_head": {
        "ru": "🔄 <b>Игра восстановлена после перезапуска сервера.</b>\\n",
        "en": "🔄 <b>Game restored after a server restart.</b>\\n"},
    # ——— Колбэки ———
    "cb_game_over": {"ru": "Игра уже не идёт.", "en": "The game is over."},
    "cb_lobby_closed": {"ru": "Набор уже закрыт.",
                        "en": "The lobby is already closed."},
    "cb_window_open": {
        "ru": "Окно набора ещё открыто — решение не требуется.",
        "en": "The lobby window is still open — no decision needed."},
    "cb_extend_ok": {"ru": "Принято: набор будет продлён.",
                     "en": "Accepted: the lobby will be extended."},
    "cb_close_ok": {"ru": "Принято: набор закрывается.",
                    "en": "Accepted: the lobby is closing."},
    "cb_not_monk": {"ru": "Сейчас не этап Монаха.",
                    "en": "This is not the Monk's stage."},
    "cb_discuss_over": {"ru": "Обсуждение уже закончилось.",
                        "en": "The discussion is already over."},
    "cb_only_alive": {
        "ru": "Готовность подтверждают только живые игроки.",
        "en": "Only alive players can confirm readiness."},
    "cb_ready_off": {"ru": "↩️ Готовность снята.",
                     "en": "↩️ Readiness withdrawn."},
    "cb_ready_on": {"ru": "✅ Готовы к голосованию.",
                    "en": "✅ Ready to vote."},
    "cb_cancel_ended": {
        "ru": "Партия уже завершена — отменять нечего.",
        "en": "The game already ended — nothing to cancel."},
    "cb_not_confirmed": {"ru": "❌ Отмена не подтверждена.",
                         "en": "❌ Cancellation not confirmed."},
    "cb_not_origami": {
        "ru": "Это действие доступно только Оригами.",
        "en": "This action is only available to the Origami."},
    "cb_not_night": {"ru": "Сейчас не ночь.", "en": "It is not night."},
    "cb_bad_target": {"ru": "Этого игрока нельзя выбрать.",
                      "en": "This player can't be chosen."},
    "cb_already_sent": {
        "ru": "Этот игрок уже получал анонимное письмо.",
        "en": "This player already received an anonymous letter."},
    "cb_origami_dm": {
        "ru": "✍️ Адресат: {target}. Пришлите текст анонимного сообщения "
              "в этот чат ЛС (до конца ночи).",
        "en": "✍️ Recipient: {target}. Send the anonymous message text "
              "in this DM chat (before the night ends)."},
    "cb_origami_pick": {
        "ru": "Адресат выбран — теперь пришлите текст сообщения.",
        "en": "Recipient chosen — now send the message text."},
    "cb_night_over": {
        "ru": "Ночь уже закончилась — письмо не отправлено.",
        "en": "The night is over — the letter was not sent."},
    "cb_vote_not_active": {"ru": "Сейчас голосование не идёт.",
                           "en": "There is no vote right now."},
    "cb_answer_taken": {"ru": "Ответ уже принят.",
                        "en": "The answer is already in."},
    "cb_veto_only_daimyo": {"ru": "Вето доступно только Даймё.",
                            "en": "Veto is only available to the "
                                  "Daimyo."},
    "cb_veto_window": {"ru": "Сейчас не окно вето.",
                       "en": "This is not the veto window."},
    "cb_veto_cancelled": {"ru": "Голосование отменено.",
                          "en": "The vote was cancelled."},
    "cb_veto_kept": {"ru": "Голосование оставлено в силе.",
                     "en": "The vote stands."},
})

TEXTS.update({
    "org_default": {"ru": "организатор", "en": "Organizer"},
})


TEXTS.update({
    # ——— Движок: ночные действия ———
    "night_not_in_game": {
        "ru": "Вы не участвуете в игре.",
        "en": "You are not in the game."},
    "night_no_action": {
        "ru": "У вашей роли нет ночного действия.",
        "en": "Your role has no night action."},
    "night_kind_forbidden": {
        "ru": "Недоступное действие для вашей роли.",
        "en": "That action is not available to your role."},
    "night_ok": {"ru": "Действие принято.", "en": "Action recorded."},
    "night_vote_removed": {
        "ru": "Голос снят — вы наблюдаете.",
        "en": "Vote removed — you are spectating."},
    "night_pick_player": {"ru": "Укажите игрока.", "en": "Pick a player."},
    "night_samurai_self": {
        "ru": "Самозащита уже использована в этой игре.",
        "en": "Self-protection was already used in this game."},
    "night_samurai_repeat": {
        "ru": "Этого игрока нельзя защищать две ночи подряд "
              "(до 4 игроков).",
        "en": "This player can't be protected two nights in a row "
              "(with 4+ players)."},
    "night_geisha_repeat": {
        "ru": "Этого игрока нельзя блокировать две ночи подряд.",
        "en": "This player can't be blocked two nights in a row."},
    "night_shadow_repeat": {
        "ru": "Этого игрока уже скрывала Тень.",
        "en": "The Shadow already hid this player."},
    "night_vassal_repeat": {
        "ru": "Нельзя навещать одного игрока дважды, пока живо "
              "больше 4.",
        "en": "You can't visit the same player twice while 5+ are "
              "alive."},
    "night_ronin_self": {
        "ru": "Письмо нужно отправить другому игроку.",
        "en": "The letter must go to another player."},
    "origami_need_text": {
        "ru": "Пришлите текст анонимного сообщения.",
        "en": "Send the anonymous message text."},
    "origami_too_long": {
        "ru": "Сообщение слишком длинное (максимум 400 символов).",
        "en": "The message is too long (400 characters max)."},
    "origami_ok": {
        "ru": "Анонимное сообщение принято.",
        "en": "Anonymous message accepted."},
    "ronin_ok": {
        "ru": "Предложение жертвы принято.",
        "en": "Victim proposal accepted."},
    "ninja_ok": {
        "ru": "Ваш фальшивый голос учтён.",
        "en": "Your fake vote has been counted."},
    # ——— Движок: Монах ———
    "monk_not_day": {
        "ru": "Защита Монаха действует только днём.",
        "en": "The Monk's protection works only during the day."},
    "monk_only": {
        "ru": "Это действие доступно только Монаху.",
        "en": "This action is only available to the Monk."},
    "monk_already": {
        "ru": "Защита на этот день уже выбрана.",
        "en": "Protection for this day is already chosen."},
    "monk_repeat": {
        "ru": "Этот игрок уже был под защитой Монаха в этой игре.",
        "en": "This player was already under the Monk's protection "
              "in this game."},
    "monk_protected_fmt": {
        "ru": "Игрок #{seat} под защитой на этот день.",
        "en": "Player #{seat} is protected for this day."},
    "monk_ok": {"ru": "✅ Защита принята.", "en": "✅ Protection "
                                                 "accepted."},
    # ——— Движок: голосование ———
    "vote_not_active": {
        "ru": "Сейчас не дневное голосование.",
        "en": "There is no daytime vote right now."},
    "vote_only_alive": {
        "ru": "Голосовать могут только живые игроки.",
        "en": "Only alive players can vote."},
    "vote_abstained": {"ru": "Вы воздержались.", "en": "You abstained."},
    "vote_monk_protected": {
        "ru": "Игрок под защитой Монаха — голоса не принимаются.",
        "en": "The player is under the Monk's protection — votes are "
              "not accepted."},
    "vote_recorded": {"ru": "Ваш голос — за #{seat}.",
                      "en": "Your vote is for #{seat}."},
    # ——— Движок: вето ———
    "veto_unavailable": {"ru": "Способность недоступна.",
                         "en": "The ability is unavailable."},
    "veto_only_daimyo": {"ru": "Вето есть только у Даймё.",
                         "en": "Only the Daimyo has a veto."},
    "veto_used": {"ru": "Вето уже использовано.",
                  "en": "The veto was already used."},
    "veto_applied": {
        "ru": "Голосование отменено. Даймё стал обычным мирным "
              "жителем.",
        "en": "The vote was cancelled. The Daimyo became an ordinary "
              "townsfolk."},
})


TEXTS.update({
    # ——— Хендлер ———
    "cmd_duration_bad": {
        "ru": "Длительность набора — целое число минут от 1 до 60 "
              "или quick.\\nНапример: /sm start 10, /sm start quick "
              "или /sm 10.",
        "en": "Lobby length is a whole number of minutes from 1 to 60, "
              "or quick.\\nFor example: /sm start 10, /sm start quick "
              "or /sm 10."},
    "cmd_duration_range": {
        "ru": "Длительность набора — от 1 до 60 минут.\\n"
              "Например: /sm 10 — набор на 10 минут.",
        "en": "Lobby length is 1 to 60 minutes.\\n"
              "For example: /sm 10 — a 10-minute lobby."},
    "unknown_sub": {
        "ru": "Неизвестная подкоманда: <b>{cmd}</b>",
        "en": "Unknown subcommand: <b>{cmd}</b>"},
    "dm_only": {
        "ru": "Эта команда работает в игровом чате. Здесь доступны: "
              "/sm roles, /sm rules, /sm top, /sm me, /sm status, "
              "/sm stats.",
        "en": "This command works in a game chat. Available here: "
              "/sm roles, /sm rules, /sm top, /sm me, /sm status, "
              "/sm stats."},
    "setup_size_hint": {
        "ru": "Укажите размер стола: /sm setup 6 "
              "(или /sm setup off).",
        "en": "Set the table size: /sm setup 6 "
              "(or /sm setup off)."},
    "kick_usage": {
        "ru": "Укажите игрока: /sm kick @username",
        "en": "Specify the player: /sm kick @username"},
    "stop_org": {
        "ru": "Остановить игру может организатор или админ чата.",
        "en": "Only the organizer or a chat admin can stop the game."},
    "join_error": {
        "ru": "Ошибка входа — попробуйте ещё раз.",
        "en": "Failed to join — try again."},
    "error_generic": {"ru": "Ошибка обработки.",
                      "en": "Processing error."},
    # ——— Выбор языка ———
    "lang_usage": {
        "ru": "Язык: /sm lang ru | /sm lang en — организатор меняет "
              "язык чата, игрок — свой личный интерфейс; кнопка 🌐 в "
              "наборе — язык чата (организатор).",
        "en": "Language: /sm lang ru | /sm lang en — the organizer "
              "changes the chat language, a player changes their own "
              "interface; the 🌐 lobby button changes the chat language "
              "(organizer)."},
    "lang_set": {"ru": "🌐 Язык интерфейса: русский.",
                 "en": "🌐 Interface language: English."},
    "lang_only_org": {
        "ru": "Язык меняет только организатор.",
        "en": "Only the organizer can change the language."},
    "lang_bad": {
        "ru": "Нужно lang ru или lang en. Пример: /sm lang en.",
        "en": "Use lang ru or lang en. Example: /sm lang en."},
    "lang_names": {"ru": "русский", "en": "English"},
})

TEXTS.update({
    "lang_ended": {
        "ru": "Игра завершена — язык не меняется.",
        "en": "The game has ended — the language can't be changed."},
})

TEXTS.update({
    "my_lang_set": {
        "ru": "🌐 Ваш интерфейс: {name}.",
        "en": "🌐 Your interface: {name}."},
})

TEXTS.update({
    "lang_status": {
        "ru": "🌐 Язык чата: {chat} · Ваш интерфейс: {mine}",
        "en": "🌐 Chat language: {chat} · Your interface: {mine}"},
    "lang_status_no_game": {
        "ru": "🌐 Партии нет — ваш интерфейс: {mine}",
        "en": "🌐 No game — your interface: {mine}"},
})
