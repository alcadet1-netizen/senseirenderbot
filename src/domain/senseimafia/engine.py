"""Движок «Сенсей Мафия»: чистая игровая логика без Telegram и БД.

Порядок ночного разрешения (зафиксирован в docs/SENSEIMAFIA.md):
  1. Гейша блокирует цель (блок применяется ко всем, кроме самой Гейши).
  2. Тень скрывает роль цели от проверок этой ночи.
  3. Самурай защищает цель (правила повторов проверяются при отправке).
  4. Сенсей (или Хранитель на его месте) проверяет цель.
  5. Оригами готовит анонимное письмо.
  6. Вассал посещает цель: пересечение с визитом Сёгуна — разведка.
  7. Убийство Сёгуна (финальный выбор, иначе топ предложений ронинов).
  8. Убийство Мастера катаны.
  9. Смерти применяются, падают повышения (Сёгун -> ронин, Сенсей -> Хранитель).
"""

from __future__ import annotations

import random

from .emoji import premium
from .i18n import t
from .models import (
    NIGHT_KIND_BY_ROLE,
    REQUIRED_NIGHT_ROLES,
    CheckEntry,
    Death,
    Game,
    GameEvent,
    NightAction,
    NightKind,
    NightResult,
    Phase,
    Player,
    TallyResult,
    WinnerInfo,
)
from .roles import (
    MAFIA_ROLES,
    MAX_PLAYERS,
    ROLE_SPECS,
    Alignment,
    Role,
    alignment_of,
    build_deck,
    build_setup,
    spec_field,
)

__all__ = [
    "Game", "Player", "Phase", "NightKind", "NightResult", "TallyResult",
    "WinnerInfo", "Death", "CheckEntry", "GameEvent",
    "create_game", "add_player", "remove_player", "assign_roles", "begin_night",
    "submit_night", "night_required", "night_complete", "resolve_night",
    "begin_day", "monk_candidates", "submit_monk", "vote_candidates",
    "cast_vote", "tally_votes", "apply_lynch", "apply_veto", "apply_deaths",
    "check_winner", "ninja_view", "shogun_tally", "roster_text",
    "player_by_user", "player_by_seat", "alive_players", "alive_mafia",
]

# ---------------------------------------------------------------------------
# Базовые доступы
# ---------------------------------------------------------------------------

def create_game(chat_id: int, started_by: int) -> Game:
    return Game(chat_id=chat_id, started_by=started_by)


def player_by_user(game: Game, user_id: int) -> Player | None:
    for p in game.players:
        if p.user_id == user_id:
            return p
    return None


def player_by_seat(game: Game, seat: int) -> Player | None:
    for p in game.players:
        if p.seat == seat:
            return p
    return None


def alive_players(game: Game) -> list[Player]:
    return [p for p in game.players if p.alive]


def alive_mafia(game: Game) -> list[Player]:
    return [p for p in alive_players(game) if p.role in MAFIA_ROLES]


# ---------------------------------------------------------------------------
# Набор и раздача
# ---------------------------------------------------------------------------

def add_player(game: Game, user_id: int, name: str, username: str | None,
               lang: str = "ru") -> tuple[bool, str]:
    if game.phase is not Phase.LOBBY:
        return False, t(lang, "add_not_lobby")
    if player_by_user(game, user_id) is not None:
        return False, t(lang, "add_already")
    if len(game.players) >= MAX_PLAYERS:
        return False, t(lang, "add_full", mx=MAX_PLAYERS)
    seat = (max((p.seat for p in game.players), default=0)) + 1
    game.players.append(Player(user_id=user_id, name=name, username=username,
                               seat=seat, lang=lang))
    return True, t(lang, "add_ok", seat=seat)


