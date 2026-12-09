"""Премиум-эмодзи в уведомлениях боя с боссом (рандом из утверждённых ID).

⚔️ -> BOSS_ATTACK_EMOJI_IDS, 🎁 -> GIFT_EMOJI_IDS; обычный эмодзи остаётся
фолбэком внутри <tg-emoji> и в plain-фолбэке сообщений.
"""
import re
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

import pytest

from src.core.constants import BOSS_ATTACK_EMOJI_IDS, GIFT_EMOJI_IDS
from src.core.visuals import Visuals
from tests.unit.test_bossny import (  # noqa: F401
    always_lucky,
    fake_transactions,
    rng_controllable,
)

TG_EMOJI_RE = re.compile(r'<tg-emoji emoji-id="(\d+)">([^<]+)</tg-emoji>')


def emoji_id_of(text: str) -> str:
    match = TG_EMOJI_RE.search(text)
    assert match, f'нет tg-emoji в: {text[:120]!r}'
    return match.group(1)


# ------------------------------------------------------------------ helpers

def test_helpers_use_only_approved_ids_and_keep_fallback():
    for _ in range(30):
        attack = Visuals.random_boss_attack_emoji()
        emoji_id, fallback = TG_EMOJI_RE.match(attack).groups()
        assert emoji_id in BOSS_ATTACK_EMOJI_IDS and fallback == '⚔️'
        gift = Visuals.random_gift_emoji()
        emoji_id, fallback = TG_EMOJI_RE.match(gift).groups()
        assert emoji_id in GIFT_EMOJI_IDS and fallback == '🎁'


def test_helpers_randomize_per_call():
    seen = {Visuals.random_boss_attack_emoji() for _ in range(60)}
    assert len(seen) > 1  # не один эмодзи, зашитый на импорте


# -------------------------------------------------------- hit alert (⚔️)

@pytest.mark.asyncio
async def test_hit_alert_starts_with_random_premium_attack_emoji():
    from tests.unit.test_boss_mode import boss_attack_fixture
    from src.bot.handlers import boss_commands

    commands, event, container, bot = boss_attack_fixture(damage=25)
    with (patch.object(commands, 'CallbackQuery', getattr(
            __import__('tests.unit.test_boss_mode', fromlist=['FakeBossCallback']),
            'FakeBossCallback')),
          patch('src.services.boss_reward_service.award_boss_gram', new_callable=AsyncMock),
          patch('src.services.boss_runtime.refresh_boss', new_callable=AsyncMock)):
        await commands.process_boss_attack(event, container, is_ult=False)
    text = bot.send_message.await_args.args[1]
    assert emoji_id_of(text) in BOSS_ATTACK_EMOJI_IDS
    # после эмодзи сообщение не изменилось
    rest = text[TG_EMOJI_RE.match(text).end():].lstrip()
    assert rest.startswith('@Ronin · <b>−25 HP</b>')


@pytest.mark.asyncio
async def test_ulta_alert_keeps_lightning_emoji():
    from tests.unit.test_boss_mode import boss_attack_fixture
    from src.bot.handlers import boss_commands

    commands, event, container, bot = boss_attack_fixture(damage=25)
    with (patch.object(commands, 'CallbackQuery', getattr(
            __import__('tests.unit.test_boss_mode', fromlist=['FakeBossCallback']),
            'FakeBossCallback')),
          patch('src.services.boss_reward_service.award_boss_gram', new_callable=AsyncMock),
          patch('src.services.boss_runtime.refresh_boss', new_callable=AsyncMock)):
        await commands.process_boss_attack(event, container, is_ult=True)
    text = bot.send_message.await_args.args[1]
    assert text.startswith('⚡ Ульта · @Ronin')  # ⚡ не в задании — не трогаем


# --------------------------------------------------- карточка боя (⚔️/🎁)

