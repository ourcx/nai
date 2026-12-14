from __future__ import annotations

import asyncio
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..integrations.meme_knowledge import MemeKnowledgeClient
from ..integrations.speech import NailongSpeechClient, SpeechRequestLimiter
from ..integrations.sticker_descriptions import StickerDescriptionClient
from ..persistence.storage import BotStore
from .chain_selector import ChainSelector
from .dispatch import SpeechDispatcher
from .inference_dispatch import InferenceDispatcher
from .work_scheduler import WorkScheduler


class SerializedPredictor:
    """多个接入实例共用一份模型，串行前向计算，避免同时争抢 CPU/GPU。"""

    def __init__(self, predictor: Any) -> None:
        self.predictor = predictor
        self._lock = threading.Lock()

    @property
    def device(self):
        return self.predictor.device

    @property
    def threshold(self):
        return self.predictor.threshold

    def predict_bytes(self, data: bytes):
        with self._lock:
            return self.predictor.predict_bytes(data)

    def predict_path(self, path: Path):
        with self._lock:
            return self.predictor.predict_path(path)


@dataclass(frozen=True)
class BackendServices:
    """所有 adapter 调用同一组后端能力，不随机器人重复加载模型或图库。

    当前部署在同一进程内；统一协议不依赖 HTTP，后续可以替换为远程服务客户端。
    BotStore 自身的事务继续负责抢答、纠正、日报和资源去重。
    """

    predictor: SerializedPredictor
    store: BotStore
    doubao_detector: SerializedPredictor | None = None
    inference_dispatcher: InferenceDispatcher | None = None
    work_scheduler: WorkScheduler | None = None
    catalog_sync_events: list[asyncio.Event] = field(default_factory=list)
    speech_client: NailongSpeechClient | None = None
    speech_dispatcher: SpeechDispatcher | None = None
    speech_limiter: SpeechRequestLimiter = field(default_factory=SpeechRequestLimiter)
    chain_selector: ChainSelector | None = None
    sticker_describer: StickerDescriptionClient | None = None
    meme_knowledge: MemeKnowledgeClient | None = None
    feishu_image_url_providers: list[Any] = field(default_factory=list)

    def notify_catalog_changed(self) -> None:
        """任何平台收录或纠正图片后，唤醒所有配置了图鉴同步的接入实例。"""
        for event in self.catalog_sync_events:
            event.set()
        if self.chain_selector:
            self.chain_selector.index_event.set()