def remove_player(game: Game, user_id: int, lang: str = "ru") -> tuple[bool, str]:
    if game.phase is not Phase.LOBBY:
        return False, t(lang, "remove_not_lobby")
    player = player_by_user(game, user_id)
    if player is None:
        return False, t(lang, "remove_not_in")
    game.players.remove(player)
    # Перенумерация, чтобы номера шли подряд.
    for idx, p in enumerate(game.players, start=1):
        p.seat = idx
    return True, t(lang, "remove_ok")


def assign_roles(game: Game, roles: list[Role], rng: random.Random | None = None) -> None:
    """Раздать роли (перемешивается колода build_deck или готовый список)."""
    if game.phase is not Phase.LOBBY:
        raise ValueError("roles can be assigned only in the lobby")
    if len(roles) != len(game.players):
        raise ValueError("roles count must match players count")
    if rng is not None:
        roles = list(roles)
        rng.shuffle(roles)
    for player, role in zip(game.players, roles, strict=True):
        player.role = role
        player.original_role = role
    # Фаза не меняется: карточки раздаются в лобби, первая ночь
    # открывается явно через begin_night().


def start_game(game: Game, rng: random.Random | None = None) -> None:
    """Собрать колоду и раздать роли: пресет /sm setup, если задан."""
    deck = (build_setup(game.setup)
            if game.setup is not None
            else build_deck(len(game.players)))
    assign_roles(game, deck, rng=rng)


# ---------------------------------------------------------------------------
# Ночь: приём действий
# ---------------------------------------------------------------------------

def begin_night(game: Game) -> None:
    game.cycle += 1
    game.phase = Phase.NIGHT
    game.night.clear()
    game.ronin_proposals.clear()
    game.ninja_fake = None
    game.hidden_seats.clear()


def _kind_of(player: Player) -> NightKind | None:
    if player.role is None:
        return None
    return NIGHT_KIND_BY_ROLE.get(player.role)


def night_required(game: Game) -> set[int]:
    """user_id игроков, чьё действие обязательно для раннего завершения ночи."""
    return {
        p.user_id for p in alive_players(game)
        if p.role in REQUIRED_NIGHT_ROLES
    }


def night_complete(game: Game) -> bool:
    return night_required(game).issubset(game.night.keys())


def submit_night(
    game: Game,
    user_id: int,
    kind: NightKind,
    target: int | None,
    text: str | None = None,
) -> tuple[bool, str]:
    """Проверить и записать ночное действие. Повторная отправка заменяет прежнюю."""
    if game.phase is not Phase.NIGHT:
        return False, t(game.lang, "cb_not_night")
    actor = player_by_user(game, user_id)
    lang = actor.lang
    if actor is None or not actor.alive:
        return False, t(lang, "night_not_in_game")
    expected = _kind_of(actor)
    if expected is None:
        return False, t(lang, "night_no_action")
    if expected is not kind:
        return False, t(lang, "night_kind_forbidden")

    alive_n = len(alive_players(game))

    if kind is NightKind.NINJA:
        if target == 0:
            game.night[user_id] = NightAction(actor_id=user_id, kind=kind, target=0)
            return True, t(lang, "night_vote_removed")
        if target is None:
            return False, t(lang, "night_pick_player")
    else:
        if target is None or target <= 0:
            return False, t(lang, "night_pick_player")
    target_player = player_by_seat(game, target) if target else None
    if kind is not NightKind.NINJA or target:
        if target_player is None or not target_player.alive:
            return False, t(lang, "cb_bad_target")

    # --- ограничения конкретных ролей ---
    if kind is NightKind.PROTECT:
        if target == actor.seat:
            if actor.self_protect_used:
                return False, t(lang, "night_samurai_self")
        if target == actor.samurai_last and alive_n > 4:
            return False, t(lang, "night_samurai_repeat")

    elif kind is NightKind.BLOCK:
        if target == actor.geisha_last:
            return False, t(lang, "night_geisha_repeat")

    elif kind is NightKind.HIDE:
        if target in actor.shadow_used:
            return False, t(lang, "night_shadow_repeat")

    elif kind is NightKind.VISIT:
        if target in actor.vassal_visited and alive_n > 4:
            return False, t(lang, "night_vassal_repeat")

    elif kind is NightKind.ORIGAMI:
        if target == actor.seat:
            return False, t(lang, "night_ronin_self")
        if target in actor.origami_sent:
            return False, t(lang, "cb_already_sent")
        clean = (text or "").strip()
        if not clean:
            return False, t(lang, "origami_need_text")
        if len(clean) > 400:
            return False, t(lang, "origami_too_long")
        game.night[user_id] = NightAction(
            actor_id=user_id, kind=kind, target=target, text=clean)
        return True, t(lang, "origami_ok")

    if kind is NightKind.RONIN:
        game.ronin_proposals[user_id] = target
        game.night[user_id] = NightAction(actor_id=user_id, kind=kind, target=target)
        return True, t(lang, "ronin_ok")

    if kind is NightKind.NINJA:
        game.ninja_fake = target
        game.night[user_id] = NightAction(actor_id=user_id, kind=kind, target=target)
        return True, t(lang, "ninja_ok")

    game.night[user_id] = NightAction(actor_id=user_id, kind=kind, target=target)
    return True, t(lang, "night_ok")


