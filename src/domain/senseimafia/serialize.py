"""Сериализация состояния «Синкей-мафия» для Mongo-снимков.

Render free засыпает и перезапускается часто — активная партия не должна
исчезать молча. Снимок пишется в ``senseimafia_games`` (один документ на
чат, только ``_id``-индекс) и читается при старте процесса.

Функции чистые: домен не знает про Mongo, сервис сам пишет и читает.
"""

from __future__ import annotations

from typing import Any

from .models import (
    CheckEntry,
    Game,
    NightAction,
    NightKind,
    Phase,
    Player,
    WinnerInfo,
)
from .roles import Role

# Этапы дневной фазы — по ним сервис возобновляет день после рестарта.
DAY_STAGES: frozenset[str] = frozenset({"", "discuss", "monk", "vote", "veto"})


def _role(value: Any) -> Role | None:
    if value is None:
        return None
    try:
        return Role(value)
    except ValueError:
        return None


def _phase(value: Any) -> Phase:
    try:
        return Phase(value)
    except ValueError:
        return Phase.LOBBY


def _night_kind(value: Any) -> NightKind | None:
    if value is None:
        return None
    try:
        return NightKind(value)
    except ValueError:
        return None


def _int_set(values: Any) -> set[int]:
    return {int(v) for v in (values or [])}


def player_to_doc(player: Player) -> dict:
    return {
        "user_id": player.user_id,
        "name": player.name,
        "username": player.username,
        "seat": player.seat,
        "role": player.role.value if player.role else None,
        "original_role": player.original_role.value if player.original_role else None,
        "alive": player.alive,
        "dm_ok": player.dm_ok,
        "lang": player.lang,
        "self_protect_used": player.self_protect_used,
        "samurai_last": player.samurai_last,
        "geisha_last": player.geisha_last,
        "shadow_used": sorted(player.shadow_used),
        "vassal_visited": sorted(player.vassal_visited),
        "origami_sent": sorted(player.origami_sent),
        "monk_used": sorted(player.monk_used),
        "veto_used": player.veto_used,
    }


def player_from_doc(doc: dict) -> Player:
    return Player(
        user_id=int(doc["user_id"]),
        name=str(doc.get("name") or ""),
        username=doc.get("username"),
        seat=int(doc.get("seat") or 0),
        role=_role(doc.get("role")),
        original_role=_role(doc.get("original_role")),
        alive=bool(doc.get("alive", True)),
        dm_ok=bool(doc.get("dm_ok", True)),
        lang=doc.get("lang") or "ru",
        self_protect_used=bool(doc.get("self_protect_used", False)),
        samurai_last=doc.get("samurai_last"),
        geisha_last=doc.get("geisha_last"),
        shadow_used=_int_set(doc.get("shadow_used")),
        vassal_visited=_int_set(doc.get("vassal_visited")),
        origami_sent=_int_set(doc.get("origami_sent")),
        monk_used=_int_set(doc.get("monk_used")),
        veto_used=bool(doc.get("veto_used", False)),
    )


def game_to_doc(game: Game) -> dict:
    """Полный снимок партии. Ключи uid в сложных полях — строки (BSON)."""
    return {
        "_id": game.chat_id,
        "started_by": game.started_by,
        "phase": game.phase.value,
        "cycle": game.cycle,
        "day_stage": game.day_stage if game.day_stage in DAY_STAGES else "",
        "players": [player_to_doc(p) for p in game.players],
        "night": {
            str(uid): {
                "actor_id": action.actor_id,
                "kind": action.kind.value,
                "target": action.target,
                "text": action.text,
            }
            for uid, action in game.night.items()
        },
        "ronin_proposals": {str(uid): seat
                            for uid, seat in game.ronin_proposals.items()},
        "ninja_fake": game.ninja_fake,
        "hidden_seats": sorted(game.hidden_seats),
        "votes": {str(uid): seat for uid, seat in game.votes.items()},
        "monk_protected": game.monk_protected,
        "discuss_ready": sorted(game.discuss_ready),
        "afk": sorted(game.afk),
        "setup": game.setup,
        "quick": bool(game.quick),
        "lang": "en" if game.lang == "en" else "ru",
        "check_log": [
            {
                "cycle": entry.cycle,
                "checker_id": entry.checker_id,
                "checker_name": entry.checker_name,
                "target_seat": entry.target_seat,
                "target_name": entry.target_name,
                "shown": entry.shown,
            }
            for entry in game.check_log
        ],
        "winner": None if game.winner is None else {
            "alignment": game.winner.alignment,
            "winners": game.winner.winners,
            "town_won": game.winner.town_won,
            "mafia_won": game.winner.mafia_won,
            "draw": game.winner.draw,
            "note": game.winner.note,
        },
    }


def game_from_doc(doc: dict) -> Game | None:
    """Восстановить партию из снимка. None — документ нечитаем."""
    try:
        game = Game(
            chat_id=int(doc["_id"]),
            started_by=int(doc.get("started_by") or 0),
            phase=_phase(doc.get("phase")),
            cycle=int(doc.get("cycle") or 0),
            day_stage=doc.get("day_stage") or "",
        )
        if game.day_stage not in DAY_STAGES:
            game.day_stage = ""
        game.players = [player_from_doc(p) for p in doc.get("players") or []]
        if not game.players:
            return None

        for uid, raw in (doc.get("night") or {}).items():
            kind = _night_kind(raw.get("kind"))
            if kind is None:
                continue
            game.night[int(uid)] = NightAction(
                actor_id=int(raw.get("actor_id") or uid),
                kind=kind,
                target=raw.get("target"),
                text=raw.get("text"),
            )
        game.ronin_proposals = {int(uid): int(seat)
                                for uid, seat in
                                (doc.get("ronin_proposals") or {}).items()}
        game.ninja_fake = doc.get("ninja_fake")
        game.hidden_seats = _int_set(doc.get("hidden_seats"))
        game.votes = {int(uid): int(seat)
                      for uid, seat in (doc.get("votes") or {}).items()}
        game.monk_protected = doc.get("monk_protected")
        game.discuss_ready = _int_set(doc.get("discuss_ready"))
        game.afk = _int_set(doc.get("afk"))
        setup = doc.get("setup")
        game.setup = (int(setup)
                      if isinstance(setup, int) and setup > 0 else None)
        game.quick = bool(doc.get("quick"))
        game.lang = "en" if str(doc.get("lang") or "") == "en" else "ru"

        for raw in doc.get("check_log") or []:
            game.check_log.append(CheckEntry(
                cycle=int(raw.get("cycle") or 0),
                checker_id=int(raw.get("checker_id") or 0),
                checker_name=str(raw.get("checker_name") or ""),
                target_seat=int(raw.get("target_seat") or 0),
                target_name=str(raw.get("target_name") or ""),
                shown=str(raw.get("shown") or ""),
            ))

        raw_winner = doc.get("winner")
        if isinstance(raw_winner, dict):
            game.winner = WinnerInfo(
                alignment=raw_winner.get("alignment"),
                winners=[int(u) for u in raw_winner.get("winners") or []],
                town_won=bool(raw_winner.get("town_won")),
                mafia_won=bool(raw_winner.get("mafia_won")),
                draw=bool(raw_winner.get("draw")),
                note=str(raw_winner.get("note") or ""),
            )
        return game
    except (KeyError, TypeError, ValueError):
        return None
