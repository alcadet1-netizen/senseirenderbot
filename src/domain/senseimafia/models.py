"""Модели состояния игры «Сенсей Мафия».

Только данные: фазы, игроки, ночные действия, результаты. Логика — в engine.py.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

from .roles import Role


class Phase(str, Enum):
    LOBBY = "lobby"       # идёт набор игроков
    NIGHT = "night"       # ночное голосование и способности
    DAY = "day"           # дневное обсуждение и голосование
    ENDED = "ended"


class NightKind(str, Enum):
    PROTECT = "protect"    # Самурай
    CHECK = "check"        # Сенсей / Хранитель
    KILL = "kill"          # Мастер катаны
    BLOCK = "block"        # Гейша
    HIDE = "hide"          # Тень
    VISIT = "visit"        # Вассал
    ORIGAMI = "origami"    # Оригами (текст — вторым шагом)
    MAFIA = "mafia"        # Сёгун: окончательный выбор жертвы
    RONIN = "ronin"        # Ронин: предложение жертвы
    NINJA = "ninja"        # Ниндзя: фальшивый голос (0 = воздержаться)
    MONK = "monk"          # Монах: дневная защита (отдельная фаза)


# Какие роли ходят ночью и каким действием.
NIGHT_KIND_BY_ROLE: dict[Role, NightKind] = {
    Role.SAMURAI: NightKind.PROTECT,
    Role.SENSEI: NightKind.CHECK,
    Role.KATANA_MASTER: NightKind.KILL,
    Role.GEISHA: NightKind.BLOCK,
    Role.SHADOW: NightKind.HIDE,
    Role.VASSAL: NightKind.VISIT,
    Role.ORIGAMI: NightKind.ORIGAMI,
    Role.SHOGUN: NightKind.MAFIA,
    Role.RONIN: NightKind.RONIN,
    Role.NINJA: NightKind.NINJA,
}

# Обязательные участники ночи: без их действия ночь не завершается раньше
# таймера. Ронины и Ниндзя необязательны — их голоса вспомогательные.
REQUIRED_NIGHT_ROLES: frozenset[Role] = frozenset({
    Role.SAMURAI, Role.SENSEI, Role.KATANA_MASTER, Role.GEISHA,
    Role.SHADOW, Role.VASSAL, Role.ORIGAMI, Role.SHOGUN,
})


@dataclass
class Player:
    user_id: int
    name: str
    username: str | None
    seat: int                      # порядковый номер за столом (с 1)
    role: Role | None = None       # текущая роль (после повышений меняется)
    original_role: Role | None = None
    alive: bool = True
    dm_ok: bool = True             # удалось ли доставить ЛС при входе
    lang: str = "ru"               # язык личных текстов игрока (клиент ТГ)

    # --- постоянные ограничения способностей (ведутся за всю игру) ---
    self_protect_used: bool = False
    samurai_last: int | None = None
    geisha_last: int | None = None
    shadow_used: set[int] = field(default_factory=set)
    vassal_visited: set[int] = field(default_factory=set)
    origami_sent: set[int] = field(default_factory=set)
    monk_used: set[int] = field(default_factory=set)
    veto_used: bool = False

    @property
    def label(self) -> str:
        if self.username:
            return f"@{self.username}"
        return self.name

    def mention(self) -> str:
        if self.username:
            return f"@{self.username}"
        return self.name


@dataclass
class NightAction:
    actor_id: int
    kind: NightKind
    target: int | None = None   # номер игрока (0 = воздержание для Ниндзя)
    text: str | None = None     # текст анонимного письма Оригами


@dataclass
class CheckEntry:
    """Одна проверка Сенсея — её видит Хранитель."""

    cycle: int
    checker_id: int
    checker_name: str
    target_seat: int
    target_name: str
    shown: str                   # название роли или «скрыто Тенью»


@dataclass
class Death:
    seat: int
    user_id: int
    name: str
    role: Role | None
    original_role: Role | None
    cause: str                   # shogun / katana / retaliation / lynch


@dataclass
class GameEvent:
    """Служебное событие ночи для доставки в ЛС (читает сервис)."""

    kind: str
    user_id: int
    payload: dict = field(default_factory=dict)


@dataclass
class NightResult:
    deaths: list[Death] = field(default_factory=list)
    events: list[GameEvent] = field(default_factory=list)
    blocked_seats: list[int] = field(default_factory=list)
    hidden_seat: int | None = None
    mafia_target: int | None = None
    kill_blocked: str | None = None   # «geisha» | «protect» — почему сорвано


@dataclass
class TallyResult:
    counts: dict[int, int] = field(default_factory=dict)   # номер -> голоса
    by_voter: dict[int, int] = field(default_factory=dict) # voter_id -> 0|номер
    abstain: list[int] = field(default_factory=list)       # voter_id воздержались
    top_seat: int | None = None
    tied: bool = False


@dataclass
class WinnerInfo:
    alignment: str | None        # 'town' | 'mafia' | None (ничья)
    winners: list[int]           # user_id победителей
    town_won: bool = False
    mafia_won: bool = False
    draw: bool = False
    note: str = ""               # причина остановки (AFK): без неё —
                                 # обычная ничья «за столом никого нет»


@dataclass
class Game:
    chat_id: int
    started_by: int
    phase: Phase = Phase.LOBBY
    cycle: int = 0                      # номер ночи/дня (1..)
    # Этап текущего дня: "" | monk | vote | veto — по нему сервис
    # возобновляет день после рестарта Render (см. serialize.py).
    day_stage: str = ""
    players: list[Player] = field(default_factory=list)

    # --- текущая ночь ---
    night: dict[int, NightAction] = field(default_factory=dict)
    ronin_proposals: dict[int, int] = field(default_factory=dict)
    ninja_fake: int | None = None
    hidden_seats: set[int] = field(default_factory=set)

    # --- текущий день ---
    votes: dict[int, int] = field(default_factory=dict)   # voter -> номер (0 = abstain)
    monk_protected: int | None = None
    # Этап обсуждения: живые нажимают «Готов голосовать» (в снимок —
    # рестарт продолжает обсуждение с сохранённой готовностью).
    discuss_ready: set[int] = field(default_factory=set)

    # --- журналы и накопленное ---
    check_log: list[CheckEntry] = field(default_factory=list)
    winner: WinnerInfo | None = None
    # AFK-флаги за всю партию (для логов и /sm status) — в снимок.
    afk: set[int] = field(default_factory=set)
    # Пресет состава (/sm setup N) и быстрый режим (/sm quick) — в снимок.
    setup: int | None = None
    quick: bool = False
    lang: str = "ru"        # язык партии: ru | en (/sm lang)