# ---------------------------------------------------------------------------
# Ночь: разрешение
# ---------------------------------------------------------------------------

def _actor_action(game: Game, role: Role, blocked: set[int]) -> tuple[Player, NightAction] | None:
    """Действие живого игрока с ролью, если оно не заблокировано Гейшей."""
    for p in alive_players(game):
        if p.role is role and p.seat not in blocked:
            action = game.night.get(p.user_id)
            if action is not None and action.kind is NIGHT_KIND_BY_ROLE.get(role):
                return p, action
    return None


def shogun_tally(game: Game, lang: str | None = None) -> list[str]:
    """Счётчик для Сёгуна: предложения ронинов + фальшивый голос Ниндзя.

    Фальшивый голос Ниндзы виден в этом счёте, но не участвует в
    ``_fallback_mafia_target`` — на решение он не влияет.
    ``lang`` — язык зрителя (Сёгун/Ниндзя видят счётчик по-своему).
    """
    lang = lang or game.lang
    counts: dict[int, int] = {}
    for seat in game.ronin_proposals.values():
        counts[seat] = counts.get(seat, 0) + 1
    if game.ninja_fake:
        counts[game.ninja_fake] = counts.get(game.ninja_fake, 0) + 1
    lines = []
    for seat, cnt in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])):
        p = player_by_seat(game, seat)
        if p:
            lines.append(t(lang, "tally_for", seat=seat,
                           name=p.label, n=cnt))
    return lines


def ninja_view(game: Game) -> list[str]:
    """Строки для Ниндзи: счётчик мафии + как голосует Сёгун."""
    ninja = next((p for p in alive_players(game)
                  if p.role is Role.NINJA), None)
    lang = ninja.lang if ninja is not None else game.lang
    lines = shogun_tally(game, lang)
    shogun = next((p for p in alive_players(game) if p.role is Role.SHOGUN), None)
    if shogun is not None:
        action = game.night.get(shogun.user_id)
        if action and action.kind is NightKind.MAFIA and action.target:
            tp = player_by_seat(game, action.target)
            if tp:
                lines.append(t(lang, "ninja_shogun_votes",
                               seat=tp.seat, name=tp.label))
    if not lines:
        lines.append(t(lang, "ninja_no_votes"))
    return lines


def _fallback_mafia_target(game: Game, rng: random.Random) -> int | None:
    """Цель по топу реальных предложений ронинов, если Сёгун не выбрал."""
    counts: dict[int, int] = {}
    for seat in game.ronin_proposals.values():
        counts[seat] = counts.get(seat, 0) + 1
    if not counts:
        return None
    top = max(counts.values())
    candidates = sorted(s for s, c in counts.items() if c == top)
    p = player_by_seat(game, rng.choice(candidates))
    return p.seat if p and p.alive else None


