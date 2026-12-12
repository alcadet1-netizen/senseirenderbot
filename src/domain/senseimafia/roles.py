"""Роли игры «Синкей-мафия» (Sensei Mafia).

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


def role_card(role: Role) -> str:
    """Карточка роли для ЛС игрока."""
    spec = ROLE_SPECS[role]
    lines = [f"{spec.emoji} <b>{spec.title}</b> — {spec.side}"]
    if spec.night:
        lines.append(f"{premium('🌙')} Ночь: {spec.night}")
    if spec.day:
        lines.append(f"{premium('☀️')} День: {spec.day}")
    lines.append(f"🏆 {spec.win}")
    return "\n".join(lines)


def roles_catalog() -> str:
    """Полный каталог ролей для /sm roles."""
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
                out.append(f"{spec.emoji} <b>{spec.title}</b> — {spec.summary}")
        out.append("")
    return "\n".join(out).strip()
