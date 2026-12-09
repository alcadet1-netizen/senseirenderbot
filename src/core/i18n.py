"""User-facing language registry: RU base with EN opt-in.

A user's language lives in the profile (``users.language``), chosen after the
captcha or via the profile button. Only bot *chrome* (system notifications,
hints, menus) is localized here; community content (memes, phrases, boss
titles) stays RU until content is translated.
"""
from typing import Dict, Optional

LANGS = ('ru', 'en')
DEFAULT_LANG = 'ru'

RU = '🇷🇺 Русский'
EN = '🇬🇧 English'

STRINGS: Dict[str, Dict[str, str]] = {
    # --- language selection UI ------------------------------------------------
    'lang.offer': {
        'ru': 'Выбери язык: / Choose your language:',
        'en': 'Choose your language: / Выбери язык:',
    },
    'lang.set_ok': {
        'ru': '✅ Язык установлен: Русский',
        'en': '✅ Language set: English',
    },
    'lang.set_other': {
        'ru': '✅ Language set: English',
        'en': '✅ Язык установлен: Русский',
    },
    # --- onboarding hints (C1) -------------------------------------------------
    'hint.dojo': {
        'ru': '⛏ <b>Попробуй /dojo</b> — майнинг SenseiCoin прямо в Telegram. Кружи орбиту — капает энергия и монеты!',
        'en': '⛏ <b>Try /dojo</b> — mine SenseiCoin right in Telegram. Circle the orb to earn energy and coins!',
    },
    'hint.daily': {
        'ru': '🦔 <b>/senseidaily</b> — ежедневная награда с ежом. Серия дней даёт больше!',
        'en': '🦔 <b>/senseidaily</b> — your daily hedgehog reward. Streaks pay more!',
    },
    'hint.help': {
        'ru': '📋 <b>/senseihelp</b> — все возможности Сенсея: катаны, дуэли, боссы, лотереи.',
        'en': '📋 <b>/senseihelp</b> — everything Sensei offers: katanas, duels, bosses, lotteries.',
    },
    # --- notification chrome (EN notifications for EN users) -------------------
    'level_up': {
        'ru': '🎉 <b>УРОВЕНЬ {level}!</b>',
        'en': '🎉 <b>LEVEL {level}!</b>',
    },
    'level_up.name': {
        'ru': 'Новое звание: <b>{name}</b>',
        'en': 'New rank: <b>{name}</b>',
    },
    'ticket.title': {
        'ru': '🎫 Новый билет!',
        'en': '🎫 New ticket!',
    },
    'ticket.code': {
        'ru': 'Код',
        'en': 'Code',
    },
    'achievement.unlock': {
        'ru': '🏆 ДОСТИЖЕНИЕ',
        'en': '🏆 ACHIEVEMENT',
    },
    'starter.title': {
        'ru': 'СТАРТОВЫЙ НАБОР',
        'en': '🥷 <b>STARTER KIT</b>\n\n{mention}, welcome!\n\n🎁 +{coins} SenseiCoin\n⚔️ Katana · 10 cm\n✨ Level 1\n\nType /dojo to start mining, /senseidaily for your daily reward.',
    },
    'wave.bonus': {
        'ru': '🌊 Волновой бонус!',
        'en': '🌊 Wave bonus!',
    },
}


def normalize(lang: Optional[str]) -> str:
    """Map any stored/derived language to a supported one."""
    return lang if lang in LANGS else DEFAULT_LANG


def tr(lang: Optional[str], key: str, **kwargs) -> str:
    """Format one localized string; missing params render verbatim braces."""
    language = normalize(lang)
    template = STRINGS[key][language]
    if kwargs:
        try:
            return template.format(**kwargs)
        except (KeyError, IndexError, ValueError):
            return template
    return template
