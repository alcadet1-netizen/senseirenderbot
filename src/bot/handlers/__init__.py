"""
🎯 Handlers package.
"""

from aiogram import Router
from src.bot.handlers.dojo import router as dojo_router
from src.bot.handlers.dojo_tasks_admin import router as dojo_tasks_admin_router
from src.bot.handlers.fly import router as fly_router

from src.bot.handlers.paid_hedgehog import router as paid_hedgehog_router
from src.bot.handlers.donate import router as donate_router
from src.bot.handlers.widgets import router as widgets_router
from src.bot.handlers.widget_check import router as widget_check_router

from src.bot.handlers.user_commands import router as user_router
from src.bot.handlers.banzai import router as banzai_router
from src.bot.handlers.callbacks import router as callbacks_router
from src.bot.handlers.admin_commands import router as admin_router
from src.bot.handlers.triggers import router as triggers_router
from src.bot.handlers.events import router as events_router
from src.bot.handlers.errors import router as errors_router
from src.bot.handlers.zov import router as zov_router
from src.bot.handlers.quiz import router as quiz_router
from src.bot.handlers.slots import router as slots_router
from src.bot.handlers.duel_commands import router as duel_router
from src.bot.handlers.fire import router as fire_router
from src.bot.handlers.trade import router as trade_router
from src.bot.handlers.digest import router as digest_router
from src.bot.handlers.referral import router as referral_router
from src.bot.handlers.broadcast import router as broadcast_router
from src.bot.handlers.boss_commands import router as boss_router
from src.bot.handlers.boss_admin import router as boss_admin_router
from src.bot.handlers.boss_editor import router as boss_editor_router
from src.bot.handlers.maintenance import router as maintenance_router
from src.bot.handlers.chat_settings import router as chat_settings_router
from src.bot.handlers.draw import router as draw_router
from src.bot.handlers.sensei_check import router as sensei_check_router
from src.bot.handlers.roulette import router as roulette_router
from src.bot.handlers.bomb import router as bomb_router
from src.bot.handlers.wave import router as wave_router
from src.bot.handlers.captcha import router as captcha_router
from src.bot.handlers.senseimafia import router as senseimafia_router


def setup_routers() -> Router:
    """Настройка и объединение всех роутеров."""
    main_router = Router(name="main")

    # Service messages about joins must not be consumed by general text routers.
    main_router.include_router(events_router)

    # Голосование «сенсей вытрезвитель» — до капчи: окно голосования
    # перехватывает только реакции на своё сообщение (ActiveSoberVoteFilter),
    # остальные реакции уходят капче, а текст команды — общим триггерам ниже.
    from src.bot.handlers.sober_vote import router as sober_vote_router
    main_router.include_router(sober_vote_router)

    # Капча: её кнопки и обновления реакций должны обрабатываться раньше
    # остальных роутеров, чтобы не зависеть от чужого фильтра по тексту.
    main_router.include_router(captcha_router)
    main_router.include_router(dojo_router)
    main_router.include_router(dojo_tasks_admin_router)
    main_router.include_router(fly_router)
    main_router.include_router(paid_hedgehog_router)
    main_router.include_router(donate_router)

    # Language choice: callbacks must not be swallowed by text routers.
    from src.bot.language_menu import router as language_menu_router
    main_router.include_router(language_menu_router)

    # Порядок важен!
    # 1. Игровые роутеры (банзай, боссы, проверка сенсея, рулетка, бомба, волна)
    #    — первыми, потому что активная игра должна перехватывать текстовые сообщения
    #    до статических триггеров пользователей. Команды (начинающиеся с /) исключаются
    #    фильтром ~F.text.startswith("/") в обработчиках игр, поэтому они всё равно
    #    дойдут до user_router.
    main_router.include_router(banzai_router)  # Banzai game handler
    main_router.include_router(boss_router)
    main_router.include_router(boss_admin_router)
    main_router.include_router(boss_editor_router)
    main_router.include_router(sensei_check_router)
    main_router.include_router(roulette_router)
    main_router.include_router(bomb_router)
    main_router.include_router(wave_router)
    main_router.include_router(senseimafia_router)  # /sm: игра в чате и её кнопки

    # 2. user_router — пользовательские команды и текстовые триггеры.
    #    Отрабатывает только если ни одна активная игра не匹配ла сообщение.
    main_router.include_router(widget_check_router)
    main_router.include_router(widgets_router)
    main_router.include_router(user_router)

    # 3. Остальные функциональные роутеры
    main_router.include_router(draw_router)
    main_router.include_router(errors_router)
    main_router.include_router(maintenance_router)
    main_router.include_router(admin_router)
    main_router.include_router(chat_settings_router)
    main_router.include_router(broadcast_router)
    main_router.include_router(fire_router)
    main_router.include_router(quiz_router)
    main_router.include_router(slots_router)
    main_router.include_router(duel_router)
    main_router.include_router(trade_router)
    main_router.include_router(digest_router)
    main_router.include_router(zov_router)
    main_router.include_router(referral_router)

    # 4. Callbacks и триггеры (низкий приоритет, отрабатывают последними)
    main_router.include_router(callbacks_router)
    main_router.include_router(triggers_router)

    return main_router


__all__ = ["setup_routers"]
