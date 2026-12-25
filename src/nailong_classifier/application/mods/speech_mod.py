"""奶家语音 Mod：奶龙/奶蛙/奶娘台词朗读、语音冷暴力、语音夸夸、语音喊人与奶蛙大笑。"""

from __future__ import annotations

import asyncio
import logging
import secrets
from contextlib import nullcontext
from typing import TYPE_CHECKING, Any

from ...domain.milk_family import (
    build_voice_callout_line,
    build_voice_cold_line,
    build_voice_praise_line,
)
from ..context import MessageContext
from ..dispatch import ResponseBundle
from ..features.base import Workload
from ..features.speech import SpeechRequest, _parse_request
from ..response import AsyncTask, MessageAction, ResponsePlan
from .base import BaseBotMod, ModAITool, ModHelpEntry, ModSpec

if TYPE_CHECKING:
    from ..runtime import BotRuntime

LOGGER = logging.getLogger(__name__)

MAX_SPEECH_CHARS = 200

ZERO_ARG_SPEECH_SAMPLES: dict[str, tuple[str, ...]] = {
    "nailong": (
        "我是奶龙，我才是奶龙！今天的鸡腿都是我的！",
        "干啥啥不行，干饭第一名，鸡腿快端上来！",
        "我的大肚肚真的很酷酷，快夸我两句！",
        "今夜星光闪闪，我爱你的心满满，我的特长是卖萌！",
        "小七别藏零食啦，奶龙的鼻子比雷达还灵！",
        "拍拍大肚肚，烦恼统统弹飞，今天也要开心干饭！",
        "社会我龙哥，霸气侧漏，谁不服咱俩比比谁吃得多！",
        "奶龙天线信号满格，检测到本群今天含奶量严重超标！",
        "暴暴龙又来找茬？哼，看我一个圆肚肚把他弹回老家！",
        "别卷啦别卷啦，先跟着奶龙去吃顿热乎的大餐吧！",
    ),
    "naiwa": (
        "哦齁齁齁哈哈哈哈，今天也要在荷叶上躺平！",
        "别催了别催了，奶蛙刚扣完篮正在歇着呢！",
        "呱！池塘前排荷叶给你留好了，有空过来一起吃瓜！",
        "西格玛奶蛙从不回头看爆炸，只管优雅地斜眼看世界呱！",
        "听见好笑的事就大声笑出来，奶蛙陪你笑到下班！",
        "下雨听雨，天晴晒背，今天荷塘不考核蛙跳，安心摸鱼呱！",
        "奶龙负责在食堂抢鸡腿，奶蛙负责在群里给大家捧场呱！",
        "小蹦一下就能过关，今天不用跳得最远，落地稳就行呱！",
        "池塘水波平静，奶蛙已经开启低功耗省电模式啦！",
        "哦齁齁齁，今天群里谁最会整活，奶蛙先给你鼓个掌！",
    ),
}

_SPEECH_COMMAND_HINT: dict[str, str] = {
    "nailong": "奶龙说 你好",
    "naiwa": "奶蛙说 你好",
    "nainiang": "奶娘说 你好",
}


def _is_speech_error(error: BaseException, runtime: BotRuntime) -> bool:
    err_cls = runtime.helper("speech_error_type")
    if isinstance(err_cls, type) and isinstance(error, err_cls):
        return True
    return type(error).__name__ == "SpeechError"


def _admit_speech(runtime: BotRuntime, context: MessageContext) -> Any:
    limiter = (
        getattr(runtime.services, "speech_limiter", None)
        if runtime.services is not None
        else None
    )
    if limiter is None:
        return nullcontext()
    return limiter.admit(chat_id=context.chat_id, user_id=context.sender_id)