def resolve_night(game: Game, rng: random.Random | None = None) -> NightResult:
    """Применить все ночные действия, вернуть смерти и события для ЛС."""
    rng = rng or random.Random()
    result = NightResult()

    # 1. Блок Гейши — до всех остальных способностей.
    geisha_pair = _actor_action(game, Role.GEISHA, blocked=set())
    blocked: set[int] = set()
    if geisha_pair is not None:
        geisha, ga = geisha_pair
        if ga.target:
            blocked.add(ga.target)
            geisha.geisha_last = ga.target
    result.blocked_seats = sorted(blocked)
    for p in alive_players(game):
        # Сёгун получает отдельное уведомление о сорванном убийстве,
        # а сама Гейша и игроки без ночного действия не «блокируются».
        if (p.seat in blocked and p.role is not Role.SHOGUN
                and p.role is not Role.GEISHA
                and NIGHT_KIND_BY_ROLE.get(p.role) is not None):
            result.events.append(GameEvent(kind="blocked", user_id=p.user_id))

    # 2. Тень скрывает роль цели.
    shadow_pair = _actor_action(game, Role.SHADOW, blocked)
    if shadow_pair is not None:
        shadow_player, sa = shadow_pair
        if sa.target:
            result.hidden_seat = sa.target
            game.hidden_seats = {sa.target}
            if sa.target not in shadow_player.shadow_used:
                shadow_player.shadow_used.add(sa.target)

    # 3. Защита Самурая.
    protected: int | None = None
    samurai_pair = _actor_action(game, Role.SAMURAI, blocked)
    if samurai_pair is not None:
        samurai, pa = samurai_pair
        if pa.target and player_by_seat(game, pa.target):
            protected = pa.target
            samurai.samurai_last = pa.target
            if pa.target == samurai.seat:
                samurai.self_protect_used = True

    # 4. Проверка Сенсея (роль может быть у бывшего Хранителя).
    sensei_pair = _actor_action(game, Role.SENSEI, blocked)
    if sensei_pair is not None:
        sensei, ca = sensei_pair
        if ca.target:
            target = player_by_seat(game, ca.target)
            if target is not None:
                if ca.target in game.hidden_seats:
                    shown = t(sensei.lang, "check_hidden")
                else:
                    _spec = ROLE_SPECS[target.role]
                    shown = (f"{spec_field(_spec, 'title', sensei.lang) or _spec.title} "
                             f"{_spec.emoji}")
                entry = CheckEntry(
                    cycle=game.cycle, checker_id=sensei.user_id,
                    checker_name=sensei.name, target_seat=target.seat,
                    target_name=target.label, shown=shown,
                )
                game.check_log.append(entry)
                result.events.append(GameEvent(
                    kind="check_result", user_id=sensei.user_id,
                    payload={"target": target.label, "seat": target.seat,
                             "shown": shown},
                ))

    # Хранитель каждый ночью получает полный журнал проверок.
    for p in alive_players(game):
        if p.role is Role.KEEPER:
            result.events.append(GameEvent(
                kind="keeper_log", user_id=p.user_id,
                payload={"log": list(game.check_log)},
            ))

    # 5. Анонимное письмо Оригами.
    origami_pair = _actor_action(game, Role.ORIGAMI, blocked)
    if origami_pair is not None:
        _origami, oa = origami_pair
        if oa.target and oa.text:
            target = player_by_seat(game, oa.target)
            if target is not None:
                _origami.origami_sent.add(oa.target)
                result.events.append(GameEvent(
                    kind="origami", user_id=target.user_id,
                    payload={"text": oa.text},
                ))

    # 6. Визит Вассала: пересечение с визитом Сёгуна — разведка о Сёгуне.
    shogun = next((p for p in alive_players(game) if p.role is Role.SHOGUN), None)
    shogun_action = game.night.get(shogun.user_id) if shogun else None
    shogun_acted = bool(
        shogun_action is not None
        and shogun_action.kind is NightKind.MAFIA
        and shogun_action.target
        and shogun.seat not in blocked
    )
    vassal_pair = _actor_action(game, Role.VASSAL, blocked)
    if vassal_pair is not None:
        vassal, va = vassal_pair
        if va.target:
            if va.target not in vassal.vassal_visited:
                vassal.vassal_visited.add(va.target)
            if shogun_acted and shogun_action.target == va.target:
                result.events.append(GameEvent(
                    kind="vassal_intel", user_id=vassal.user_id,
                    payload={"shogun": shogun.label, "seat": shogun.seat,
                             "role": (spec_field(ROLE_SPECS[Role.SHOGUN],
                                                 "title", vassal.lang)
                                      or ROLE_SPECS[Role.SHOGUN].title),
                             "emoji": ROLE_SPECS[Role.SHOGUN].emoji},
                ))

    # 7. Убийство Сёгуна.
    mafia_target: int | None = None
    if shogun is not None:
        if shogun.seat in blocked:
            result.kill_blocked = "geisha"
            result.events.append(GameEvent(
                kind="kill_blocked", user_id=shogun.user_id,
                payload={"reason": "geisha"},
            ))
        else:
            if shogun_action is not None and shogun_action.target:
                mafia_target = shogun_action.target
            else:
                mafia_target = _fallback_mafia_target(game, rng)
            if mafia_target is not None:
                victim = player_by_seat(game, mafia_target)
                if victim is not None and victim.alive:
                    if mafia_target == protected:
                        result.kill_blocked = "protect"
                        result.events.append(GameEvent(
                            kind="kill_blocked", user_id=shogun.user_id,
                            payload={"reason": "protect"},
                        ))
                    else:
                        result.mafia_target = mafia_target
                        result.deaths.append(_death(victim, "shogun"))
                        if victim.role is Role.EMPEROR:
                            result.deaths.append(_death(shogun, "retaliation"))

    # 8. Убийство Мастера катаны.
    katana_pair = _actor_action(game, Role.KATANA_MASTER, blocked)
    if katana_pair is not None:
        katana, ka = katana_pair
        if ka.target:
            victim = player_by_seat(game, ka.target)
            if victim is not None and victim.alive:
                if ka.target == protected:
                    result.events.append(GameEvent(
                        kind="kill_blocked", user_id=katana.user_id,
                        payload={"reason": "protect"},
                    ))
                else:
                    result.deaths.append(_death(victim, "katana"))
                    if victim.role is Role.EMPEROR:
                        result.deaths.append(_death(katana, "retaliation"))

    # 9. Наблюдение Ниндзы.
    ninja_pair = _actor_action(game, Role.NINJA, blocked)
    if ninja_pair is not None:
        ninja, _na = ninja_pair
        result.events.append(GameEvent(
            kind="ninja_view", user_id=ninja.user_id,
            payload={"lines": ninja_view(game)},
        ))

    # 10. Применяем смерти и повышения.
    applied = apply_deaths(game, result.deaths, rng, events=result.events)
    result.deaths = applied

    # Служебная уборка ночи (журналы остаются).
    game.night.clear()
    game.ronin_proposals.clear()
    game.ninja_fake = None
    return result


