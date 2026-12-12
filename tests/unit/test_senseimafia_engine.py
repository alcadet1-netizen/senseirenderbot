"""Синкей-мафия: механики движка — роли, ночь, день, победа."""

from __future__ import annotations

import random

import pytest

from src.domain import senseimafia as sm


def make_game(n: int = 6, roles: list[sm.Role] | None = None) -> sm.Game:
    game = sm.create_game(-100123, 1)
    for i in range(n):
        ok, msg = sm.add_player(game, 1000 + i, f"P{i}", None)
        assert ok, msg
    if roles is None:
        sm.start_game(game, rng=random.Random(7))
    else:
        sm.assign_roles(game, roles)
    sm.begin_night(game)
    return game


def day_game(roles: list[sm.Role]) -> sm.Game:
    game = make_game(len(roles), roles)
    sm.begin_day(game)
    return game


def by_role(game: sm.Game, role: sm.Role) -> sm.Player:
    return next(p for p in game.players if p.role is role)


def seat_of(game: sm.Game, role: sm.Role) -> int:
    return by_role(game, role).seat


def others_seat(game: sm.Game, actor: sm.Player) -> int:
    return next(p.seat for p in sm.alive_players(game)
                if p.seat != actor.seat)


def submit(game: sm.Game, role: sm.Role, kind: sm.NightKind,
           target: int | None, text: str | None = None) -> tuple[bool, str]:
    actor = by_role(game, role)
    return sm.submit_night(game, actor.user_id, kind, target, text=text)


def kill_players(game: sm.Game, count: int,
                 exclude: tuple[int, ...] = ()) -> None:
    """Убрать первых ``count`` живых, кроме указанных номеров."""
    victims = [p for p in sm.alive_players(game) if p.seat not in exclude]
    for player in victims[:count]:
        player.alive = False


# ---------------------------------------------------------------------------
# Колода и набор
# ---------------------------------------------------------------------------

def test_deck_size_for_every_player_count():
    for n in range(sm.MIN_PLAYERS, sm.MAX_PLAYERS + 1):
        deck = sm.build_deck(n)
        assert len(deck) == n
        assert deck.count(sm.Role.SHOGUN) == 1
        assert sm.Role.RONIN in deck
        # Кроме Бонсай-заполнителя и ронинов (которых бывает несколько)
        # все роли в колоде уникальны.
        fill_free = [r for r in deck
                     if r not in (sm.Role.BONSAI, sm.Role.RONIN)]
        assert len(fill_free) == len(set(fill_free))
        # Бонсай-заполнитель нужен на любом столе, кроме полного:
        # там входят все 12 особых ролей.
        assert (sm.Role.BONSAI in deck) is (n < sm.MAX_PLAYERS)


def test_full_table_has_every_special_role():
    deck = sm.build_deck(sm.MAX_PLAYERS)
    # 15 мест = Сёгун + 2 ронина + 12 особых ролей (Бонсай не нужен).
    assert set(deck) == set(sm.Role) - {sm.Role.BONSAI}


def test_small_table_keeps_core_roles():
    deck = sm.build_deck(5)
    assert set(deck) == {sm.Role.SHOGUN, sm.Role.RONIN, sm.Role.SAMURAI,
                         sm.Role.SENSEI, sm.Role.BONSAI}


def test_join_leave_and_renumber():
    game = sm.create_game(-1, 9)
    for i in range(3):
        ok, _ = sm.add_player(game, 10 + i, f"u{i}", None)
        assert ok
    assert [p.seat for p in game.players] == [1, 2, 3]
    ok, _ = sm.remove_player(game, 11)
    assert ok
    assert [p.seat for p in game.players] == [1, 2]
    ok, msg = sm.add_player(game, 11, "u1", None)
    assert ok, msg
    assert [p.seat for p in game.players] == [1, 2, 3]


