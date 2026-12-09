"""The hot reward path must skip redundant Mongo round-trips, not outcomes."""
import pytest

from tests.unit.test_economy_emission import economy as stateful_economy


@pytest.fixture(autouse=True)
def fake_tx(monkeypatch):
    async def tx(mongo, callback):
        return await callback('test-session')
    monkeypatch.setattr('src.services.economy_service.transaction', tx)


def counting_user_ops(service):
    """Wrap users.update_one to record every query+changes pair it receives."""
    calls = []
    real_update = service.users.update_one

    async def counting_update(query, changes, **kwargs):
        calls.append((query, changes))
        return await real_update(query, changes, **kwargs)

    service.users.update_one = counting_update
    return calls


@pytest.mark.asyncio
async def test_second_hot_message_skips_referral_push_and_identity_set():
    from datetime import datetime, timezone
    service, db = stateful_economy(
        [{'_id': 'single', 'coins': 10000, 'total_emitted': 10000}], user_coins=100)
    db.users.docs[7].update(referral_version=2, referral_activity_days=[],
                            referral_bonus_paid=False, username=None,
                            first_name='', last_name=None, is_banned=False)
    calls = counting_user_ops(service)

    # First message of the day with changed identity: push + $set are expected.
    await service.process_message_reward(user_id=7, username='u', first_name='U',
                                         apply_rewards=True)
    assert any('referral_activity_days' in q for q, _ in calls)
    assert any('$set' in c for _, c in calls)
    assert db.users.docs[7]['referral_activity_days'] == [
        datetime.now(timezone.utc).date().isoformat()]
    assert db.users.docs[7]['username'] == 'u'

    # Repeat message with identical identity: neither fires again.
    calls.clear()
    result = await service.process_message_reward(user_id=7, username='u', first_name='U',
                                                  apply_rewards=True)
    assert result['success'] is True
    assert calls == []
    assert db.users.docs[7]['messages_count'] == 2
    assert db.users.docs[7]['coins'] > 100


@pytest.mark.asyncio
async def test_referral_push_never_fires_on_profile_creation():
    """A brand-new profile cannot be referral-v2 yet: no push, no $set."""
    service, db = stateful_economy(
        [{'_id': 'single', 'coins': 10000, 'total_emitted': 10000}])
    db.users.docs.clear()
    calls = counting_user_ops(service)
    result = await service.process_message_reward(user_id=999, username='new_user',
                                                  first_name='New', apply_rewards=True)
    assert result['success'] is True
    assert calls == []
    assert 999 in db.users.docs


@pytest.mark.asyncio
async def test_banned_referral_user_still_records_the_day_before_refusing():
    """Original semantics: the referral push happened before the ban check."""
    service, db = stateful_economy(
        [{'_id': 'single', 'coins': 10000, 'total_emitted': 10000}], user_coins=100)
    db.users.docs[7].update(referral_version=2, referral_activity_days=[],
                            referral_bonus_paid=False, is_banned=True)
    calls = counting_user_ops(service)
    result = await service.process_message_reward(user_id=7, apply_rewards=True)
    assert result['success'] is False and result['reason'] == 'banned'
    assert any('referral_activity_days' in q for q, _ in calls)


@pytest.mark.asyncio
async def test_settle_credits_via_find_one_and_update_and_draws_both_banks():
    """Small 'single' bank: the debit spills into 'main' in fixed order."""
    service, db = stateful_economy(
        [{'_id': 'single', 'coins': 2, 'total_emitted': 10000},
         {'_id': 'main', 'balance': 5}], user_coins=100)
    calls = counting_user_ops(service)
    result = await service.process_message_reward(user_id=7, apply_rewards=True)
    assert result['success'] is True
    assert result['new_coins'] == db.users.docs[7]['coins']
    assert result['messages_count'] == db.users.docs[7]['messages_count'] == 1
    # The user credit used find_one_and_update (no post-credit update_one).
    assert calls == []
    # Fixed single→main order: 'single' drains first, 'main' covers the rest.
    assert db.bank.docs['single']['coins'] == 0
    main_left = db.bank.docs['main']['balance']
    assert 0 <= main_left < 5
    assert db.users.docs[7]['coins'] == 100 + 2 + (5 - main_left)