def _death(player: Player, cause: str) -> Death:
    return Death(
        seat=player.seat, user_id=player.user_id, name=player.name,
        role=player.role, original_role=player.original_role, cause=cause,
    )


def apply_deaths(
    game: Game,
    deaths: list[Death],
    rng: random.Random | None = None,
    events: list[GameEvent] | None = None,
) -> list[Death]:
    """Пометить погибшими, выполнить повышения.

    Повышения (Сёгун -> ронин, Сенсей -> Хранитель) попадают в ``events``
    как ``shogun_promoted`` / ``keeper_promoted`` — это не смерти.
    """
    rng = rng or random.Random()
    applied: list[Death] = []
    seen: set[int] = set()
    for death in deaths:
        player = player_by_seat(game, death.seat)
        if player is None or not player.alive or death.seat in seen:
            continue
        seen.add(death.seat)
        player.alive = False
        applied.append(death)

    if not applied:
        return applied

    # Повышение: место Сёгуна занимает случайный живой ронин.
    shogun_dead = any(
        _current_role(game, d.seat) is Role.SHOGUN for d in applied
    )
    if shogun_dead and not any(p.role is Role.SHOGUN for p in alive_players(game)):
        ronins = [p for p in alive_players(game) if p.role is Role.RONIN]
        if ronins:
            new_shogun = rng.choice(ronins)
            new_shogun.role = Role.SHOGUN
            if events is not None:
                events.append(GameEvent(
                    kind="shogun_promoted", user_id=new_shogun.user_id,
                    payload={"seat": new_shogun.seat, "name": new_shogun.name},
                ))

    # Повышение: место Сенсея занимает живой Хранитель.
    sensei_dead = any(
        _current_role(game, d.seat) is Role.SENSEI for d in applied
    )
    if sensei_dead and not any(p.role is Role.SENSEI for p in alive_players(game)):
        keepers = [p for p in alive_players(game) if p.role is Role.KEEPER]
        if keepers:
            new_sensei = keepers[0]
            new_sensei.role = Role.SENSEI
            if events is not None:
                events.append(GameEvent(
                    kind="keeper_promoted", user_id=new_sensei.user_id,
                    payload={"seat": new_sensei.seat, "name": new_sensei.name},
                ))
    return applied