def test_join_rejects_duplicates_and_overflow():
    game = sm.create_game(-1, 9)
    ok, _ = sm.add_player(game, 10, "a", None)
    assert ok
    ok, msg = sm.add_player(game, 10, "a", None)
    assert not ok and "уже" in msg
    for i in range(1, sm.MAX_PLAYERS):
        sm.add_player(game, 100 + i, f"x{i}", None)
    ok, _ = sm.add_player(game, 999, "late", None)
    assert not ok


def test_roles_cannot_be_redealt_after_night_started():
    game = make_game(6)
    with pytest.raises(ValueError):
        sm.assign_roles(game, [sm.Role.BONSAI] * 6)


# ---------------------------------------------------------------------------
# Ночь: ограничения способностей
# ---------------------------------------------------------------------------

def test_samurai_cannot_repeat_target_but_lifts_at_four_alive():
    game = make_game(7, [sm.Role.SHOGUN, sm.Role.RONIN, sm.Role.SAMURAI,
                         sm.Role.SENSEI, sm.Role.MONK, sm.Role.EMPEROR,
                         sm.Role.BONSAI])
    samurai = by_role(game, sm.Role.SAMURAI)
    target = others_seat(game, samurai)

    ok, _ = submit(game, sm.Role.SAMURAI, sm.NightKind.PROTECT, target)
    assert ok
    sm.resolve_night(game, rng=random.Random(1))  # без прочих действий жертв нет

    # В живых больше четырёх — повтор запрещён.
    ok, msg = submit(game, sm.Role.SAMURAI, sm.NightKind.PROTECT, target)
    assert not ok and "подряд" in msg

    # Убираем игроков до четырёх (цель и Самурай остаются) — лимит снят.
    kill_players(game, 3, exclude=(target, samurai.seat))
    assert len(sm.alive_players(game)) == 4
    sm.begin_night(game)
    ok, msg = submit(game, sm.Role.SAMURAI, sm.NightKind.PROTECT, target)
    assert ok, msg


def test_samurai_self_protect_only_once():
    game = make_game(6, [sm.Role.SHOGUN, sm.Role.RONIN, sm.Role.SAMURAI,
                         sm.Role.SENSEI, sm.Role.MONK, sm.Role.BONSAI])
    samurai = by_role(game, sm.Role.SAMURAI)
    ok, _ = submit(game, sm.Role.SAMURAI, sm.NightKind.PROTECT, samurai.seat)
    assert ok
    sm.resolve_night(game, rng=random.Random(1))

    sm.begin_night(game)
    ok, msg = submit(game, sm.Role.SAMURAI, sm.NightKind.PROTECT, samurai.seat)
    assert not ok and "Самозащита" in msg


def test_geisha_cannot_block_same_player_two_nights():
    game = make_game(6, [sm.Role.SHOGUN, sm.Role.RONIN, sm.Role.GEISHA,
                         sm.Role.SENSEI, sm.Role.SAMURAI, sm.Role.BONSAI])
    target = others_seat(game, by_role(game, sm.Role.GEISHA))
    ok, _ = submit(game, sm.Role.GEISHA, sm.NightKind.BLOCK, target)
    assert ok
    sm.resolve_night(game, rng=random.Random(1))
    sm.begin_night(game)
    ok, msg = submit(game, sm.Role.GEISHA, sm.NightKind.BLOCK, target)
    assert not ok and "подряд" in msg


def test_geisha_block_prevents_shogun_kill():
    game = make_game(6, [sm.Role.SHOGUN, sm.Role.RONIN, sm.Role.GEISHA,
                         sm.Role.SENSEI, sm.Role.SAMURAI, sm.Role.BONSAI])
    victim = others_seat(game, by_role(game, sm.Role.SHOGUN))
    submit(game, sm.Role.GEISHA, sm.NightKind.BLOCK, seat_of(game, sm.Role.SHOGUN))
    submit(game, sm.Role.SHOGUN, sm.NightKind.MAFIA, victim)
    submit(game, sm.Role.SENSEI, sm.NightKind.CHECK,
           others_seat(game, by_role(game, sm.Role.SENSEI)))
    submit(game, sm.Role.SAMURAI, sm.NightKind.PROTECT,
           others_seat(game, by_role(game, sm.Role.SAMURAI)))

    result = sm.resolve_night(game, rng=random.Random(1))
    assert result.deaths == []
    assert result.kill_blocked == "geisha"
    assert any(e.kind == "kill_blocked" for e in result.events)


