"""
🏗🏗 DI-контейнер приложения.
"""

from dataclasses import dataclass, field
from typing import Optional

from src.infra.mongo.client import MongoClient
from src.core.config import Settings


@dataclass
class Container:
    """DI-контейнер для сервисов."""

    settings: Settings
    mongo_client: MongoClient
    start_time: float = field(default_factory=lambda: 0.0)
    bot: Optional[object] = field(default=None, init=False, repr=False)
    native_widget_transport: Optional[object] = field(default=None, init=False, repr=False)
    _redis: Optional[object] = field(default=None, init=False, repr=False)
    _sensei_check_service: Optional["SenseiCheckService"] = field(default=None, init=False, repr=False)

    _user_service: Optional["UserService"] = field(default=None, init=False, repr=False)
    _economy_service: Optional["EconomyService"] = field(default=None, init=False, repr=False)
    _daily_service: Optional["DailyService"] = field(default=None, init=False, repr=False)
    _dojo_task_service: Optional["DojoTaskService"] = field(default=None, init=False, repr=False)
    _dojo_upgrade_service: Optional["DojoUpgradeService"] = field(default=None, init=False, repr=False)
    _dojo_miner_service: Optional["DojoMinerService"] = field(default=None, init=False, repr=False)
    _burn_service: Optional["BurnService"] = field(default=None, init=False, repr=False)
    _backup_service: Optional["BackupService"] = field(default=None, init=False, repr=False)
    _data_hygiene: Optional["DataHygieneService"] = field(default=None, init=False, repr=False)
    _exchange_service: Optional["ExchangeService"] = field(default=None, init=False, repr=False)
    _achievement_service: Optional["AchievementService"] = field(default=None, init=False, repr=False)
    _level_service: Optional["LevelService"] = field(default=None, init=False, repr=False)
    _lottery_service: Optional["LotteryService"] = field(default=None, init=False, repr=False)
    _moderation_service: Optional["ModerationService"] = field(default=None, init=False, repr=False)
    _broadcast_service: Optional["BroadcastService"] = field(default=None, init=False, repr=False)
    _crypto_service: Optional["CryptoService"] = field(default=None, init=False, repr=False)
    _stats_service: Optional["StatsService"] = field(default=None, init=False, repr=False)
    _emission_service: Optional["EmissionService"] = field(default=None, init=False, repr=False)
    _quiz_service: Optional["QuizService"] = field(default=None, init=False, repr=False)
    _trade_service: Optional["TradeService"] = field(default=None, init=False, repr=False)
    _slots_service: Optional["SlotsService"] = field(default=None, init=False, repr=False)
    _duel_service: Optional["DuelService"] = field(default=None, init=False, repr=False)
    _digest_service: Optional["DigestService"] = field(default=None, init=False, repr=False)
    _referral_service: Optional["ReferralService"] = field(default=None, init=False, repr=False)
    _message_cleanup_service: Optional["MessageCleanupService"] = field(default=None, init=False, repr=False)
    _chat_activity_service: Optional["ChatActivityService"] = field(default=None, init=False, repr=False)
    _throttle_service: Optional["ThrottleService"] = field(default=None, init=False, repr=False)
    _popugai_service: Optional["PopugaiService"] = field(default=None, init=False, repr=False)
    _boss_service: Optional["BossService"] = field(default=None, init=False, repr=False)
    _banzai_service: Optional["BanzaiService"] = field(default=None, init=False, repr=False)
    _xrocket_service: Optional["XRocketService"] = field(default=None, init=False, repr=False)
    _chat_settings_service: Optional["ChatSettingsService"] = field(default=None, init=False, repr=False)
    _captcha_service: Optional["CaptchaService"] = field(default=None, init=False, repr=False)
    _hedgehog_gridfs: Optional["HedgehogGridFS"] = field(default=None, init=False, repr=False)
    _senseimafia_service: Optional["SenseiMafiaService"] = field(default=None, init=False, repr=False)

    @property
    def senseimafia_service(self):
        """Игра «Синкей-мафия»: лениво, как остальные сервисы."""
        if self._senseimafia_service is None:
            from src.services.senseimafia_service import (
                SenseiMafiaService,
                Timings,
            )
            s = self.settings
            timings = Timings(
                join=s.senseimafia_join_seconds,
                night=s.senseimafia_night_seconds,
                discuss=s.senseimafia_discuss_seconds,
                monk=s.senseimafia_monk_seconds,
                vote=s.senseimafia_vote_seconds,
                veto=s.senseimafia_veto_seconds,
                last_words=s.senseimafia_last_words_seconds,
            )
            self._senseimafia_service = SenseiMafiaService(
                self.mongo_client, timings=timings)
        return self._senseimafia_service

    @property
    def captcha_service(self):
        """Капча на входе в личку. Создаётся лениво, как остальные сервисы."""
        if self._captcha_service is None:
            from src.services.captcha_service import CaptchaService
            self._captcha_service = CaptchaService(self.mongo_client)
        return self._captcha_service

    @property
    def comment_campaign_service(self):
        if getattr(self, '_comment_campaign_service', None) is None:
            from src.services.comment_campaign_service import CommentCampaignService
            self._comment_campaign_service = CommentCampaignService(self)
        return self._comment_campaign_service

    @property
    def paid_hedgehog_service(self):
        if getattr(self, '_paid_hedgehog_service', None) is None:
            from src.services.paid_hedgehog_service import PaidHedgehogService
            self._paid_hedgehog_service = PaidHedgehogService(self.mongo_client, self.hedgehog_gridfs)
        return self._paid_hedgehog_service

    @property
    def daily_pet_service(self):
        if getattr(self, '_daily_pet_service', None) is None:
            from src.services.daily_pet_service import DailyPetService
            self._daily_pet_service = DailyPetService(self.mongo_client, self.daily_service, self.hedgehog_gridfs)
        return self._daily_pet_service

    @property
    def dojo_task_service(self):
        if self._dojo_task_service is None:
            from src.services.dojo_task_service import DojoTaskService
            self._dojo_task_service = DojoTaskService(self)
        return self._dojo_task_service

    @property
    def dojo_upgrade_service(self):
        if self._dojo_upgrade_service is None:
            from src.services.dojo_upgrade_service import DojoUpgradeService
            self._dojo_upgrade_service = DojoUpgradeService(self)
        return self._dojo_upgrade_service

    @property
    def dojo_miner_service(self):
        if self._dojo_miner_service is None:
            from src.services.dojo_miner_service import DojoMinerService
            self._dojo_miner_service = DojoMinerService(
                self.mongo_client, self.economy_service, self.dojo_task_service)
        return self._dojo_miner_service

    @property
    def burn_service(self):
        if self._burn_service is None:
            from src.services.burn_service import BurnService
            self._burn_service = BurnService(self.mongo_client)
        return self._burn_service

    @property
    def backup_service(self):
        if self._backup_service is None:
            from src.services.backup_service import BackupService
            self._backup_service = BackupService(self.mongo_client, self.settings)
        return self._backup_service

    @property
    def data_hygiene(self):
        if self._data_hygiene is None:
            from src.services.data_hygiene import DataHygieneService
            self._data_hygiene = DataHygieneService(self.mongo_client)
        return self._data_hygiene

    @property
    def hedgehog_service(self):
        if getattr(self, '_hedgehog_service', None) is None:
            from src.services.hedgehog_service import HedgehogService
            self._hedgehog_service = HedgehogService(self.mongo_client, self.daily_service)
        return self._hedgehog_service

    @property
    def boss_service(self):
        if self._boss_service is None:
            from src.services.boss_service import BossService
            self._boss_service = BossService(self.mongo_client)
        return self._boss_service

    @property
    def xrocket_service(self):
        if self._xrocket_service is None:
            from src.services.xrocket_service import XRocketService
            self._xrocket_service = XRocketService(self.settings.xrocket_pay_token)
        return self._xrocket_service

    @property
    def banzai_service(self):
        if self._banzai_service is None:
            from src.services.banzai_service import BanzaiService
            self._banzai_service = BanzaiService(
                self.mongo_client,
                self.chat_activity_service,
                self.lottery_service,
                self.economy_service,
                self.xrocket_service,
            )
        return self._banzai_service

    @property
    def user_service(self):
        if self._user_service is None:
            from src.services.user_service import UserService
            self._user_service = UserService(self.mongo_client)
        return self._user_service

    @property
    def economy_service(self):
        if self._economy_service is None:
            from src.services.economy_service import EconomyService
            self._economy_service = EconomyService(self.mongo_client)
        return self._economy_service

    @property
    def daily_service(self):
        if self._daily_service is None:
            from src.services.daily_service import DailyService
            self._daily_service = DailyService(self.mongo_client)
        return self._daily_service

    @property
    def exchange_service(self):
        if self._exchange_service is None:
            from src.services.exchange_service import ExchangeService
            self._exchange_service = ExchangeService(self.mongo_client)
        return self._exchange_service

    @property
    def achievement_service(self):
        if self._achievement_service is None:
            from src.services.achievement_service import AchievementService
            self._achievement_service = AchievementService(self.mongo_client)
        return self._achievement_service

    @property
    def level_service(self):
        if self._level_service is None:
            from src.services.level_service import LevelService
            self._level_service = LevelService()
        return self._level_service

    @property
    def lottery_service(self):
        if self._lottery_service is None:
            from src.services.lottery_service import LotteryService
            self._lottery_service = LotteryService(self.mongo_client)
        return self._lottery_service

    @property
    def moderation_service(self):
        if self._moderation_service is None:
            from src.services.moderation_service import ModerationService
            self._moderation_service = ModerationService(self.mongo_client)
        return self._moderation_service

    @property
    def broadcast_service(self):
        if self._broadcast_service is None:
            from src.services.broadcast_service import BroadcastService
            self._broadcast_service = BroadcastService(self.mongo_client)
        return self._broadcast_service

    @property
    def crypto_service(self):
        if self._crypto_service is None:
            from src.services.crypto_service import CryptoService
            self._crypto_service = CryptoService(self.settings)
        return self._crypto_service

    @property
    def emission_service(self):
        if self._emission_service is None:
            from src.services.emission_service import EmissionService
            self._emission_service = EmissionService(self.mongo_client)
        return self._emission_service

    @property
    def stats_service(self):
        if self._stats_service is None:
            from src.services.stats_service import StatsService
            self._stats_service = StatsService(self.mongo_client)
        return self._stats_service

    @property
    def quiz_service(self):
        if self._quiz_service is None:
            from src.services.quiz_service import QuizService
            self._quiz_service = QuizService(self.mongo_client)
        return self._quiz_service

    @property
    def trade_service(self):
        if self._trade_service is None:
            from src.services.trade_service import TradeService
            self._trade_service = TradeService(self.mongo_client)
        return self._trade_service

    @property
    def slots_service(self):
        if self._slots_service is None:
            from src.services.slots_service import SlotsService
            self._slots_service = SlotsService(self.mongo_client)
        return self._slots_service

    @property
    def dojo_rooms(self):
        """Комнаты дуэлей: создал со ставкой — любой может подключиться."""
        if getattr(self, '_dojo_rooms', None) is None:
            from src.services.dojo_rooms import DojoRooms
            self._dojo_rooms = DojoRooms(self)
        return self._dojo_rooms

    @property
    def duel_service(self):
        if self._duel_service is None:
            from src.services.duel_service import DuelService
            self._duel_service = DuelService(self)
        return self._duel_service

    @property
    def digest_service(self):
        if self._digest_service is None:
            from src.services.digest_service import DigestService
            self._digest_service = DigestService(self.settings)
        return self._digest_service

    @property
    def referral_service(self):
        if self._referral_service is None:
            from src.services.referral_service import ReferralService
            self._referral_service = ReferralService(self.mongo_client)
            # Set the user_service to avoid circular dependency
            self._referral_service.user_service = self.user_service
        return self._referral_service

    @property
    def message_cleanup_service(self):
        if self._message_cleanup_service is None:
            from src.services.message_cleanup_service import MessageCleanupService
            self._message_cleanup_service = MessageCleanupService()
        return self._message_cleanup_service

    @property
    def chat_activity_service(self):
        if self._chat_activity_service is None:
            from src.services.chat_activity_service import ChatActivityService
            self._chat_activity_service = ChatActivityService(self.mongo_client)
        return self._chat_activity_service

    @property
    def chat_settings_service(self):
        if self._chat_settings_service is None:
            from src.services.chat_settings_service import ChatSettingsService
            self._chat_settings_service = ChatSettingsService(self.mongo_client)
        return self._chat_settings_service

    @property
    def throttle_service(self):
        if self._throttle_service is None:
            from src.services.throttle_service import ThrottleService
            self._throttle_service = ThrottleService(self.mongo_client)
        return self._throttle_service

    @property
    def popugai_service(self):
        if self._popugai_service is None:
            from src.services.popugai_service import PopugaiService
            self._popugai_service = PopugaiService(self.mongo_client)
        return self._popugai_service

    @property
    def hedgehog_gridfs(self):
        if self._hedgehog_gridfs is None:
            from src.services.hedgehog_gridfs import HedgehogGridFS
            self._hedgehog_gridfs = HedgehogGridFS(self.mongo_client)
        return self._hedgehog_gridfs

    @property
    def sensei_check_service(self):
        if self._sensei_check_service is None:
            from src.services.sensei_check_service import SenseiCheckService
            from src.domain.repositories.sensei_check_repository import SenseiCheckRepository
            repo = SenseiCheckRepository(self.mongo_client.database)
            self._sensei_check_service = SenseiCheckService(
                self.mongo_client,
                repo,
                self.xrocket_service,
                self.redis,
            )
        return self._sensei_check_service

    @property
    def redis(self):
        """MongoDB-backed Redis-compatible storage for temporary data."""
        if self._redis is None:
            from src.core.mongo_redis import MongoRedis
            db = self.mongo_client.database
            collection = db.get_collection("sensei_check_redis")
            self._redis = MongoRedis(collection)
            # Ensure TTL index exists
            import asyncio
            try:
                loop = asyncio.get_event_loop()
                if loop.is_running():
                    # We are already in an async context, create task
                    loop.create_task(self._redis.ensure_indexes())
                else:
                    loop.run_until_complete(self._redis.ensure_indexes())
            except Exception:
                # If we can't run async now, we'll rely on first use to create indexes
                pass
        return self._redis


# Type hints for lazy imports
from typing import TYPE_CHECKING
if TYPE_CHECKING:
    from src.services.user_service import UserService
    from src.services.economy_service import EconomyService
    from src.services.daily_service import DailyService
    from src.services.exchange_service import ExchangeService
    from src.services.achievement_service import AchievementService
    from src.services.level_service import LevelService
    from src.services.lottery_service import LotteryService
    from src.services.moderation_service import ModerationService
    from src.services.broadcast_service import BroadcastService
    from src.services.crypto_service import CryptoService
    from src.services.stats_service import StatsService
    from src.services.quiz_service import QuizService
    from src.services.trade_service import TradeService
    from src.services.slots_service import SlotsService
    from src.services.duel_service import DuelService
    from src.services.xrocket_service import XRocketService
    from src.services.digest_service import DigestService
    from src.services.referral_service import ReferralService
    from src.services.message_cleanup_service import MessageCleanupService
    from src.services.chat_activity_service import ChatActivityService
    from src.services.chat_settings_service import ChatSettingsService
    from src.services.throttle_service import ThrottleService
    from src.services.popugai_service import PopugaiService
    from src.services.boss_service import BossService