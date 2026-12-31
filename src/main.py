"""
🚀 Точка входа SENSEI ULTIMATE 2.1.
"""

import asyncio
import logging
import os
import sys

from aiohttp import web
from aiogram import Bot, Dispatcher
from aiogram.types import BotCommand
from src.bot.handlers.donate import DonationPaymentMiddleware

from src.bot import create_bot, create_dispatcher
from src.bot.handlers import setup_routers
from src.bot.native_widgets import HedgehogWidgetMiddleware
from src.bot.middlewares import (
    DatabaseMiddleware,
    ThrottlingMiddleware,
    LoggingMiddleware,
    MaintenanceMiddleware,
    UserActivityMiddleware,
    ModerationMiddleware,
    ChatActivityMiddleware,
    SubscriptionMiddleware,
)
from src.bot.middlewares.digest import DigestMiddleware
from src.bot.middlewares.cleanup import CommandCleanupMiddleware
from src.web.dojo_app import setup_dojo
from src.web.hedgehog_app import setup_hedgehog
from src.web.daily_pet_app import setup_daily_pet
from src.core.config import settings
from src.core.container import Container
from src.core.logger import setup_logging
from src.core.visuals import Visuals
from src.infra.mongo.client import MongoClient


# Настройка логирования
setup_logging()
logger = logging.getLogger(__name__)


async def setup_bot_commands(bot: Bot) -> None:
    """Установка команд бота."""
    commands = [
        BotCommand(command="senseifly", description="Лаборатория внимания Сенсея"),
        BotCommand(command="donate", description="❤️ Поддержать проект"),
        BotCommand(command="paysupport", description="Поддержка по вопросам оплаты"),
        BotCommand(command="senseihelp", description="📋 Помощь"),
        BotCommand(command="senseiwidget", description="🧩 Карточки профиля и рейтинга"),
        BotCommand(command="mysensei", description="👤 Мой профиль"),
        BotCommand(command="balance", description="💰 Баланс (общий с майнером)"),
        BotCommand(command="dojo", description="⛏ Майнер SenseiCoin"),
        BotCommand(command="senseitop", description="🏆 Топ игроков"),
        BotCommand(command="senseidaily", description="🎁 Ежедневный бонус"),
        BotCommand(command="senseiobmen", description="💱 Обмен валют"),
        BotCommand(command="senseiviktorina", description="🎮 Викторина"),
        BotCommand(command="sm",
                   description="🥷 Сенсей Мафия / Sensei Mafia"),
    ]
    await bot.set_my_commands(commands)
    # Кнопка MINE (меню-миниапп из BotFather) ведёт на старый адрес после
    # переездов на другой Render и показывает мёртвую страницу. Показываем
    # вместо неё список команд (как в Expertbot); само додзё остаётся
    # доступно через /dojo. Когда в BotFather будет прописан живой адрес,
    # этот вызов можно убрать — кнопка MINE вернётся уже с новым адресом.
    try:
        await bot.set_chat_menu_button(menu_button=MenuButtonCommands())
    except Exception:
        logger.warning('Не удалось сменить кнопку меню на список команд', exc_info=True)