def _current_role(game: Game, seat: int) -> Role | None:
    p = player_by_seat(game, seat)
    return p.role if p else None


# ---------------------------------------------------------------------------
# День: Монах и голосование
# ---------------------------------------------------------------------------

def begin_day(game: Game) -> None:
    game.phase = Phase.DAY
    game.votes.clear()
    game.monk_protected = None
    game.discuss_ready.clear()


def monk_candidates(game: Game) -> list[Player]:
    """Кого Монах ещё не защищал в этой игре (кроме него самого — можно и себя)."""
    monk = next((p for p in alive_players(game) if p.role is Role.MONK), None)
    if monk is None:
        return []
    return [p for p in alive_players(game) if p.seat not in monk.monk_used]


def submit_monk(game: Game, user_id: int, seat: int) -> tuple[bool, str]:
    if game.phase is not Phase.DAY:
        return False, t(game.lang, "monk_not_day")
    monk = player_by_user(game, user_id)
    lang = monk.lang
    if monk is None or not monk.alive or monk.role is not Role.MONK:
        return False, t(lang, "monk_only")
    if game.monk_protected is not None:
        return False, t(lang, "monk_already")
    target = player_by_seat(game, seat)
    if target is None or not target.alive:
        return False, t(lang, "cb_bad_target")
    if seat in monk.monk_used:
        return False, t(lang, "monk_repeat")
    monk.monk_used.add(seat)
    game.monk_protected = seat
    return True, t(lang, "monk_protected_fmt", seat=seat, name=target.label)


def vote_candidates(game: Game) -> list[Player]:
    """Доступные цели дневного голосования (без защищённого Монахом)."""
    return [
        p for p in alive_players(game)
        if p.seat != game.monk_protected
    ]


def cast_vote(game: Game, voter_id: int, seat: int) -> tuple[bool, str]:
    if game.phase is not Phase.DAY:
        return False, t(game.lang, "vote_not_active")
    voter = player_by_user(game, voter_id)
    lang = voter.lang
    if voter is None or not voter.alive:
        return False, t(lang, "vote_only_alive")
    if seat == 0:
        game.votes[voter_id] = 0
        return True, t(lang, "vote_abstained")
    target = player_by_seat(game, seat)
    if target is None or not target.alive:
        return False, t(lang, "cb_bad_target")
    if seat == game.monk_protected:
        return False, t(lang, "vote_monk_protected")
    game.votes[voter_id] = seat
    return True, t(lang, "vote_recorded", seat=seat, name=target.label)


