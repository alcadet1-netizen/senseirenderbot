"""Language selection: offered after captcha, reachable from the profile.

The menu is one shared component — captcha grants access and immediately asks
RU/EN; /mysensei keeps a 🌐 button for switching later. The choice is stored
in the profile (``users.language``) and drives localized bot notifications.
"""
import logging
from typing import Optional

from aiogram import Router, F
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from src.core.i18n import EN, RU, tr
from src.core.container import Container

logger = logging.getLogger(__name__)

router = Router(name='language_menu')

CALLBACK_PREFIX = 'lang:set:'


def language_keyboard(current: Optional[str] = None) -> InlineKeyboardMarkup:
    """Two big buttons; the active language is marked, the other offers a switch."""
    rows = [
        [InlineKeyboardButton(text=RU + (' ✅' if current == 'ru' else ''),
                              callback_data=CALLBACK_PREFIX + 'ru')],
        [InlineKeyboardButton(text=EN + (' ✅' if current == 'en' else ''),
                              callback_data=CALLBACK_PREFIX + 'en')],
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def offer_language_selection(bot, chat_id: int, container: Container,
                                   user_id: int) -> bool:
    """Ask the language once: only when the profile has no choice stored."""
    profile = await container.user_service.get_profile(user_id)
    if profile is not None and profile.get('language'):
        return False  # already chosen; the profile button handles switching
    await bot.send_message(chat_id, tr(None, 'lang.offer'),
                           reply_markup=language_keyboard(None), parse_mode=None)
    return True


@router.callback_query(F.data.startswith(CALLBACK_PREFIX))
async def choose_language(cb: CallbackQuery, container: Container) -> None:
    lang = (cb.data or '')[len(CALLBACK_PREFIX):]
    if lang not in ('ru', 'en') or cb.from_user is None:
        await cb.answer()
        return
    user_id = cb.from_user.id
    await container.user_service.get_or_create(
        user_id=user_id, username=cb.from_user.username,
        first_name=cb.from_user.first_name or '')
    await container.user_service.set_language(user_id, lang)
    # Confirm in the language just chosen (and its counterpart keeps RU users oriented).
    await cb.message.edit_text(tr(lang, 'lang.set_ok'), parse_mode=None)
    await cb.answer(tr(lang, 'lang.set_other') if lang == 'en' else tr('ru', 'lang.set_ok'))
    logger.info('Language set user=%s lang=%s', user_id, lang)

@router.callback_query(F.data == 'lang:menu')
async def show_language_menu(cb: CallbackQuery, container: Container) -> None:
    """Open the switcher from the profile button."""
    profile = await container.user_service.get_profile(cb.from_user.id)
    current = profile.get('language') if profile else None
    await cb.message.answer(tr(current, 'lang.offer'),
                            reply_markup=language_keyboard(current), parse_mode=None)
    await cb.answer()