def test_samurai_protection_stops_night_kill():
    game = make_game(6, [sm.Role.SHOGUN, sm.Role.RONIN, sm.Role.SAMURAI,
                         sm.Role.SENSEI, sm.Role.MONK, sm.Role.BONSAI])
    victim = others_seat(game, by_role(game, sm.Role.SAMURAI))
    submit(game, sm.Role.SAMURAI, sm.NightKind.PROTECT, victim)
    submit(game, sm.Role.SHOGUN, sm.NightKind.MAFIA, victim)
    submit(game, sm.Role.SENSEI, sm.NightKind.CHECK,
           others_seat(game, by_role(game, sm.Role.SENSEI)))

    result = sm.resolve_night(game, rng=random.Random(1))
    assert result.deaths == []
    assert result.kill_blocked == "protect"
    assert sm.player_by_seat(game, victim).alive


def test_emperor_retaliation_kills_shogun():
    game = make_game(6, [sm.Role.SHOGUN, sm.Role.RONIN, sm.Role.EMPEROR,
                         sm.Role.SENSEI, sm.Role.SAMURAI, sm.Role.BONSAI])
    emperor = seat_of(game, sm.Role.EMPEROR)
    shogun = by_role(game, sm.Role.SHOGUN)
    submit(game, sm.Role.SHOGUN, sm.NightKind.MAFIA, emperor)
    submit(game, sm.Role.SENSEI, sm.NightKind.CHECK,
           others_seat(game, by_role(game, sm.Role.SENSEI)))

    result = sm.resolve_night(game, rng=random.Random(1))
    causes = {d.seat: d.cause for d in result.deaths}
    assert causes[emperor] == "shogun"
    assert causes[shogun.seat] == "retaliation"
    # Погибший Сёгун передаёт власть ронину.
    ronin = next(p for p in game.players
                 if p.original_role is sm.Role.RONIN)
    assert ronin.role is sm.Role.SHOGUN and ronin.alive
    assert any(e.kind == "shogun_promoted" for e in result.events)


def test_emperor_retaliation_kills_katana_master():
    game = make_game(6, [sm.Role.SHOGUN, sm.Role.RONIN, sm.Role.EMPEROR,
                         sm.Role.KATANA_MASTER, sm.Role.SENSEI,
                         sm.Role.SAMURAI])
    emperor = seat_of(game, sm.Role.EMPEROR)
    katana = by_role(game, sm.Role.KATANA_MASTER)
    submit(game, sm.Role.KATANA_MASTER, sm.NightKind.KILL, emperor)

    result = sm.resolve_night(game, rng=random.Random(1))
    causes = {d.seat: d.cause for d in result.deaths}
    assert causes[emperor] == "katana"
    assert causes[katana.seat] == "retaliation"


def test_samurai_protection_shields_emperor_from_retaliation():
    """Если Самурай спас Императора — ни Сёгун, ни жертва не погибают."""
    game = make_game(6, [sm.Role.SHOGUN, sm.Role.RONIN, sm.Role.EMPEROR,
                         sm.Role.SENSEI, sm.Role.SAMURAI, sm.Role.BONSAI])
    emperor = seat_of(game, sm.Role.EMPEROR)
    shogun = by_role(game, sm.Role.SHOGUN)
    submit(game, sm.Role.SAMURAI, sm.NightKind.PROTECT, emperor)
    submit(game, sm.Role.SHOGUN, sm.NightKind.MAFIA, emperor)

    result = sm.resolve_night(game, rng=random.Random(1))
    assert result.deaths == []
    assert shogun.alive
    assert sm.player_by_seat(game, emperor).alive


# ---------------------------------------------------------------------------
# Информационные роли
# ---------------------------------------------------------------------------

