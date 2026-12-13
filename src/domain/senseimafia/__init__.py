"""Домен игры «Синкей-мафия» (Sensei Mafia).

Чистая игровая логика: роли, состояние, движок. Без Telegram и БД —
сервис и хендлеры только обходят её стороной.
"""

from .emoji import (
    PREMIUM_EMOJI,
    premium,
)
from .engine import (
    CheckEntry,
    Death,
    Game,
    GameEvent,
    NightKind,
    NightResult,
    Phase,
    Player,
    TallyResult,
    WinnerInfo,
    add_player,
    alive_mafia,
    alive_players,
    apply_deaths,
    apply_lynch,
    apply_veto,
    assign_roles,
    begin_day,
    begin_night,
    cast_vote,
    check_winner,
    create_game,
    monk_candidates,
    night_complete,
    night_required,
    ninja_view,
    player_by_seat,
    player_by_user,
    remove_player,
    resolve_night,
    roster_text,
    shogun_tally,
    start_game,
    submit_monk,
    submit_night,
    tally_votes,
    vote_candidates,
)
from .models import (
    NIGHT_KIND_BY_ROLE,
    REQUIRED_NIGHT_ROLES,
)
from .roles import (
    MAFIA_ROLES,
    MAX_PLAYERS,
    MIN_PLAYERS,
    NEUTRAL_ROLES,
    ROLE_SPECS,
    SETUP_SIZES,
    Alignment,
    Role,
    RoleSpec,
    alignment_of,
    build_deck,
    build_setup,
    mafia_count_for,
    role_card,
    role_title,
    roles_catalog,
    setup_mafia_count,
    spec_field,
)
from .serialize import (
    DAY_STAGES,
    game_from_doc,
    game_to_doc,
)

__all__ = [
    "Alignment", "MAX_PLAYERS", "MIN_PLAYERS", "MAFIA_ROLES", "NEUTRAL_ROLES",
    "ROLE_SPECS", "SETUP_SIZES", "Role", "RoleSpec", "alignment_of",
    "build_deck", "build_setup", "mafia_count_for", "role_card",
    "role_title", "spec_field",
    "roles_catalog", "setup_mafia_count",
    "CheckEntry", "Death", "Game", "GameEvent", "NightKind", "NightResult",
    "NIGHT_KIND_BY_ROLE", "REQUIRED_NIGHT_ROLES",
    "DAY_STAGES", "game_from_doc", "game_to_doc",
    "PREMIUM_EMOJI", "premium",
    "Phase", "Player", "TallyResult", "WinnerInfo",
    "add_player", "alive_mafia", "alive_players", "apply_deaths",
    "apply_lynch", "apply_veto", "assign_roles", "begin_day", "begin_night",
    "cast_vote", "check_winner", "create_game", "monk_candidates",
    "night_complete", "night_required", "ninja_view", "player_by_seat",
    "player_by_user", "remove_player", "resolve_night", "roster_text",
    "shogun_tally", "start_game", "submit_monk", "submit_night",
    "tally_votes", "vote_candidates",
]
