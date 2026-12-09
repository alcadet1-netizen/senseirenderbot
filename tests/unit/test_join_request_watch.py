from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

import pytest
from aiogram.types import Update

from src.services.join_request_watch import JoinRequestWatch


def setup_watch(status='left', present=True):
    now = datetime.now(timezone.utc)
    collection = NS(create_index=AsyncMock(), update_one=AsyncMock(), delete_many=AsyncMock(),
                    find_one_and_update=AsyncMock(), find_one=AsyncMock(return_value={'_id': 3} if present else None))
    container = NS(mongo_client=NS(database=NS(join_request_watch=collection)))
    bot = NS(get_chat_member=AsyncMock(return_value=NS(status=status, is_member=False)), send_message=AsyncMock())
    watch = JoinRequestWatch(container, bot)
    item = {'_id': 3, 'chat_id': -100, 'chat_type': 'supergroup', 'user_id': 77,
            'user': {'id': 77, 'is_bot': False, 'first_name': 'New'},
            'next_check': now, 'expires_at': now + timedelta(days=1)}
    collection.find_one_and_update.return_value = item
    return watch, collection, bot


def request_update(chat_type='supergroup'):
    return Update.model_validate({'update_id': 3, 'chat_join_request': {
        'chat': {'id': -100, 'type': chat_type, 'title': 'Dojo'},
        'from': {'id': 77, 'is_bot': False, 'first_name': 'New'},
        'date': 1700000000, 'user_chat_id': 1234}})


@pytest.mark.asyncio
async def test_request_only_records_no_registration_or_welcome():
    watch, collection, bot = setup_watch()
    await watch.capture(request_update())
    collection.update_one.assert_awaited_once()
    assert collection.update_one.await_args.kwargs['upsert'] is True
    data = collection.update_one.await_args.args[1]['$setOnInsert']
    assert data['user_id'] == 77 and 'user_chat_id' not in data
    bot.send_message.assert_not_awaited()
    bot.get_chat_member.assert_not_awaited()


@pytest.mark.asyncio
async def test_channel_request_is_ignored():
    watch, collection, _ = setup_watch()
    await watch.capture(request_update('channel'))
    collection.update_one.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize('status', ['left', 'kicked', 'restricted'])
async def test_unconfirmed_request_never_welcomes(status):
    watch, collection, bot = setup_watch(status)
    with patch('src.services.join_request_watch.group_admin_access.allowed', new=AsyncMock(return_value=True)), \
         patch('src.services.join_request_watch._handle_join', new_callable=AsyncMock) as welcome:
        assert await watch.check_one()
    welcome.assert_not_awaited()
    collection.delete_many.assert_not_awaited()
    bot.send_message.assert_not_awaited()


@pytest.mark.asyncio
async def test_confirmed_member_uses_existing_join_flow_and_clears_pending():
    watch, collection, bot = setup_watch('member')
    with patch('src.services.join_request_watch.group_admin_access.allowed', new=AsyncMock(return_value=True)), \
         patch('src.services.join_request_watch._handle_join', new_callable=AsyncMock) as welcome:
        assert await watch.check_one()
    user, container, event = welcome.await_args.args
    assert user.id == 77 and event.chat.id == -100 and container is watch.container
    await event.answer('hello', parse_mode='HTML')
    bot.send_message.assert_awaited_once_with(-100, 'hello', parse_mode='HTML')
    collection.delete_many.assert_awaited_once_with({'chat_id': -100, 'user_id': 77})


@pytest.mark.asyncio
async def test_normal_join_removing_request_prevents_fallback():
    watch, collection, _ = setup_watch('member', present=False)
    with patch('src.services.join_request_watch.group_admin_access.allowed', new=AsyncMock(return_value=True)), \
         patch('src.services.join_request_watch._handle_join', new_callable=AsyncMock) as welcome:
        await watch.check_one()
    welcome.assert_not_awaited()


@pytest.mark.asyncio
async def test_check_error_keeps_request_for_retry():
    watch, collection, bot = setup_watch()
    bot.get_chat_member.side_effect = OSError('offline')
    with patch('src.services.join_request_watch.group_admin_access.allowed', new=AsyncMock(return_value=True)):
        await watch.check_one()
    collection.delete_many.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize('description', ['Bad Request: member not found', 'member not found'])
async def test_member_not_found_remains_pending_without_error_or_welcome(description, caplog):
    import logging
    from aiogram.exceptions import TelegramBadRequest
    from aiogram.methods import GetChatMember

    watch, collection, bot = setup_watch()
    bot.get_chat_member.side_effect = TelegramBadRequest(
        method=GetChatMember(chat_id=-100, user_id=77), message=description)
    with caplog.at_level(logging.DEBUG, logger='src.services.join_request_watch'), \
         patch('src.services.join_request_watch.group_admin_access.allowed', new=AsyncMock(return_value=True)), \
         patch('src.services.join_request_watch._handle_join', new_callable=AsyncMock) as welcome:
        assert await watch.check_one()
    welcome.assert_not_awaited()
    bot.send_message.assert_not_awaited()
    collection.delete_many.assert_not_awaited()
    assert not any(record.levelno >= logging.ERROR for record in caplog.records)
    claim = collection.find_one_and_update.await_args.args
    assert 'next_check' in claim[1]['$set']


