import pytest
from src.services.fly_censor import censor_fly_reply


@pytest.mark.parametrize('source,expected', [
    ('Иди на хуй!', 'Иди на х№й!'),
    ('заебал', 'з"еб%л'),
    ('не еби мозги', 'не е#и мозги'),
    ('Нахуй?', 'Нах№й?'),
    ('ХУЙ', 'Х№Й'),
    ('хуёвый', 'х№ёвый'),
    ('пиздец', 'п%здец'),
    ('блядь', 'бл*дь'),
    ('сука', 'с*ка'),
    ('Страхуй корабля у берега. Учебник стоит три рубля.',
     'Страхуй корабля у берега. Учебник стоит три рубля.'),
    ('Сенсей всё видит 🥋', 'Сенсей всё видит 🥋'),
])
def test_fly_profanity_mask(source, expected):
    assert censor_fly_reply(source) == expected
    assert censor_fly_reply(expected) == expected



@pytest.mark.parametrize('source', [
    'Иди на хуй!', 'Нахуй?', 'заебал', 'пиздец', 'сука',
    'Fuck you', 'What the shit', 'bitch please', 'мать твою, сука',
])
def test_prepare_drops_profanity(source):
    from src.services.fly_censor import prepare_fly_reply
    assert prepare_fly_reply(source) is None


@pytest.mark.parametrize('source', [
    'Сенсей всё видит 🥋',
    'Страхуй корабля у берега. Учебник стоит три рубля.',
    'Хороший вопрос — вот мысль: держи.',
])
def test_prepare_keeps_clean_text(source):
    from src.services.fly_censor import prepare_fly_reply
    assert prepare_fly_reply(source) == source