def test_sensei_check_reports_role_and_shadow_hides_it():
    game = make_game(7, [sm.Role.SHOGUN, sm.Role.RONIN, sm.Role.SENSEI,
                         sm.Role.SHADOW, sm.Role.SAMURAI, sm.Role.MONK,
                         sm.Role.BONSAI])
    sensei = by_role(game, sm.Role.SENSEI)
    shadow_target = others_seat(game, by_role(game, sm.Role.SHADOW))

    submit(game, sm.Role.SHADOW, sm.NightKind.HIDE, shadow_target)
    submit(game, sm.Role.SENSEI, sm.NightKind.CHECK, shadow_target)

    result = sm.resolve_night(game, rng=random.Random(1))
    checks = [e for e in result.events if e.kind == "check_result"]
    assert len(checks) == 1
    assert checks[0].user_id == sensei.user_id
    assert "скрыто" in checks[0].payload["shown"]
    assert game.check_log[-1].shown == "скрыто Тенью 🌑"


def test_sensei_check_shows_plain_role_without_shadow():
    game = make_game(6, [sm.Role.SHOGUN, sm.Role.RONIN, sm.Role.SENSEI,
                         sm.Role.SAMURAI, sm.Role.MONK, sm.Role.BONSAI])
    target = others_seat(game, by_role(game, sm.Role.SENSEI))
    submit(game, sm.Role.SENSEI, sm.NightKind.CHECK, target)
    result = sm.resolve_night(game, rng=random.Random(1))
    checks = [e for e in result.events if e.kind == "check_result"]
    assert checks and "скрыто" not in checks[0].payload["shown"]
    assert checks[0].payload["shown"]


def test_shadow_cannot_hide_same_player_twice():
    game = make_game(6, [sm.Role.SHOGUN, sm.Role.RONIN, sm.Role.SHADOW,
                         sm.Role.SENSEI, sm.Role.SAMURAI, sm.Role.BONSAI])
    target = others_seat(game, by_role(game, sm.Role.SHADOW))
    ok, _ = submit(game, sm.Role.SHADOW, sm.NightKind.HIDE, target)
    assert ok
    sm.resolve_night(game, rng=random.Random(1))
    sm.begin_night(game)
    ok, msg = submit(game, sm.Role.SHADOW, sm.NightKind.HIDE, target)
    assert not ok and "Тень" in msg


def test_keeper_inherits_sensei_and_checks_himself():
    game = make_game(7, [sm.Role.SHOGUN, sm.Role.RONIN, sm.Role.SENSEI,
                         sm.Role.KEEPER, sm.Role.SAMURAI, sm.Role.MONK,
                         sm.Role.BONSAI])
    keeper = by_role(game, sm.Role.KEEPER)
    sensei = by_role(game, sm.Role.SENSEI)

    # Хранитель уже получает журнал проверок в первую ночь.
    submit(game, sm.Role.SENSEI, sm.NightKind.CHECK,
           others_seat(game, sensei))
    result = sm.resolve_night(game, rng=random.Random(1))
    keeper_logs = [e for e in result.events if e.kind == "keeper_log"]
    assert keeper_logs and keeper_logs[0].user_id == keeper.user_id
    assert keeper_logs[0].payload["log"]

    # Гибель Сенсея повышает Хранителя.
    sm.begin_day(game)
    events: list[sm.GameEvent] = []
    sm.apply_lynch(game, sensei.seat, events=events)
    assert keeper.role is sm.Role.SENSEI
    assert keeper.alive
    assert any(e.kind == "keeper_promoted" for e in events)

    # Новый Сенсей ходит ночью сам.
    sm.begin_night(game)
    ok, _ = sm.submit_night(game, keeper.user_id, sm.NightKind.CHECK,
                            others_seat(game, keeper))
    assert ok