async def on_startup(bot: Bot, container: Container) -> None:
    """Действия при запуске."""
    logger.info(" SENSEI ULTIMATE 2.1 starting...")

    # Подключаемся к MongoDB
    await container.mongo_client.connect()
    logger.info("✅ MongoDB connected")

    from src.infra.mongo.financial_collections import (
        ensure_financial_indexes, ensure_leaderboard_indexes, prepare_financial_collections)
    failures = await prepare_financial_collections(container.mongo_client.database)
    if failures:
        logger.error('Financial collection preparation incomplete: %s; first-use transactions may fail',
                     ', '.join(failures))
    else:
        logger.info('Financial collection namespaces ready')
    index_failures = await ensure_financial_indexes(container.mongo_client.database)
    if index_failures:
        logger.error('Financial index creation incomplete: %s; duplicate-profile guard degraded',
                     ', '.join(index_failures))
    else:
        logger.info('Financial hot-path indexes ready')
    leaderboard_failures = await ensure_leaderboard_indexes(container.mongo_client.database)
    if leaderboard_failures:
        logger.error('Leaderboard index creation incomplete: %s; /senseitop falls back to collection scans',
                     ', '.join(leaderboard_failures))
    else:
        logger.info('Leaderboard indexes ready')

    await container.hedgehog_service.ensure_indexes()
    await container.duel_service.start_recovery()

    # Reconcile the one global emission counter before any coins can be minted.
    await container.emission_service.bootstrap()

    # Заполняем достижения
    count = await container.achievement_service.seed_achievements()
    if count > 0:
        logger.info(f"✅ Seeded {count} achievements")

    # Загружаем настройку визуала из MongoDB
    try:
        doc = await container.mongo_client.database.settings.find_one({"_id": "visual_style"})
        if doc and "value" in doc:
            Visuals.STYLE = doc["value"]
            logger.info(f"✅ Loaded visual style from DB: {Visuals.STYLE}")
        else:
            Visuals.STYLE = "classic"
            logger.info("✅ Visual style set to default: classic")
    except Exception as e:
        logger.warning(f"Failed to load visual style from DB, using default: {e}")
        Visuals.STYLE = "classic"

    await container.moderation_service.ensure_mute_index()

    # Запускаем мониторинг активности чатов
    await container.chat_activity_service.start_monitoring(bot)
    logger.info("✅ Chat activity monitoring started")

    # Восстанавливаем активные игры БАНЗАЙ
    restored = await container.banzai_service.restore_workers(bot)
    if restored > 0:
        logger.info(f"✅ Restored {restored} Banzai workers")

    # Восстанавливаем активные партии «Сенсей Мафия» из Mongo-снимков
    # (Render free засыпает и перезапускается — игра не должна теряться).
    try:
        sm_restored = await container.senseimafia_service.restore(bot)
        if sm_restored > 0:
            logger.info(f"✅ Restored {sm_restored} SenseiMafia games")
    except Exception:
        logger.warning("SenseiMafia restore failed", exc_info=True)

    await container.comment_campaign_service.start(bot)
    from src.services.boss_runtime import start_boss_monitor
    await start_boss_monitor(bot, container)

    # Устанавливаем команды
    await setup_bot_commands(bot)
    logger.info("✅ Bot commands set")

    logger.info("🚀 Bot started successfully!")


async def on_shutdown(bot: Bot, container: Container | None = None) -> None:
    """Действия при остановке."""
    logger.info(" Shutting down...")

    try:
        if container:
            try:
                try:
                    from src.services.boss_runtime import stop_boss_monitor
                    await stop_boss_monitor(container)
                finally:
                    campaigns = getattr(container, '_comment_campaign_service', None)
                    if campaigns is not None:
                        await campaigns.stop()
            finally:
                # Cleanup must also run when startup failed before polling, or
                # when another service fails to stop.
                try:
                    await container.duel_service.shutdown()
                    logger.info("✅ Active duels refunded")
                finally:
                    try:
                        # Best effort: сбой одной игры не должен затереть
                        # исходную ошибку остановки или закрытие Mongo.
                        senseimafia = getattr(container, 'senseimafia_service',
                                              None)
                        if senseimafia is not None:
                            await senseimafia.shutdown()
                    except Exception:
                        logger.warning("SenseiMafia shutdown failed",
                                       exc_info=True)
                    finally:
                        await container.mongo_client.close()
                        logger.info("✅ MongoDB disconnected")
    finally:
        # start_polling normally owns this, but was never entered on a failed
        # startup. aiogram's session close is safe after an earlier close too.
        await bot.session.close()
    logger.info("👋 Goodbye!")


import time