def tally_votes(game: Game) -> TallyResult:
    result = TallyResult()
    for voter_id, seat in game.votes.items():
        voter = player_by_user(game, voter_id)
        if voter is None or not voter.alive:
            continue
        if seat == 0:
            result.abstain.append(voter_id)
            continue
        weight = 2 if voter.role is Role.EMPEROR else 1
        result.by_voter[voter_id] = seat
        result.counts[seat] = result.counts.get(seat, 0) + weight
    if result.counts:
        top = max(result.counts.values())
        leaders = sorted(s for s, c in result.counts.items() if c == top)
        if len(leaders) == 1:
            result.top_seat = leaders[0]
        else:
            result.tied = True
    return result


def apply_lynch(
    game: Game,
    seat: int,
    rng: random.Random | None = None,
    events: list[GameEvent] | None = None,
) -> list[Death]:
    player = player_by_seat(game, seat)
    if player is None or not player.alive:
        return []
    return apply_deaths(game, [_death(player, "lynch")], rng=rng, events=events)


def apply_veto(game: Game, user_id: int) -> tuple[bool, str]:
    """Даймё отменяет голосование и становится обычным жителем."""
    player = player_by_user(game, user_id)
    lang = player.lang
    if player is None or not player.alive:
        return False, t(lang, "veto_unavailable")
    if player.role is not Role.DAIMYO:
        return False, t(lang, "veto_only_daimyo")
    if player.veto_used:
        return False, t(lang, "veto_used")
    player.veto_used = True
    player.role = Role.BONSAI  # после вето — обычный мирный житель
    game.votes.clear()
    return True, t(lang, "veto_applied")


# ---------------------------------------------------------------------------
# Условия победы
# ---------------------------------------------------------------------------

def check_winner(game: Game) -> WinnerInfo | None:
    alive = alive_players(game)
    if not alive:
        return WinnerInfo(alignment=None, winners=[], draw=True)
    mafia = [p for p in alive if p.role in MAFIA_ROLES]
    others = [p for p in alive if p.role not in MAFIA_ROLES]
    town_won = not mafia
    mafia_won = bool(mafia) and len(mafia) >= len(others)
    if not town_won and not mafia_won:
        return None

    winners: list[int] = []
    if town_won:
        winners += [p.user_id for p in game.players
                    if alignment_of(p.role) is Alignment.TOWN]
    if mafia_won:
        winners += [p.user_id for p in game.players
                    if alignment_of(p.role) is Alignment.MAFIA]
    # Нейтральные побеждают только вживую к концу игры.
    winners += [p.user_id for p in alive
                if alignment_of(p.role) is Alignment.NEUTRAL]
    return WinnerInfo(
        alignment="town" if town_won else "mafia",
        winners=winners, town_won=town_won, mafia_won=mafia_won,
    )


def roster_text(game: Game) -> str:
    """Итоговая роспись ролей для финального сообщения."""
    lang = game.lang
    lines = []
    for p in game.players:
        role = p.original_role or p.role
        if role is None:
            continue
        spec = ROLE_SPECS[role]
        title = spec_field(spec, "title", lang) or spec.title
        status = t(lang, "roster_alive" if p.alive else "roster_dead")
        note = ""
        if p.original_role is Role.RONIN and p.role is Role.SHOGUN:
            note = t(lang, "roster_note_shogun")
        elif p.original_role is Role.KEEPER and p.role is Role.SENSEI:
            note = t(lang, "roster_note_keeper")
        elif p.original_role is Role.DAIMYO and p.veto_used:
            note = t(lang, "roster_note_veto")
        lines.append(
            f"  #{p.seat} {p.mention()} — {premium(spec.emoji)} "
            f"{title} ({status}){note}"
        )
    return "\n".join(lines)