def test_vassal_gets_shogun_intel_on_same_target():
    game = make_game(7, [sm.Role.SHOGUN, sm.Role.RONIN, sm.Role.VASSAL,
                         sm.Role.SENSEI, sm.Role.SAMURAI, sm.Role.MONK,
                         sm.Role.BONSAI])
    vassal = by_role(game, sm.Role.VASSAL)
    target = seat_of(game, sm.Role.MONK)  # общая цель Сёгуна и Вассала
    submit(game, sm.Role.VASSAL, sm.NightKind.VISIT, target)
    submit(game, sm.Role.SHOGUN, sm.NightKind.MAFIA, target)

    result = sm.resolve_night(game, rng=random.Random(1))
    intel = [e for e in result.events if e.kind == "vassal_intel"]
    assert len(intel) == 1
    assert intel[0].user_id == vassal.user_id
    assert intel[0].payload["seat"] == seat_of(game, sm.Role.SHOGUN)


def test_vassal_cannot_visit_twice_until_four_alive():
    game = make_game(6, [sm.Role.SHOGUN, sm.Role.RONIN, sm.Role.VASSAL,
                         sm.Role.SENSEI, sm.Role.SAMURAI, sm.Role.BONSAI])
    vassal = by_role(game, sm.Role.VASSAL)
    target = others_seat(game, vassal)
    submit(game, sm.Role.VASSAL, sm.NightKind.VISIT, target)
    sm.resolve_night(game, rng=random.Random(1))

    sm.begin_night(game)
    ok, msg = submit(game, sm.Role.VASSAL, sm.NightKind.VISIT, target)
    assert not ok and "дважды" in msg

    kill_players(game, 2, exclude=(target, vassal.seat))
    assert len(sm.alive_players(game)) == 4
    sm.begin_night(game)
    ok, msg = submit(game, sm.Role.VASSAL, sm.NightKind.VISIT, target)
    assert ok, msg


def test_origami_sends_once_per_target_and_blocked_by_geisha():
    game = make_game(7, [sm.Role.SHOGUN, sm.Role.RONIN, sm.Role.ORIGAMI,
                         sm.Role.GEISHA, sm.Role.SENSEI, sm.Role.SAMURAI,
                         sm.Role.BONSAI])
    origami = by_role(game, sm.Role.ORIGAMI)
    target = others_seat(game, origami)

    ok, _ = submit(game, sm.Role.ORIGAMI, sm.NightKind.ORIGAMI, target,
                   text="привет")
    assert ok
    result = sm.resolve_night(game, rng=random.Random(1))
    assert any(e.kind == "origami" for e in result.events)

    # После ночи тот же адресат недоступен.
    sm.begin_night(game)
    ok, msg = submit(game, sm.Role.ORIGAMI, sm.NightKind.ORIGAMI, target,
                     text="ещё")
    assert not ok and "уже получал" in msg

    # Заблокированное Гейшей письмо не доставляется.
    free_target = next(p.seat for p in sm.alive_players(game)
                       if p.seat not in (origami.seat, target))
    ok, _ = submit(game, sm.Role.ORIGAMI, sm.NightKind.ORIGAMI, free_target,
                   text="тайна")
    assert ok
    submit(game, sm.Role.GEISHA, sm.NightKind.BLOCK, origami.seat)
    result = sm.resolve_night(game, rng=random.Random(1))
    assert not any(e.kind == "origami" for e in result.events)
    assert any(e.kind == "blocked" and e.user_id == origami.user_id
               for e in result.events)


def test_ninja_fake_vote_shown_but_not_counted():
    game = make_game(7, [sm.Role.SHOGUN, sm.Role.RONIN, sm.Role.NINJA,
                         sm.Role.SENSEI, sm.Role.SAMURAI, sm.Role.MONK,
                         sm.Role.BONSAI])
    ronin = by_role(game, sm.Role.RONIN)
    ninja = by_role(game, sm.Role.NINJA)
    real = seat_of(game, sm.Role.MONK)      # настоящее предложение ронина
    fake = seat_of(game, sm.Role.BONSAI)    # фальшивый голос Ниндзи
    assert real != fake

    # Сёгун молчит — убийство падёт на топ реальных предложений.
    ok, _ = sm.submit_night(game, ronin.user_id, sm.NightKind.RONIN, real)
    assert ok
    ok, _ = sm.submit_night(game, ninja.user_id, sm.NightKind.NINJA, fake)
    assert ok

    # В счётчике Сёгуна виден и фальшивый голос…
    tally = sm.shogun_tally(game)
    assert any(str(fake) in line for line in tally)
    assert any(str(real) in line for line in tally)

    result = sm.resolve_night(game, rng=random.Random(2))
    assert result.mafia_target == real
    ninja_view = next(e for e in result.events if e.kind == "ninja_view")
    assert ninja_view.user_id == ninja.user_id
    assert any(str(fake) in line for line in ninja_view.payload["lines"])