def test_boss_card_uses_premium_emojis_for_battle_lines():
    from src.bot.presenters.boss_presenter import BossPresenter
    from src.core.constants import BOSSNY_BOSS_ID
    import time as _time

    state = {
        '_id': 'boss_state', 'boss_id': BOSSNY_BOSS_ID, 'battle_id': 'b1',
        'hp': 6000, 'max_hp': 12000, 'shield': 0, 'max_shield': 0,
        'break_until': 0.0, 'start_time': _time.time(), 'deadline': None,
        'intro': '', 'hits': {'7': {'name': 'Ронин', 'dmg': 500, 'count': 3}},
        'cooldowns': {}, 'battle_log': [{'name': 'Ронин', 'dmg': 100,
                                         'is_ult': False, 'crit': False,
                                         'evaded': False, 'is_weakness': False}],
        'combo_count': 3, 'last_combo_time': _time.time(),
        'weakness_until': 0.0, 'is_dead': False, 'is_expired': False,
        'seasonal': True, 'ny_chimes': 2, 'ny_chimes_total': 2, 'ny_gift_at': 0.0,
    }
    caption = BossPresenter.render_boss_caption(state)
    attack_ids = [emoji_id_of(line) for line in caption.splitlines()
                  if 'Серия:' in line or 'Атака · перерыв' in line]
    assert len(attack_ids) == 2
    assert all(e in BOSS_ATTACK_EMOJI_IDS for e in attack_ids)
    gift_ids = [emoji_id_of(line) for line in caption.splitlines()
                if 'Фонд победы' in line or 'Подарок под ёлкой' in line]
    assert len(gift_ids) == 2
    assert all(e in GIFT_EMOJI_IDS for e in gift_ids)


# -------------------------------------------------- подарки NY-босса (🎁)

@pytest.mark.asyncio
async def test_gift_messages_carry_random_premium_gift_emoji(fake_transactions, always_lucky):
    """Сундуки за удар и полночь — с рандомным премиум-эмодзи из списка."""
    from src.services.bossny_service import apply_hit_extras, grant_midnight_gift
    from tests.unit.test_bossny import make_container, seasonal_state

    # always_lucky фиксирует роллы даров: сундук даётся гарантированно
    container, _ = make_container()
    lines = await apply_hit_extras(container, seasonal_state(), 7, hit_count=1)
    chest_line = next(line for line in lines if 'CHANCE' in line)
    assert emoji_id_of(chest_line) in GIFT_EMOJI_IDS

    lines = await grant_midnight_gift(container, seasonal_state(), 7, 12)
    # полночный подарок: 🎅-строка не в списке замены, шапка без 🎁 — не тронуты
    assert 'БОЙ КУРАНТОВ' in lines[0]


@pytest.mark.asyncio
async def test_claimed_card_uses_gift_emoji_and_html(fake_transactions, rng_controllable):
    """Карточка «Подарок забрал …»: рандомный 🎁-эмодзи + HTML (иначе @-ссылка
    показывалась бы сырым тегом)."""
    from src.services.bossny_service import claim_gift
    from tests.unit.test_bossny import make_container

    container, db = make_container()
    db.bossny_gifts.docs['g10'] = {'_id': 'g10', 'status': 'pending',
                                   'expires_at': __import__('time').time() + 60,
                                   'chat_id': -100, 'message_id': 77}
    bot = AsyncMock()
    cb = NS(from_user=NS(id=7, username='winner', first_name='Вася', is_bot=False),
            data='bossny_gift:g10', answer=AsyncMock(),
            message=NS(answer=AsyncMock()), bot=bot)
    from src.bot.handlers.boss_commands import claim_bossny_gift
    await claim_bossny_gift(cb, container)
    kwargs = bot.edit_message_text.await_args.kwargs
    text = bot.edit_message_text.await_args.args[0]
    assert kwargs['parse_mode'] == 'HTML'
    assert emoji_id_of(text) in GIFT_EMOJI_IDS
    assert '@winner' in text and 'tg://user' not in text  # ник @username
    cb.answer.assert_awaited_once()


def test_claim_button_carries_premium_icon_id():
    """Кнопка подарка — иконка из списка 🎁 (паттерн banzai)."""
    from src.services.bossny_service import spawn_gift
    from tests.unit.test_bossny import make_container, seasonal_state

    async def check():
        container, _ = make_container()
        bot = AsyncMock()
        bot.send_message.return_value = NS(message_id=1)
        await spawn_gift(bot, container, -100, seasonal_state(), lifetime=60)
        button = bot.send_message.call_args.kwargs['reply_markup'].inline_keyboard[0][0]
        assert button.icon_custom_emoji_id in GIFT_EMOJI_IDS
        assert button.callback_data.startswith('bossny_gift:')

    import asyncio
    asyncio.run(check())
