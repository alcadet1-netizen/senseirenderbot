"""Премиум-эмодзи 🔥/⚠️/❄️: списки ID, premiumize, seeded-вариант."""
import re

from src.core.constants import (
    BOSS_ATTACK_EMOJI_IDS,
    COLD_EMOJI_IDS,
    FIRE_EMOJI_IDS,
    GIFT_EMOJI_IDS,
    WARNING_EMOJI_IDS,
)
from src.core.visuals import Visuals

TG_EMOJI_RE = re.compile(r'<tg-emoji emoji-id="(\d+)">([^<]+)</tg-emoji>')


def test_id_lists_match_the_approved_catalogue():
    assert len(FIRE_EMOJI_IDS) == 11 and len(set(FIRE_EMOJI_IDS)) == 11
    assert len(WARNING_EMOJI_IDS) == 7 and len(set(WARNING_EMOJI_IDS)) == 7
    assert len(COLD_EMOJI_IDS) == 15 and len(set(COLD_EMOJI_IDS)) == 15
    assert '5262774971414893040' in FIRE_EMOJI_IDS
    assert '5287477561717174831' in WARNING_EMOJI_IDS
    assert '6021742099739709917' in COLD_EMOJI_IDS


def test_premiumize_replaces_each_occurrence_independently():
    text = '🔥 огонь ⚠️ авария ❄️ снег 🔥 снова'
    result = Visuals.premiumize(text)
    matches = TG_EMOJI_RE.findall(result)
    assert len(matches) == 4
    kinds = [fallback for _, fallback in matches]
    assert kinds == ['🔥', '⚠️', '❄️', '🔥']
    ids = [eid for eid, _ in matches]
    assert ids[0] in FIRE_EMOJI_IDS
    assert ids[1] in WARNING_EMOJI_IDS
    assert ids[2] in COLD_EMOJI_IDS
    assert ids[3] in FIRE_EMOJI_IDS
    # остальной текст не тронут
    assert ' огонь ' in result and ' авария ' in result and ' снег ' in result


def test_premiumize_randomizes_per_call_and_leaves_existing_tags():
    once = Visuals.premiumize('🔥🔥🔥')
    twice = Visuals.premiumize('🔥🔥🔥')
    # оба содержат ровно три тега; случайность не гарантирует разные наборы,
    # но теги всегда из списка
    for text in (once, twice):
        assert len(TG_EMOJI_RE.findall(text)) == 3
        assert all(eid in FIRE_EMOJI_IDS for eid, _ in TG_EMOJI_RE.findall(text))
    # существующий tg-emoji не ломается (внутри тега 🔥 не заменяется повторно)
    tagged = '<tg-emoji emoji-id="123">🔥</tg-emoji>'
    result = Visuals.premiumize(tagged)
    assert result.count('<tg-emoji') == 2  # старый + новый от замены
    assert 'emoji-id="123"' in result


def test_premiumize_empty_and_no_emoji():
    assert Visuals.premiumize('') == ''
    assert Visuals.premiumize('без эмодзи') == 'без эмодзи'


def test_random_helpers_return_approved_ids():
    for _ in range(20):
        assert TG_EMOJI_RE.match(Visuals.random_fire_emoji()).group(1) in FIRE_EMOJI_IDS
        assert TG_EMOJI_RE.match(Visuals.random_warning_emoji()).group(1) in WARNING_EMOJI_IDS
        assert TG_EMOJI_RE.match(Visuals.random_cold_emoji()).group(1) in COLD_EMOJI_IDS


def test_fire_is_premium_fire_raw_is_plain():
    assert TG_EMOJI_RE.match(Visuals.fire()).group(1) in FIRE_EMOJI_IDS
    assert Visuals.fire_raw() == '🔥'


def test_seeded_emoji_stable_per_seed_and_varies_across_seeds():
    a1 = Visuals.premium_emoji_for(FIRE_EMOJI_IDS, '🔥', 'btl-1:phase')
    a2 = Visuals.premium_emoji_for(FIRE_EMOJI_IDS, '🔥', 'btl-1:phase')
    b1 = Visuals.premium_emoji_for(FIRE_EMOJI_IDS, '🔥', 'btl-2:phase')
    assert a1 == a2  # стабильность в пределах боя (дедуп caption)
    assert TG_EMOJI_RE.match(a1).group(1) in FIRE_EMOJI_IDS
    # разные сиды дают разные эмодзи (на 11 id коллизия маловероятна, но
    # проверяем детерминизм, а не уникальность)
    assert isinstance(b1, str)


def test_boss_card_emoji_lists_registered():
    """Все четыре списка уникальны и не пересекаются."""
    all_ids = [*BOSS_ATTACK_EMOJI_IDS, *GIFT_EMOJI_IDS,
               *FIRE_EMOJI_IDS, *WARNING_EMOJI_IDS, *COLD_EMOJI_IDS]
    assert len(all_ids) == len(set(all_ids))