# ---------------------------------------------------------------------------
# День: Монах, голосование, вето
# ---------------------------------------------------------------------------

def test_monk_protection_blocks_vote_and_expires_next_day():
    game = day_game([sm.Role.SHOGUN, sm.Role.RONIN, sm.Role.MONK,
                     sm.Role.SENSEI, sm.Role.SAMURAI, sm.Role.BONSAI])
    monk = by_role(game, sm.Role.MONK)
    target = others_seat(game, monk)

    ok, _ = sm.submit_monk(game, monk.user_id, target)
    assert ok
    assert game.monk_protected == target
    ok, msg = sm.cast_vote(game, monk.user_id, target)
    assert not ok and "защитой" in msg

    # В тот же день повторно защитить нельзя — решение уже принято.
    ok, msg = sm.submit_monk(game, monk.user_id, target)
    assert not ok

    # На следующий день защита снимается, но игрок остаётся «использованным».
    sm.begin_day(game)
    assert game.monk_protected is None
    voter = next(p for p in sm.alive_players(game) if p is not monk)
    ok, _ = sm.cast_vote(game, voter.user_id, target)
    assert ok
    ok, msg = sm.submit_monk(game, monk.user_id, target)
    assert not ok and "уже был под защитой" in msg


def test_emperor_votes_count_double():
    game = day_game([sm.Role.SHOGUN, sm.Role.RONIN, sm.Role.EMPEROR,
                     sm.Role.SENSEI, sm.Role.SAMURAI, sm.Role.BONSAI])
    emperor = by_role(game, sm.Role.EMPEROR)
    other = next(p for p in sm.alive_players(game) if p is not emperor)
    victim = next(p for p in sm.alive_players(game)
                  if p not in (emperor, other))

    sm.cast_vote(game, emperor.user_id, victim.seat)
    sm.cast_vote(game, other.user_id, victim.seat)
    tally = sm.tally_votes(game)
    assert tally.counts[victim.seat] == 3  # 2 (Император) + 1
    assert tally.top_seat == victim.seat


def test_vote_tie_means_no_lynch():
    game = day_game([sm.Role.SHOGUN, sm.Role.RONIN, sm.Role.SENSEI,
                     sm.Role.SAMURAI, sm.Role.MONK, sm.Role.BONSAI])
    alive = sm.alive_players(game)
    a, b = alive[0], alive[1]
    sm.cast_vote(game, alive[2].user_id, a.seat)
    sm.cast_vote(game, alive[3].user_id, b.seat)
    tally = sm.tally_votes(game)
    assert tally.tied and tally.top_seat is None


def test_daimyo_veto_cancels_lynch_and_demotes():
    game = day_game([sm.Role.SHOGUN, sm.Role.RONIN, sm.Role.DAIMYO,
                     sm.Role.SENSEI, sm.Role.SAMURAI, sm.Role.BONSAI])
    daimyo = by_role(game, sm.Role.DAIMYO)
    victim = next(p for p in sm.alive_players(game) if p is not daimyo)
    for p in sm.alive_players(game):
        if p is not victim:
            sm.cast_vote(game, p.user_id, victim.seat)

    ok, msg = sm.apply_veto(game, daimyo.user_id)
    assert ok, msg
    assert daimyo.role is sm.Role.BONSAI          # стал обычным жителем
    assert victim.alive                           # казни нет
    ok, _ = sm.apply_veto(game, daimyo.user_id)
    assert not ok                                 # вето уже использовано


