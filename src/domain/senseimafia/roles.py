"""Роли игры «Сенсей Мафия» (Sensei Mafia).

Чистый домен: без Telegram и БД. Каждая роль описана спекой — заголовок,
сторона конфликта, описание для карточки роли и правила ночного действия.
Список ролей и формулировки соответствуют правилам из docs/SENSEIMAFIA.md.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from .emoji import premium


class Alignment(str, Enum):
    """Сторона игры."""

    TOWN = "town"        # мирный город
    MAFIA = "mafia"      # мафия (Сёгун и ронины)
    NEUTRAL = "neutral"  # особые роли со своей победой


class Role(str, Enum):
    EMPEROR = "emperor"
    SAMURAI = "samurai"
    BONSAI = "bonsai"
    ORIGAMI = "origami"
    SENSEI = "sensei"
    KATANA_MASTER = "katana_master"
    MONK = "monk"
    KEEPER = "keeper"
    NINJA = "ninja"
    SHOGUN = "shogun"
    RONIN = "ronin"
    SHADOW = "shadow"
    VASSAL = "vassal"
    GEISHA = "geisha"
    DAIMYO = "daimyo"


@dataclass(frozen=True)
class RoleSpec:
    role: Role
    title: str
    emoji: str
    alignment: Alignment
    side: str            # короткая метка для справки
    summary: str         # одна строка для каталога ролей
    night: str | None    # что делает ночью
    day: str | None      # что делает днём
    win: str             # условие победы


ROLE_SPECS: dict[Role, RoleSpec] = {
    Role.EMPEROR: RoleSpec(
        role=Role.EMPEROR, title="Император", emoji="👑", alignment=Alignment.TOWN,
        side="Город",
        summary="Глава мирного города, два голоса при голосовании.",
        night=None,
        day="Имеет два голоса во время дневного голосования. Если ночью Сёгун "
            "выбирает его жертвой — Сёгун погибает вместе с ним.",
        win="Победа города.",
    ),
    Role.SAMURAI: RoleSpec(
        role=Role.SAMURAI, title="Самурай", emoji="🗡️", alignment=Alignment.TOWN,
        side="Город",
        summary="Каждую ночь защищает одного игрока от ночного убийства.",
        night="Выбирает одного игрока и защищает его от ночного убийства. Может "
              "защитить себя только один раз за игру. Не может защищать одного и "
              "того же игрока две ночи подряд — ограничение снимается, когда в "
              "игре остаётся 4 и меньше игроков.",
        day=None, win="Победа города.",
    ),
    Role.BONSAI: RoleSpec(
        role=Role.BONSAI, title="Бонсай", emoji="🌳", alignment=Alignment.TOWN,
        side="Город",
        summary="Обычный мирный житель без ночных способностей.",
        night=None,
        day="Участвует в дневных обсуждениях и голосованиях.",
        win="Победа города.",
    ),
    Role.ORIGAMI: RoleSpec(
        role=Role.ORIGAMI, title="Оригами", emoji="🦢", alignment=Alignment.TOWN,
        side="Город",
        summary="Каждую ночь шлёт анонимное сообщение другому игроку.",
        night="Отправляет анонимное сообщение другому игроку. Игроки не "
              "повторяются, автор остаётся неизвестным. Сообщение может "
              "содержать любую информацию.",
        day=None, win="Победа города.",
    ),
    Role.SENSEI: RoleSpec(
        role=Role.SENSEI, title="Сенсей", emoji="🥋", alignment=Alignment.TOWN,
        side="Город",
        summary="Каждую ночь проверяет одного игрока и узнаёт его роль.",
        night="Проверяет одного игрока и узнаёт точную роль в эту ночь. "
              "Скрытая Тенью роль не отображается.",
        day=None, win="Победа города.",
    ),
    Role.KATANA_MASTER: RoleSpec(
        role=Role.KATANA_MASTER, title="Мастер катаны", emoji="⚔️",
        alignment=Alignment.NEUTRAL, side="Особая",
        summary="Каждую ночь убивает любого игрока. Победа — выжить до конца.",
        night="Выбирает любого игрока и убивает его: Императора, Сёгуна, "
              "Ронина, Самурая, Тень, Вассала и остальных. Ночью видит полный "
              "список участников. Если убивает Императора — погибает вместе с ним.",
        day=None,
        win="Особая: побеждает, если выжил к концу игры.",
    ),
    Role.MONK: RoleSpec(
        role=Role.MONK, title="Монах", emoji="🧘", alignment=Alignment.TOWN,
        side="Город",
        summary="Перед голосованием защищает игрока: за него нельзя голосовать.",
        night=None,
        day="Перед каждым дневным голосованием выбирает одного игрока и "
            "накладывает защиту: за защищённого нельзя отдать голос. Защита "
            "действует только в рамках одного дня. Игроки не повторяются.",
        win="Победа города.",
    ),
    Role.KEEPER: RoleSpec(
        role=Role.KEEPER, title="Хранитель", emoji="📜", alignment=Alignment.TOWN,
        side="Город",
        summary="Помощник Сенсея: видит все его проверки.",
        night="Каждую ночь получает список всех проверок Сенсея: кого проверял "
              "и какие роли обнаружены. Если Сенсей погибает — автоматически "
              "занимает его место, получает роль Сенсея и проверяет игроков сам.",
        day=None, win="Победа города.",
    ),
    Role.NINJA: RoleSpec(
        role=Role.NINJA, title="Ниндзя", emoji="🥷", alignment=Alignment.TOWN,
        side="Город",
        summary="Видит ночное голосование мафии; его собственный голос фальшивый.",
        night="Присутствует на ночном голосовании мафии: видит, как голосуют "
              "Сёгун и ронины. Его собственный голос фальшивый — он попадает в "
              "счётчик, который видит Сёгун, но на решение не влияет.",
        day=None, win="Победа города.",
    ),
    Role.SHOGUN: RoleSpec(
        role=Role.SHOGUN, title="Сёгун", emoji="🎴", alignment=Alignment.MAFIA,
        side="Мафия",
        summary="Глава мафии, принимает окончательное решение о ночном убийстве.",
        night="Вместе с ронинами выбирает жертву и принимает окончательное "
              "решение о ночном нападении. Если Сёгун выбывает — его место "
              "занимает случайный игрок с ролью Ронин.",
        day=None, win="Победа мафии.",
    ),
    Role.RONIN: RoleSpec(
        role=Role.RONIN, title="Ронин", emoji="🗡️", alignment=Alignment.MAFIA,
        side="Мафия",
        summary="Помощник Сёгуна, предлагает жертвы ночью.",
        night="Помогает Сёгуну: каждую ночь предлагает жертву. Может выполнять "
              "специальные поручения главы мафии. Окончательное решение за Сёгуном.",
        day=None, win="Победа мафии.",
    ),
    Role.SHADOW: RoleSpec(
        role=Role.SHADOW, title="Тень", emoji="🌑", alignment=Alignment.NEUTRAL,
        side="Особая",
        summary="Скрывает роль игрока от проверок. Победа — выжить до конца.",
        night="Каждую ночь скрывает роль выбранного игрока: она не отображается "
              "при проверке Сенсея. Не может выбирать одного игрока повторно.",
        day=None, win="Особая: побеждает, если выжил к концу игры.",
    ),
    Role.VASSAL: RoleSpec(
        role=Role.VASSAL, title="Вассал", emoji="🏮", alignment=Alignment.TOWN,
        side="Город",
        summary="Навещает игроков и узнаёт Сёгуна, если приходит к нему же.",
        night="Каждую ночь выбирает одного жителя, к которому отправляется. Не "
              "может посещать одного и того же игрока повторно, пока в игре не "
              "останется 4 и меньше игроков. Если к выбранному игроку ночью "
              "приходит Сёгун — Вассал получает сообщение о роли и нике Сёгуна.",
        day=None, win="Победа города.",
    ),
    Role.GEISHA: RoleSpec(
        role=Role.GEISHA, title="Гейша", emoji="🌸", alignment=Alignment.TOWN,
        side="Город",
        summary="Блокирует ночную способность игрока; блок Сёгуна отменяет убийство.",
        night="Каждую ночь выбирает одного игрока и блокирует его ночную "
              "способность на эту ночь. Не может выбирать одного игрока две ночи "
              "подряд. Если выбирает Сёгуна — убийство не происходит.",
        day=None, win="Победа города.",
    ),
    Role.DAIMYO: RoleSpec(
        role=Role.DAIMYO, title="Даймё", emoji="🏯", alignment=Alignment.TOWN,
        side="Город",
        summary="Один раз за игру отменяет результат дневного голосования.",
        night=None,
        day="Один раз за игру может отменить результат дневного голосования. "
            "После использования способности становится обычным мирным жителем.",
        win="Победа города.",
    ),
}

# Английские версии спек (та же структура полей). Отсутствующее поле
# означает «перевода нет» — берём русское (fallback покрыт тестом).
ROLE_SPECS_EN: dict[Role, dict[str, str]] = {
    Role.EMPEROR: {
        "title": "Emperor", "side": "Town",
        "summary": "Head of the town with two votes during day voting.",
        "day": "Has two votes in day voting. If the Shogun picks him as "
               "the night victim — the Shogun dies together with him.",
        "win": "Town wins.",
    },
    Role.SAMURAI: {
        "title": "Samurai", "side": "Town",
        "summary": "Every night protects one player from a night kill.",
        "night": "Chooses one player and protects them from a night kill. "
                 "Can protect himself only once per game. Cannot protect "
                 "the same player two nights in a row — the restriction "
                 "lifts when 4 or fewer players remain.",
        "win": "Town wins.",
    },
    Role.BONSAI: {
        "title": "Bonsai", "side": "Town",
        "summary": "A plain townsperson with no night abilities.",
        "day": "Takes part in day discussions and voting.",
        "win": "Town wins.",
    },
    Role.ORIGAMI: {
        "title": "Origami", "side": "Town",
        "summary": "Every night sends an anonymous message to another player.",
        "night": "Sends an anonymous message to another player. Players "
                 "don't repeat and the author stays unknown. The message "
                 "may contain any information.",
        "win": "Town wins.",
    },
    Role.SENSEI: {
        "title": "Sensei", "side": "Town",
        "summary": "Every night checks one player and learns their role.",
        "night": "Checks one player and learns their exact role that night. "
                 "A role hidden by the Shadow is not shown.",
        "win": "Town wins.",
    },
    Role.KATANA_MASTER: {
        "title": "Katana Master", "side": "Neutral",
        "summary": "Every night kills any player. Wins by surviving to the end.",
        "night": "Chooses any player and kills them: the Emperor, Shogun, "
                 "Ronin, Samurai, Shadow, Vassal and others. At night sees "
                 "the full participant list. If he kills the Emperor — he "
                 "dies together with him.",
        "win": "Neutral: wins if he survives until the end of the game.",
    },
    Role.MONK: {
        "title": "Monk", "side": "Town",
        "summary": "Before voting protects a player: they cannot be voted for.",
        "day": "Before each day vote chooses one player and grants "
               "protection: the protected cannot be voted for. Protection "
               "lasts only for that day. Players don't repeat.",
        "win": "Town wins.",
    },
    Role.KEEPER: {
        "title": "Keeper", "side": "Town",
        "summary": "Sensei's helper: sees all his checks.",
        "night": "Every night receives the list of all Sensei's checks: "
                 "whom he checked and which roles were found. If the Sensei "
                 "dies — automatically takes his place, becomes the Sensei "
                 "and checks players himself.",
        "win": "Town wins.",
    },
    Role.NINJA: {
        "title": "Ninja", "side": "Town",
        "summary": "Sees the mafia night vote; his own vote is fake.",
        "night": "Present at the mafia night vote: sees how the Shogun and "
                 "ronins vote. His own vote is fake — it goes into the "
                 "Shogun's counter but doesn't affect the decision.",
        "win": "Town wins.",
    },
    Role.SHOGUN: {
        "title": "Shogun", "side": "Mafia",
        "summary": "Head of the mafia, makes the final decision on the "
                   "night kill.",
        "night": "Together with the ronins picks the victim and makes the "
                 "final decision on the night attack. If the Shogun falls — "
                 "a random Ronin takes his place.",
        "win": "Mafia wins.",
    },
    Role.RONIN: {
        "title": "Ronin", "side": "Mafia",
        "summary": "Shogun's helper, proposes victims at night.",
        "night": "Helps the Shogun: every night proposes a victim. Can "
                 "carry out special orders of the mafia boss. The final "
                 "decision is the Shogun's.",
        "win": "Mafia wins.",
    },
    Role.SHADOW: {
        "title": "Shadow", "side": "Neutral",
        "summary": "Hides a player's role from checks. Wins by surviving "
                   "to the end.",
        "night": "Every night hides the chosen player's role: it is not "
                 "shown on the Sensei's check. Cannot pick the same player "
                 "twice.",
        "win": "Neutral: wins if she survives until the end of the game.",
    },
    Role.VASSAL: {
        "title": "Vassal", "side": "Town",
        "summary": "Visits players and learns the Shogun if he visits him.",
        "night": "Every night chooses one villager to visit. Cannot visit "
                 "the same player again while more than 4 players remain. "
                 "If the Shogun also visits the chosen player at night — "
                 "the Vassal learns the Shogun's role and nickname.",
        "win": "Town wins.",
    },
    Role.GEISHA: {
        "title": "Geisha", "side": "Town",
        "summary": "Blocks a player's night ability; blocking the Shogun "
                   "cancels the kill.",
        "night": "Every night chooses one player and blocks their night "
                 "ability for that night. Cannot choose the same player two "
                 "nights in a row. If she chooses the Shogun — the kill "
                 "doesn't happen.",
        "win": "Town wins.",
    },
    Role.DAIMYO: {
        "title": "Daimyo", "side": "Town",
        "summary": "Once per game cancels the result of a day vote.",
        "day": "Once per game may cancel the result of a day vote. After "
               "using the ability becomes a plain townsperson.",
        "win": "Town wins.",
    },
}


def spec_field(spec: RoleSpec, field: str, lang: str) -> str | None:
    """Поле спеки на языке партии (EN при наличии, иначе RU)."""
    if lang == "en":
        en = ROLE_SPECS_EN.get(spec.role, {}).get(field)
        if en is not None:
            return en
    return getattr(spec, field)


def role_title(role: Role, lang: str = "ru") -> str:
    return spec_field(ROLE_SPECS[role], "title", lang) or ROLE_SPECS[role].title


# Минимальное/максимальное число игроков.
MIN_PLAYERS = 5
MAX_PLAYERS = 15

# Порядок добавления особых ролей в колоду: (роль, минимум игроков).
# Чем выше строка, тем раньше роль попадает в игру при нехватке мест.
_SPECIAL_SLOTS: tuple[tuple[Role, int], ...] = (
    (Role.SAMURAI, 5),
    (Role.SENSEI, 5),
    (Role.MONK, 6),
    (Role.EMPEROR, 7),
    (Role.KEEPER, 7),
    (Role.DAIMYO, 8),
    (Role.ORIGAMI, 8),
    (Role.NINJA, 9),
    (Role.GEISHA, 9),
    (Role.VASSAL, 10),
    (Role.KATANA_MASTER, 10),
    (Role.SHADOW, 11),
)

MAFIA_ROLES: frozenset[Role] = frozenset({Role.SHOGUN, Role.RONIN})
NEUTRAL_ROLES: frozenset[Role] = frozenset({Role.KATANA_MASTER, Role.SHADOW})


def alignment_of(role: Role | None) -> Alignment | None:
    """Сторона роли (по текущей роли — после повышений она может меняться)."""
    if role is None:
        return None
    return ROLE_SPECS[role].alignment


def mafia_count_for(players: int) -> int:
    """Сколько мест отдать мафии: 2 на малых числах, 3 с 12 игроков."""
    if players < MIN_PLAYERS:
        return 2
    return max(2, round(players / 4.5))


# Пресеты, которые показывает /sm setup без аргументов.
SETUP_SIZES: tuple[int, ...] = (5, 6, 8, 10, 12, 15)


def setup_mafia_count(players: int) -> int:
    """Мафия пресета: ⌊N/3⌋, минимум 1 (см. docs/SENSEIMAFIA.md §7)."""
    return max(1, players // 3)


def build_setup(players: int) -> list[Role]:
    """Колода пресета /sm setup N: ровно N ролей, мафия ⌊N/3⌋ (мин 1),
    остальные — особые роли по приоритету и Бонсай-заполнитель."""
    if not MIN_PLAYERS <= players <= MAX_PLAYERS:
        raise ValueError(
            f"setup players must be {MIN_PLAYERS}..{MAX_PLAYERS}, "
            f"got {players}")
    maf = setup_mafia_count(players)
    slots = players - maf
    specials: list[Role] = []
    for role, min_n in _SPECIAL_SLOTS:
        if len(specials) >= slots:
            break
        if players >= min_n:
            specials.append(role)
    deck = [Role.SHOGUN] + [Role.RONIN] * (maf - 1) + specials
    deck += [Role.BONSAI] * (players - len(deck))
    return deck


def build_deck(players: int) -> list[Role]:
    """Колода на N игроков: Сёгун + ронины + особые роли + Бонсай-заполнитель.

    На 15 игроках в колоде помещаются все 12 особых ролей (2 ронина и Сёгун
    — 15 мест, Бонсай-заполнитель не нужен). На меньших числах одна резервная
    достаётся Бонсаю, а особые роли добавляются по приоритету.
    """
    if not MIN_PLAYERS <= players <= MAX_PLAYERS:
        raise ValueError(f"players must be {MIN_PLAYERS}..{MAX_PLAYERS}, got {players}")
    maf = mafia_count_for(players)
    # На полном столе — все особые роли; раньше зарезервируем место Бонсаю.
    reserve = 0 if players >= MAX_PLAYERS else 1
    slots = players - maf - reserve
    specials: list[Role] = []
    for role, min_n in _SPECIAL_SLOTS:
        if len(specials) >= slots:
            break
        if players >= min_n:
            specials.append(role)
    deck = [Role.SHOGUN] + [Role.RONIN] * (maf - 1) + specials
    deck += [Role.BONSAI] * (players - len(deck))
    return deck


def role_card(role: Role, lang: str = "ru") -> str:
    """Карточка роли для ЛС игрока (язык партии)."""
    spec = ROLE_SPECS[role]
    title = spec_field(spec, "title", lang) or spec.title
    side = spec_field(spec, "side", lang) or spec.side
    night = spec_field(spec, "night", lang)
    day = spec_field(spec, "day", lang)
    win = spec_field(spec, "win", lang) or spec.win
    night_label = "Ночь:" if lang != "en" else "Night:"
    day_label = "День:" if lang != "en" else "Day:"
    lines = [f"{premium(spec.emoji)} <b>{title}</b> — {side}"]
    if spec.night and night:
        lines.append(f"{premium('🌙')} {night_label} {night}")
    if spec.day and day:
        lines.append(f"{premium('☀️')} {day_label} {day}")
    lines.append(f"🏆 {win}")
    return "\n".join(lines)


def roles_catalog(lang: str = "ru") -> str:
    """Полный каталог ролей для /sm roles."""
    if lang == "en":
        groups = (
            ("👑 Town", Alignment.TOWN),
            ("🎴 Mafia", Alignment.MAFIA),
            ("🌑 Neutral roles", Alignment.NEUTRAL),
        )
    else:
        groups = (
            ("👑 Мирный город", Alignment.TOWN),
            ("🎴 Мафия", Alignment.MAFIA),
            ("🌑 Особые роли", Alignment.NEUTRAL),
        )
    out: list[str] = []
    for header, alignment in groups:
        out.append(f"<b>{header}</b>")
        for spec in ROLE_SPECS.values():
            if spec.alignment is alignment:
                title = spec_field(spec, "title", lang) or spec.title
                summary = spec_field(spec, "summary", lang) or spec.summary
                out.append(f"{premium(spec.emoji)} <b>{title}</b> — {summary}")
        out.append("")
    return "\n".join(out).strip()