@pytest.mark.asyncio
async def test_pending_member_not_found_can_later_be_confirmed():
    from aiogram.exceptions import TelegramBadRequest
    from aiogram.methods import GetChatMember
    watch, collection, bot = setup_watch()
    bot.get_chat_member.side_effect = [
        TelegramBadRequest(method=GetChatMember(chat_id=-100, user_id=77), message='Bad Request: member not found'),
        NS(status='member', is_member=True),
    ]
    with patch('src.services.join_request_watch.group_admin_access.allowed', new=AsyncMock(return_value=True)), \
         patch('src.services.join_request_watch._handle_join', new_callable=AsyncMock) as welcome:
        await watch.check_one()
        welcome.assert_not_awaited()
        collection.delete_many.assert_not_awaited()
        await watch.check_one()
    welcome.assert_awaited_once()
    collection.delete_many.assert_awaited_once_with({'chat_id': -100, 'user_id': 77})


@pytest.mark.asyncio
@pytest.mark.parametrize('description', ['Bad Request: chat not found', 'Bad Request: not enough rights',
                                         'Bad Request: member not found in this chat'])
async def test_other_telegram_bad_requests_are_not_silenced(description, caplog):
    import logging
    from aiogram.exceptions import TelegramBadRequest
    from aiogram.methods import GetChatMember
    watch, collection, bot = setup_watch()
    bot.get_chat_member.side_effect = TelegramBadRequest(
        method=GetChatMember(chat_id=-100, user_id=77), message=description)
    with caplog.at_level(logging.ERROR, logger='src.services.join_request_watch'), \
         patch('src.services.join_request_watch.group_admin_access.allowed', new=AsyncMock(return_value=True)), \
         patch('src.services.join_request_watch._handle_join', new_callable=AsyncMock) as welcome:
        assert await watch.check_one()
    welcome.assert_not_awaited()
    collection.delete_many.assert_not_awaited()
    assert any('Join request check failed' in record.message for record in caplog.records)


@pytest.mark.asyncio
async def test_participant_id_invalid_retries_quietly_then_drops_fallback(caplog):
    import logging
    from aiogram.exceptions import TelegramBadRequest
    from aiogram.methods import GetChatMember
    watch, collection, bot = setup_watch()
    error = TelegramBadRequest(method=GetChatMember(chat_id=-100, user_id=77),
                               message='Bad Request: PARTICIPANT_ID_INVALID')
    bot.get_chat_member.side_effect = error
    now = datetime.now(timezone.utc)
    base = {'_id': 3, 'chat_id': -100, 'chat_type': 'supergroup', 'user_id': 77,
            'user': {'id': 77, 'is_bot': False, 'first_name': 'New'},
            'next_check': now, 'expires_at': now + timedelta(days=1)}
    second, third = dict(base), dict(base)
    second['invalid_attempts'] = 1
    third['invalid_attempts'] = 2
    collection.find_one_and_update.side_effect = [base, second, third]
    with caplog.at_level(logging.DEBUG, logger='src.services.join_request_watch'), \
         patch('src.services.join_request_watch.group_admin_access.allowed', new=AsyncMock(return_value=True)), \
         patch('src.services.join_request_watch._handle_join', new_callable=AsyncMock) as welcome:
        for _ in range(2):
            assert await watch.check_one()
            collection.delete_many.assert_not_awaited()
        assert await watch.check_one()
    welcome.assert_not_awaited()
    bot.send_message.assert_not_awaited()
    collection.delete_many.assert_awaited_once_with({'_id': 3})
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1 and 'invalid-participant' in warnings[0].message
    assert not any(record.levelno >= logging.ERROR for record in caplog.records)


@pytest.mark.asyncio
async def test_participant_id_invalid_allows_later_confirmation():
    from aiogram.exceptions import TelegramBadRequest
    from aiogram.methods import GetChatMember
    watch, collection, bot = setup_watch()
    bot.get_chat_member.side_effect = [
        TelegramBadRequest(method=GetChatMember(chat_id=-100, user_id=77),
                           message='Bad Request: PARTICIPANT_ID_INVALID'),
        NS(status='member', is_member=True),
    ]
    with patch('src.services.join_request_watch.group_admin_access.allowed', new=AsyncMock(return_value=True)), \
         patch('src.services.join_request_watch._handle_join', new_callable=AsyncMock) as welcome:
        assert await watch.check_one()
        welcome.assert_not_awaited()
        collection.delete_many.assert_not_awaited()
        await watch.check_one()
    welcome.assert_awaited_once()
    collection.update_one.assert_awaited_once_with({'_id': 3}, {'$set': {'invalid_attempts': 1}})
    collection.delete_many.assert_awaited_once_with({'chat_id': -100, 'user_id': 77})


@pytest.mark.asyncio
async def test_member_not_found_from_admin_check_is_not_hidden(caplog):
    import logging
    from aiogram.exceptions import TelegramBadRequest
    from aiogram.methods import GetChatMember
    watch, collection, bot = setup_watch()
    error = TelegramBadRequest(method=GetChatMember(chat_id=-100, user_id=1),
                               message='Bad Request: member not found')
    with caplog.at_level(logging.ERROR, logger='src.services.join_request_watch'), \
         patch('src.services.join_request_watch.group_admin_access.allowed', new=AsyncMock(side_effect=error)):
        await watch.check_one()
    bot.get_chat_member.assert_not_awaited()
    collection.delete_many.assert_not_awaited()
    assert any('Join request check failed' in record.message for record in caplog.records)