def test_lynch_reveals_role_and_counts_as_death():
    game = day_game([sm.Role.SHOGUN, sm.Role.RONIN, sm.Role.SENSEI,
                     sm.Role.SAMURAI, sm.Role.MONK, sm.Role.BONSAI])
    sensei = by_role(game, sm.Role.SENSEI)
    deaths = sm.apply_lynch(game, sensei.seat)
    assert len(deaths) == 1
    assert deaths[0].cause == "lynch"
    assert not sensei.alive


def test_dead_and_protected_targets_rejected_in_votes():
    game = day_game([sm.Role.SHOGUN, sm.Role.RONIN, sm.Role.MONK,
                     sm.Role.SENSEI, sm.Role.SAMURAI, sm.Role.BONSAI])
    monk = by_role(game, sm.Role.MONK)
    sm.submit_monk(game, monk.user_id, others_seat(game, monk))
    voter = next(p for p in sm.alive_players(game) if p is not monk)
    ok, msg = sm.cast_vote(game, voter.user_id, game.monk_protected)
    assert not ok
    # Голос мёртвого не учитывается.
    sm.begin_day(game)
    sm.cast_vote(game, voter.user_id, voter.seat)
    voter.alive = False
    tally = sm.tally_votes(game)
    assert voter.user_id not in tally.by_voter


# ---------------------------------------------------------------------------
# Условия победы
# ---------------------------------------------------------------------------

def test_town_wins_when_mafia_wiped():
    game = make_game(6, [sm.Role.SHOGUN, sm.Role.RONIN, sm.Role.SENSEI,
                         sm.Role.SAMURAI, sm.Role.MONK, sm.Role.BONSAI])
    for role in (sm.Role.SHOGUN, sm.Role.RONIN):
        sm.player_by_seat(game, seat_of(game, role)).alive = False
    winner = sm.check_winner(game)
    assert winner is not None and winner.town_won
    town_ids = {p.user_id for p in game.players
                if p.original_role in (sm.Role.SENSEI, sm.Role.SAMURAI,
                                       sm.Role.MONK, sm.Role.BONSAI)}
    assert set(winner.winners) == town_ids


def test_mafia_wins_at_parity():
    game = make_game(6, [sm.Role.SHOGUN, sm.Role.RONIN, sm.Role.SENSEI,
                         sm.Role.SAMURAI, sm.Role.MONK, sm.Role.BONSAI])
    for p in list(sm.alive_players(game)):
        if p.role not in sm.MAFIA_ROLES:
            p.alive = False
    winner = sm.check_winner(game)
    assert winner is not None and winner.mafia_won
    assert set(winner.winners) == {
        p.user_id for p in game.players
        if p.original_role in sm.MAFIA_ROLES
    }


def test_neutral_roles_win_only_if_alive_at_the_end():
    game = make_game(6, [sm.Role.SHOGUN, sm.Role.RONIN, sm.Role.KATANA_MASTER,
                         sm.Role.SENSEI, sm.Role.SAMURAI, sm.Role.BONSAI])
    # Мафия в паритете с одиноким катаной: победа мафии, катана жив.
    for p in list(sm.alive_players(game)):
        if p.role not in sm.MAFIA_ROLES and p.role is not sm.Role.KATANA_MASTER:
            p.alive = False
    winner = sm.check_winner(game)
    assert winner.mafia_won
    katana = by_role(game, sm.Role.KATANA_MASTER)
    assert katana.user_id in winner.winners

    # Мёртвый нейтрал в победители не попадает.
    katana.alive = False
    winner = sm.check_winner(game)
    assert winner.mafia_won
    assert katana.user_id not in winner.winners


def test_draw_when_table_is_empty():
    game = make_game(5)
    for p in game.players:
        p.alive = False
    winner = sm.check_winner(game)
    assert winner is not None and winner.draw


def test_game_continues_while_no_side_wins():
    game = make_game(6, [sm.Role.SHOGUN, sm.Role.RONIN, sm.Role.SENSEI,
                         sm.Role.SAMURAI, sm.Role.MONK, sm.Role.BONSAI])
    assert sm.check_winner(game) is None


# ---------------------------------------------------------------------------
# Завершение цикла
# ---------------------------------------------------------------------------