class SpeechMod(BaseBotMod):
    """奶家语音 Mod（台词朗读、语音冷暴力、语音夸夸、语音喊人、奶蛙大笑）。"""

    spec = ModSpec(
        mod_id="speech",
        name="奶家语音",
        category="语音",
        priority=9_950,
        workload=Workload.INLINE,
        help_entries=(
            ModHelpEntry(
                command="奶龙说 你好 / 奶蛙说 你好 / 奶娘说 你好",
                description="把「你好」换成台词，用对应角色声音朗读，台词最多 200 字。",
                examples=("奶龙说 你好", "奶蛙说 你好", "奶娘说 你好"),
            ),
            ModHelpEntry(
                command="语音冷暴力 / 语音夸夸 / 语音喊人 @群友 事由",
                description="可用奶龙/奶蛙/奶娘语音阴阳冷暴力、花式夸夸或催群友干活。",
                examples=("语音冷暴力 @群友", "语音夸夸 @群友", "语音喊人 @群友 写代码"),
            ),
            ModHelpEntry(
                command="奶蛙大笑",
                description="直接播放奶蛙笑声。",
                examples=("奶蛙大笑",),
            ),
        ),
        ai_cues=ModAITool(
            cues=(
                "奶龙说",
                "奶蛙说",
                "奶娘说",
                "奶蛙大笑",
                "语音冷暴力",
                "语音夸夸",
                "语音喊人",
                "语音催",
                "帮我喊",
                "阴阳一下",
                "夸夸我",
            ),
            description="奶龙/奶蛙/奶娘语音朗读、语音冷暴力、语音夸夸、语音喊人催人及奶蛙大笑",
            example="奶龙说 你好",
        ),
    )

    def __init__(self) -> None:
        self._detached_tasks: set[asyncio.Task[Any]] = set()

    def _request_for(self, context: MessageContext) -> SpeechRequest | None:
        if context.platform not in {"feishu", "qq"}:
            return None
        if context.chat_type != "p2p" and not context.mentioned_bot:
            return None
        return _parse_request(context)

    def matches(self, context: MessageContext) -> bool:
        return self._request_for(context) is not None

    async def handle(
        self,
        context: MessageContext,
        runtime: BotRuntime,
    ) -> ResponsePlan:
        request = self._request_for(context)
        if request is None:
            return ResponsePlan()
        return await self._build_plan(context, request, runtime)

    async def _resolve_speech_target(
        self,
        runtime: BotRuntime,
        user_id: str | None,
        fallback_name: str | None,
    ) -> str | None:
        if user_id and runtime.store is not None:
            record = await runtime.run_blocking(runtime.store.milk_name_for_user, user_id)
            if record is not None and getattr(record, "milk_name", None):
                return str(record.milk_name)
        if fallback_name:
            return fallback_name.strip()
        return None

    async def _build_plan(
        self,
        context: MessageContext,
        request: SpeechRequest,
        runtime: BotRuntime,
    ) -> ResponsePlan:
        reply_options = {"reply_to": context.message_id}
        speech_dispatcher = runtime.speech_dispatcher
        spoken_text = request.text

        if request.mode != "say":
            target_label = await self._resolve_speech_target(
                runtime,
                request.target_user_id,
                request.target_name,
            )
            if request.mode == "cold":
                spoken_text = build_voice_cold_line(target_label)
            elif request.mode == "praise":
                if not target_label:
                    target_label = await self._resolve_speech_target(
                        runtime,
                        context.sender_id,
                        context.sender_name,
                    )
                spoken_text = build_voice_praise_line(target_label)
            elif request.mode == "callout":
                if not target_label:
                    return ResponsePlan(
                        messages=(
                            MessageAction(
                                content={
                                    "text": (
                                        "用法：@机器人 语音喊人 @群友 事由"
                                        "（例如：帮我催 @张三 写代码）"
                                    )
                                },
                                options=reply_options,
                            ),
                        ),
                        handled=True,
                    )
                spoken_text = build_voice_callout_line(target_label, request.reason)
            if speech_dispatcher is None:
                return ResponsePlan(
                    messages=(
                        MessageAction(
                            content={"text": spoken_text},
                            options=reply_options,
                        ),
                    ),
                    handled=True,
                )

        if speech_dispatcher is None:
            return ResponsePlan(
                messages=(
                    MessageAction(
                        content={"text": "语音功能暂未启用。"},
                        options=reply_options,
                    ),
                ),
                handled=True,
            )

        sample_hint = ""
        if not spoken_text and request.voice in ZERO_ARG_SPEECH_SAMPLES:
            spoken_text = secrets.choice(ZERO_ARG_SPEECH_SAMPLES[request.voice])
            sample_cmd = "奶龙说 你的话" if request.voice == "nailong" else "奶蛙说 你的话"
            sample_hint = f"\n想自定义台词发：{sample_cmd}"

        max_chars = int(runtime.helper("max_speech_chars") or MAX_SPEECH_CHARS)
        if not spoken_text or len(spoken_text) > max_chars:
            command = _SPEECH_COMMAND_HINT[request.voice]
            return ResponsePlan(
                messages=(
                    MessageAction(
                        content={"text": f"发送“{command}”，台词最多 {max_chars} 字。"},
                        options=reply_options,
                    ),
                ),
                handled=True,
            )

        if request.voice == "nainiang":
            async def run_nainiang_speech() -> None:
                try:
                    with _admit_speech(runtime, context):
                        audio = await speech_dispatcher.generate(
                            message_id=context.message_id,
                            chat_id=context.chat_id,
                            user_id=context.sender_id,
                            voice=request.voice,
                            text=spoken_text,
                        )
                    result = await runtime.send_message(
                        context.chat_id,
                        {
                            "audio": {
                                "source": (
                                    audio.wav if context.platform == "qq" else audio.opus
                                ),
                                "duration_ms": audio.duration_ms,
                            }
                        },
                        reply_options,
                    )
                    if not result.success:
                        await runtime.send_message(
                            context.chat_id,
                            {"text": "语音发送失败，请稍后重试。"},
                            reply_options,
                        )
                except Exception as error:
                    if _is_speech_error(error, runtime):
                        await runtime.send_message(
                            context.chat_id,
                            {"text": str(error)},
                            reply_options,
                        )
                    else:
                        LOGGER.exception("Nainiang speech feature failed")
                        await runtime.send_message(
                            context.chat_id,
                            {"text": "奶娘语音生成失败，请稍后重试。"},
                            reply_options,
                        )

            task_name = f"nainiang-speech:{context.message_id}"
            spawn_detached = runtime.helper("spawn_detached_task")
            if callable(spawn_detached):
                spawn_detached(run_nainiang_speech(), name=task_name)
            else:
                task = asyncio.create_task(run_nainiang_speech(), name=task_name)
                self._detached_tasks.add(task)
                task.add_done_callback(self._detached_tasks.discard)

            notice = (
                f"{spoken_text}\n（奶娘正在准备语音，生成好就发出来）"
                if request.mode != "say"
                else "奶娘正在准备语音，生成好就发出来。"
            )
            return ResponsePlan(
                messages=(
                    MessageAction(
                        content={"text": notice},
                        options=reply_options,
                    ),
                ),
                handled=True,
            )

        async def run_speech() -> ResponsePlan | None:
            send_with_speech = runtime.send_text_with_optional_speech
            if send_with_speech is None and runtime.responses is not None:
                send_with_speech = runtime.responses.send_text_with_optional_speech
            if send_with_speech is None:
                return ResponsePlan(
                    messages=(
                        MessageAction(
                            content={"text": spoken_text + sample_hint},
                            options=reply_options,
                        ),
                    ),
                    handled=True,
                )
            try:
                with _admit_speech(runtime, context):
                    text_result, audio_result = await send_with_speech(
                        ResponseBundle(
                            message_id=context.message_id,
                            chat_id=context.chat_id,
                            user_id=context.sender_id,
                            text_content={"text": spoken_text + sample_hint},
                            speech_text=spoken_text,
                            voice=request.voice,
                            audio_source="wav" if context.platform == "qq" else "opus",
                            options=reply_options,
                        )
                    )
                if text_result.success and (audio_result is None or audio_result.success):
                    return None
                error_text = "语音发送失败，请稍后重试。"
            except Exception as error:
                if _is_speech_error(error, runtime):
                    error_text = str(error)
                else:
                    LOGGER.exception("Speech feature failed")
                    error_text = "语音生成失败，请稍后重试。"
            return ResponsePlan(
                messages=(
                    MessageAction(
                        content={"text": error_text},
                        options=reply_options,
                    ),
                ),
                handled=True,
            )

        return ResponsePlan(
            tasks=(
                AsyncTask(
                    name=f"speech:{request.mode}:{request.voice}",
                    lane="background",
                    run=run_speech,
                    fallback_messages=(
                        MessageAction(
                            content={"text": spoken_text},
                            options=reply_options,
                        ),
                    ),
                ),
            ),
            handled=True,
        )