async def run_with_widget_startup(polling, start_widgets):
    """Polling owns the process lifetime; the widget transport is optional.

    Native widgets are cosmetic. A failed MTProto bootstrap (cold free-tier
    instance, minutes-long rebuild with no persistent cache, credentials)
    must never kill the game: the failure is logged, the transport stays
    unset and every handler falls back to Bot API. The next instance restart
    retries the bootstrap. Polling failures still propagate and cancel the
    widget task.
    """
    polling_task = asyncio.create_task(polling())
    widgets_task = asyncio.create_task(start_widgets())

    def _report_widget_failure(task):
        try:
            task.result()
        except asyncio.CancelledError:
            pass
        except Exception:
            logger.warning(
                'Native widget transport unavailable; running without widgets '
                '(Bot API fallback). Bootstrap retries on the next restart.',
                exc_info=True)

    widgets_task.add_done_callback(_report_widget_failure)
    try:
        await polling_task
    finally:
        for task in (polling_task, widgets_task):
            if not task.done():
                task.cancel()
        await asyncio.gather(polling_task, widgets_task, return_exceptions=True)

async def drain_polling_updates(dispatcher, *, timeout=25.0, cancel_timeout=3.0):
    """Finish in-flight updates while MongoDB and the Bot API session are alive.

    aiogram versions do not all wait for update tasks by default. After the
    grace period, cancel and join them before closing shared resources where
    possible. A hard process kill can still interrupt any outstanding operation.
    """
    tasks = set(getattr(dispatcher, '_handle_update_tasks', ()))
    tasks = {task for task in tasks if not task.done()}
    if not tasks:
        return
    logger.info('Waiting for %s in-flight Telegram updates', len(tasks))
    _, pending = await asyncio.wait(tasks, timeout=timeout)
    if pending:
        logger.warning('Cancelling %s updates after shutdown grace period', len(pending))
        for task in pending:
            task.cancel()
        _, pending = await asyncio.wait(pending, timeout=cancel_timeout)
        if pending:
            logger.error('%s update tasks did not stop before resource shutdown', len(pending))