def test_night_requires_all_core_actors():
    game = make_game(6, [sm.Role.SHOGUN, sm.Role.RONIN, sm.Role.SENSEI,
                         sm.Role.SAMURAI, sm.Role.MONK, sm.Role.BONSAI])
    assert not sm.night_complete(game)
    submit(game, sm.Role.SENSEI, sm.NightKind.CHECK,
           others_seat(game, by_role(game, sm.Role.SENSEI)))
    submit(game, sm.Role.SAMURAI, sm.NightKind.PROTECT,
           others_seat(game, by_role(game, sm.Role.SAMURAI)))
    assert not sm.night_complete(game)  # без решения Сёгуна ночь не закрыта
    submit(game, sm.Role.SHOGUN, sm.NightKind.MAFIA,
           others_seat(game, by_role(game, sm.Role.SHOGUN)))
    assert sm.night_complete(game)
    # Ронин необязателен: его отсутствие не блокирует ночь.
    assert sm.night_required(game) == {
        by_role(game, sm.Role.SENSEI).user_id,
        by_role(game, sm.Role.SAMURAI).user_id,
        by_role(game, sm.Role.SHOGUN).user_id,
    }


def test_dead_players_cannot_act():
    game = make_game(6, [sm.Role.SHOGUN, sm.Role.RONIN, sm.Role.SENSEI,
                         sm.Role.SAMURAI, sm.Role.MONK, sm.Role.BONSAI])
    sensei = by_role(game, sm.Role.SENSEI)
    sensei.alive = False
    ok, _ = sm.submit_night(game, sensei.user_id, sm.NightKind.CHECK, 1)
    assert not ok


def test_wrong_role_cannot_use_foreign_action():
    game = make_game(6, [sm.Role.SHOGUN, sm.Role.RONIN, sm.Role.SENSEI,
                         sm.Role.SAMURAI, sm.Role.MONK, sm.Role.BONSAI])
    monk = by_role(game, sm.Role.MONK)
    ok, msg = sm.submit_night(game, monk.user_id, sm.NightKind.KILL, 1)
    assert not ok and "ночного действия" in msg


def test_premium_emoji_wraps_random_ids():
    """Премиум-эмодзи: HTML-ссылка на случайный id из набора."""
    for char, ids in sm.PREMIUM_EMOJI.items():
        out = sm.premium(char)
        assert out.startswith('<a href="tg://emoji?id=')
        assert out.endswith(f">{char}</a>")
        assert any(f"id={eid}" in out for eid in ids)
    # Неизвестный эмодзи остаётся как есть — хелпер безопасен везде.
    assert sm.premium("🍀") == "🍀"
    # Рандом: несколько вызовов дают разные id (3 id, 30 раз).
    assert len({sm.premium("💀") for _ in range(30)}) > 1


# --------------------------------------------------------------------------
# Пресеты состава (/sm setup N)
# --------------------------------------------------------------------------

def test_build_setup_sizes_and_mafia_ratio():
    """Ровно N ролей, мафия ⌊N/3⌋ (мин 1), роли из каталога."""
    for n in (5, 6, 7, 8, 10, 12, 15):
        deck = sm.build_setup(n)
        assert len(deck) == n, n
        maf = sum(1 for r in deck if r in sm.MAFIA_ROLES)
        assert maf == max(1, n // 3), n
        assert deck[0] is sm.Role.SHOGUN
        for role in deck:
            assert role in sm.ROLE_SPECS


def test_build_setup_rejects_out_of_range():
    import pytest
    for bad in (4, 16, 0):
        with pytest.raises(ValueError):
            sm.build_setup(bad)


def test_start_game_uses_setup_deck():
    game = sm.create_game(-100, 1)
    for i in range(6):
        sm.add_player(game, 2000 + i, f"P{i}", None)
    game.setup = 6
    sm.start_game(game, rng=random.Random(1))
    maf = sum(1 for p in game.players if p.role in sm.MAFIA_ROLES)
    assert maf == 2                      # ⌊6/3⌋
    assert len(game.players) == 6
