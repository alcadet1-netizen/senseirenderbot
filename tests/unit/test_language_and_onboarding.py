"""Language choice + onboarding hints: storage, UI hooks, localized chrome."""
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.core.i18n import LANGS, STRINGS, normalize, tr
from src.bot.language_menu import language_keyboard


# ------------------------------------------------------------------ i18n core

def test_every_string_exists_in_every_language():
    for key, translations in STRINGS.items():
        assert set(translations) == set(LANGS), f'{key} missing a language'


def test_normalize_defaults_unknown_to_ru():
    assert normalize('en') == 'en'
    assert normalize(None) == 'ru'
    assert normalize('de') == 'ru'
    assert normalize('RU') == 'ru'  # not a listed code -> default


def test_tr_formats_params_and_falls_back_cleanly():
    assert tr('en', 'level_up', level=7) == '🎉 <b>LEVEL 7!</b>'
    assert tr('ru', 'level_up', level=7) == '🎉 <b>УРОВЕНЬ 7!</b>'
    assert tr('en', 'level_up') == '🎉 <b>LEVEL {level}!</b>'  # no kwargs: verbatim


def test_language_keyboard_marks_the_active_choice():
    kb_en = language_keyboard('en')
    assert kb_en.inline_keyboard[1][0].text.endswith('✅')
    assert not kb_en.inline_keyboard[0][0].text.endswith('✅')
    kb_none = language_keyboard(None)
    assert '✅' not in kb_none.inline_keyboard[0][0].text


# ------------------------------------------------------------- user service

class UsersFake:
    def __init__(self):
        self.docs = {7: {'id': 7, 'coins': 1, 'hints': {}}}
        self.updates = []

    async def update_one(self, query, changes, **kwargs):
        self.updates.append((query, changes))
        doc = self.docs.get(query.get('id'))
        if doc is None:
            return NS(matched_count=0)
        for key, cond in query.items():
            if key != 'id' and isinstance(cond, dict) and '$ne' in cond:
                value = doc
                for part in key.split('.'):
                    if not isinstance(value, dict):
                        value = None
                        break
                    value = value.get(part)
                if value == cond['$ne']:
                    return NS(matched_count=0)
        for key, value in changes.get('$set', {}).items():
            if '.' in key:
                parent, leaf = key.split('.', 1)
                doc.setdefault(parent, {})[leaf] = value
            else:
                doc[key] = value
        return NS(matched_count=1)

    async def find_one(self, query):
        return self.docs.get(query.get('id'))


def make_user_service():
    from src.services.user_service import UserService
    service = UserService.__new__(UserService)
    users = UsersFake()
    service.users = users
    return service, users


@pytest.mark.asyncio
async def test_set_language_persists_and_mark_hint_claims_once():
    service, users = make_user_service()
    await service.set_language(7, 'en')
    assert users.docs[7]['language'] == 'en'
    assert await service.mark_hint(7, 'dojo') is True
    assert await service.mark_hint(7, 'dojo') is False  # second claim loses
    assert users.docs[7]['hints'] == {'dojo': True}


@pytest.mark.asyncio
async def test_language_offer_skips_when_already_chosen():
    from src.bot.language_menu import offer_language_selection
    # already chosen -> silence
    container = NS(user_service=NS(
        get_profile=AsyncMock(return_value={'id': 7, 'language': 'en'})))
    bot = AsyncMock()
    assert await offer_language_selection(bot, 100, container, 7) is False
    bot.send_message.assert_not_awaited()
    # no language stored: the offer goes out
    container.user_service.get_profile = AsyncMock(return_value={'id': 9})
    assert await offer_language_selection(bot, 100, container, 9) is True
    bot.send_message.assert_awaited_once()


# ------------------------------------------------- reward path language flow

@pytest.mark.asyncio
async def test_reward_result_carries_profile_language(monkeypatch):
    from tests.unit.test_economy_emission import economy as stateful_economy

    async def tx(mongo, callback):
        return await callback('test-session')
    monkeypatch.setattr('src.services.economy_service.transaction', tx)
    service, db = stateful_economy(
        [{'_id': 'single', 'coins': 10000, 'total_emitted': 10000}], user_coins=100)
    db.users.docs[7].update(language='en', is_banned=False)
    result = await service.process_message_reward(user_id=7, apply_rewards=True)
    assert result['language'] == 'en'


def _processor(container):
    from src.bot.middlewares.user_activity import ActivityProcessor, ActivityConfig
    return ActivityProcessor(container, ActivityConfig())


@pytest.mark.asyncio
async def test_processor_localizes_starter_kit_and_hints_for_en():
    from src.bot.middlewares.user_activity import RewardResult, NotificationType
    container = NS(user_service=NS(mark_hint=AsyncMock(return_value=True)))
    processor = _processor(container)
    user = NS(id=42, is_bot=False, username='u', full_name='U')
    kit = processor._format_starter_kit(user, RewardResult(
        success=True, starter_coins=3000, messages_count=1, language='en'))
    assert 'STARTER KIT' in kit and '+3000' in kit and 'u' in kit
    hints = await processor._maybe_onboarding_hints(
        user, -100, RewardResult(success=True, messages_count=3, language='en'))
    assert len(hints) == 1
    assert hints[0].type == NotificationType.ONBOARDING
    assert 'Try /dojo' in hints[0].text and 'Кружи' not in hints[0].text
    container.user_service.mark_hint.assert_awaited_once_with(42, 'dojo')


@pytest.mark.asyncio
async def test_processor_hints_fire_only_at_exact_milestones_and_localize_ru():
    from src.bot.middlewares.user_activity import RewardResult
    container = NS(user_service=NS(mark_hint=AsyncMock(return_value=True)))
    processor = _processor(container)
    user = NS(id=42, is_bot=False, username='u', full_name='U')
    assert await processor._maybe_onboarding_hints(
        user, -100, RewardResult(success=True, messages_count=4, language='ru')) == []
    hints = await processor._maybe_onboarding_hints(
        user, -100, RewardResult(success=True, messages_count=10, language='ru'))
    assert '/senseidaily' in hints[0].text


def test_formatter_en_chrome_for_level_up_ticket_achievement():
    from src.bot.middlewares.user_activity import DefaultNotificationFormatter, LevelUpData, TicketData, AchievementData
    fmt = DefaultNotificationFormatter()
    user = NS(id=1, username='u', full_name='U', first_name='U')
    level = fmt.format_level_up(user, LevelUpData(old_level=1, new_level=2,
                                                  level_name='Ученик'), language='en')
    assert 'LEVEL 2' in level and 'УРОВЕНЬ' not in level
    ticket = fmt.format_ticket(user, TicketData(code='CODE-1'), language='en')
    assert 'New ticket!' in ticket and 'Код' not in ticket
    ach = fmt.format_achievement(user, AchievementData(
        id='ach1', name='Мастер', description='Станьте мастером', rarity='rare',
        icon='🥋', xp_reward=10, coin_reward=5), language='en')
    assert 'ACHIEVEMENT' in ach and 'Мастер' in ach  # name is content, stays RU for now