async def main() -> None:
    """Главная функция."""
    # SIGTERM (docker stop, platform restart) must drain in-flight updates
    # and release resources exactly like Ctrl+C does: cancel the main task
    # so every finally-block in main() runs before the process exits.
    import signal
    from contextlib import suppress as _suppress
    loop = asyncio.get_running_loop()
    _main_task = asyncio.current_task()

    def _request_graceful_shutdown() -> None:
        logger.info('Shutdown signal received: draining updates and stopping...')
        if _main_task is not None:
            _main_task.cancel()

    for _sig in (signal.SIGINT, signal.SIGTERM):
        with _suppress(NotImplementedError, RuntimeError):
            loop.add_signal_handler(_sig, _request_graceful_shutdown)

    # Создаём бота и диспетчер
    bot = create_bot()

    # Создаём MongoDB клиент
    mongo_client = MongoClient()
    # Подключаемся к MongoDB
    await mongo_client.connect()
    logger.info("✅ MongoDB connected")

    # Создаём контейнер
    container = Container(
        settings=settings,
        mongo_client=mongo_client,
    )
    # Set start time for uptime calculation
    container.start_time = time.time()
    # Attach container to bot for access in handlers
    bot.container = container
    container.bot = bot
    # Workflow data reaches inline_query and chosen_inline_result as well as messages.
    dp = create_dispatcher(container)

    # Resolve the public username to its Telegram ID before any background work.
    from src.bot.chat_scope import resolve_game_chat, GameChatScopeMiddleware
    await resolve_game_chat(bot, settings)

    # Start web server for health checks
    app = web.Application(client_max_size=16 * 1024)
    setup_dojo(app, container)
    setup_hedgehog(app, container)
    setup_daily_pet(app, container)
    app.router.add_get('/', lambda request: web.Response(text="OK"))
    app.router.add_get('/health', lambda request: web.Response(text="OK"))
    async def campaign_health(request):
        snapshot = container.comment_campaign_service.health_snapshot()
        status = 503 if snapshot['enabled'] and not snapshot['ready'] else 200
        return web.json_response(snapshot, status=status)
    app.router.add_get('/health/campaigns', campaign_health)

    from src.core.stage_metrics import stage_metrics
    async def stages_health(request):
        return web.json_response(stage_metrics.snapshot())
    app.router.add_get('/health/stages', stages_health)

    async def mongo_health(request):
        try:
            await container.mongo_client.measure_ping()
        except Exception as exc:
            return web.json_response({'ok': False, 'error': type(exc).__name__}, status=503)
        return web.json_response({'ok': True,
                                  'ping': container.mongo_client.ping_stats(),
                                  'max_pool_size': settings.mongo_max_pool_size})
    app.router.add_get('/health/mongo', mongo_health)

    async def storage_health(request):
        return web.json_response(await container.data_hygiene.storage_report())
    app.router.add_get('/health/storage', storage_health)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, '0.0.0.0', int(os.environ.get('PORT', '10000')))
    await site.start()

    from src.bot.middlewares.group_admin import GroupAdminMiddleware
    # Receipts must reconcile even if the bot lost group privileges.
    dp.update.outer_middleware(DonationPaymentMiddleware(container))
    dp.update.outer_middleware(GameChatScopeMiddleware(container))
    from src.bot.middlewares.join_events import JoinDiagnosticsMiddleware, JoinServiceMessageMiddleware
    dp.update.outer_middleware(JoinDiagnosticsMiddleware())
    dp.update.outer_middleware(GroupAdminMiddleware())
    dp.update.outer_middleware(ModerationMiddleware(container))
    dp.update.outer_middleware(JoinServiceMessageMiddleware(container))
    from src.bot.middlewares.removed_music import RemovedMusicMiddleware
    dp.update.outer_middleware(RemovedMusicMiddleware())

    # Future Bot API widget queries are extras until aiogram types catch up.
    dp.update.outer_middleware(HedgehogWidgetMiddleware(container))

    # Регистрируем middleware для сообщений
    # Капча стоит до всех прочих обработчиков сообщений: непроверенный
    # игрок не должен дойти ни до одной команды в личке.
    from src.bot.middlewares.captcha_gate import CaptchaGateMiddleware
    dp.message.outer_middleware(CaptchaGateMiddleware(container))

    dp.message.middleware(LoggingMiddleware())
    dp.message.middleware(MaintenanceMiddleware())
    dp.message.middleware(DatabaseMiddleware(container))
    dp.message.outer_middleware(DatabaseMiddleware(container))
    dp.message.middleware(SubscriptionMiddleware())
    dp.message.middleware(ThrottlingMiddleware(container.throttle_service))  # Fixed: pass throttle service
    dp.message.middleware(UserActivityMiddleware(container))
    dp.message.middleware(ChatActivityMiddleware())
    dp.message.middleware(DigestMiddleware(container))
    from src.bot.middlewares.popugai import PopugaiMiddleware
    dp.message.middleware(PopugaiMiddleware(container))
    dp.message.middleware(CommandCleanupMiddleware())
    from src.bot.handlers.fly import FlyReactionMiddleware
    dp.message.middleware(FlyReactionMiddleware(container))

    # Регистрируем middleware для callback
    dp.callback_query.middleware(LoggingMiddleware())
    dp.callback_query.middleware(MaintenanceMiddleware())
    dp.callback_query.middleware(DatabaseMiddleware(container))
    dp.callback_query.outer_middleware(DatabaseMiddleware(container))

    # Регистрируем middleware для chat_member
    dp.chat_member.middleware(DatabaseMiddleware(container))

    # Обновления реакций нужны капче в личке: без контейнера хендлер не
    # найдёт сервис и молча ничего не сделает.
    dp.message_reaction.middleware(DatabaseMiddleware(container))

    # Подключаем роутеры
    main_router = setup_routers()
    dp.include_router(main_router)

    # Startup failures must also close the health server and DB resources.
    auto_task = None
    join_watch_task = None
    emission_watch_task = None
    rooms_cleanup_task = None
    backup_task = None
    hygiene_task = None
    try:
        await on_startup(bot, container)
        await container.dojo_miner_service.ensure_indexes()
        auto_task = asyncio.create_task(container.dojo_miner_service.auto_loop())
        if settings.emission_watch_enabled:
            from src.services.emission_watch import EmissionWatch
            watch = EmissionWatch(container.mongo_client.database, bot, settings.admin_ids)
            emission_watch_task = asyncio.create_task(watch.run(), name='emission-watch')
        await container.popugai_service.ensure_indexes()
        await container.throttle_service.ensure_indexes()
        await container.referral_service.ensure_indexes()
        await container.dojo_rooms.ensure_indexes()
        rooms_cleanup_task = asyncio.create_task(
            container.dojo_rooms.cleanup_loop(), name='dojo-rooms-cleanup')
        backup_task = asyncio.create_task(
            container.backup_service.run_daily(), name='economy-backups')
        hygiene_task = asyncio.create_task(
            container.data_hygiene.run_daily(), name='data-hygiene')
        from src.services.fly_service import FlyService
        await FlyService(container).ensure_indexes()
        from src.services.join_request_watch import JoinRequestWatch
        join_watch = JoinRequestWatch(container, bot)
        await join_watch.ensure_indexes()
        container._join_request_watch = join_watch
        join_watch_task = asyncio.create_task(join_watch.run())
        from src.bot.campaign_polling import install_campaign_admission
        install_campaign_admission(dp, container.comment_campaign_service, join_watch,
                                   game_chat_id=settings.main_chat_id)

        async def polling():
            logger.info("🔄 Starting polling...")
            # Financial pre-checkout is handled by update middleware, so router
            # introspection does not discover it. Telegram must still deliver it.
            logger.info("Join notifications enabled: polling subscribes to message and chat_member")
            try:
                await dp.start_polling(
                    bot,
                    # message_reaction нужен капче: без него Telegram не
                    # присылает обновления реакций вообще.
                    allowed_updates=list(dict.fromkeys([*dp.resolve_used_update_types(), "channel_post", "message", "chat_member", "chat_join_request", "pre_checkout_query", "message_reaction", "widget_query", "shared_widget_query"])),
                    # Keep the session open until in-flight handlers have drained.
                    close_bot_session=False,
                )
            finally:
                await drain_polling_updates(dp)

        if settings.native_widget_transport == 'mtproto':
            async def start_widgets():
                from src.infra.mtproto.widgets import MtprotoWidgets
                container.native_widget_transport = await MtprotoWidgets.start(container, bot.id)
            await run_with_widget_startup(polling, start_widgets)
        else:
            await polling()
    finally:
        if emission_watch_task is not None:
            emission_watch_task.cancel()
            await asyncio.gather(emission_watch_task, return_exceptions=True)
        if join_watch_task is not None:
            join_watch_task.cancel()
            await asyncio.gather(join_watch_task, return_exceptions=True)
        if auto_task is not None:
            auto_task.cancel()
            try:
                await auto_task
            except asyncio.CancelledError:
                pass
        if rooms_cleanup_task is not None:
            rooms_cleanup_task.cancel()
            await asyncio.gather(rooms_cleanup_task, return_exceptions=True)
        if backup_task is not None:
            backup_task.cancel()
            await asyncio.gather(backup_task, return_exceptions=True)
        if hygiene_task is not None:
            hygiene_task.cancel()
            await asyncio.gather(hygiene_task, return_exceptions=True)
        try:
            if container.native_widget_transport is not None:
                await container.native_widget_transport.close()
        finally:
            try:
                await runner.cleanup()
            finally:
                await on_shutdown(bot, container)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, asyncio.CancelledError):
        logger.info("Bot stopped by user")
