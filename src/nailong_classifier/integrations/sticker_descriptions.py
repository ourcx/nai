from __future__ import annotations

import asyncio
import base64
import io
import os
import re
from dataclasses import dataclass
from weakref import WeakKeyDictionary

import httpx
from PIL import Image

AILY_BASE_URL = "https://lurlp.fn.bytedance.net/api/aily-open-ai"
AILY_API_KEY = "aily"
DEFAULT_PROMPT = (
    "请用一行中文概括这张表情包，便于之后用一句话搜索。"
    "必须完整保留图中文字，并概括主体、动作、表情、情绪和适用语境，"
    "最后补充 3 到 8 个检索关键词；不要写“这张图展示了”等前缀，不要编造。"
)
_DUB_VOICE_PROMPTS: dict[str, str] = {
    "nailong": (
        "你是搞笑可爱的奶龙（爱吃鸡腿、大肚肚、嘴硬又有点憨）。"
        "请看清这张图的表情、动作和图中文字，现场给它配一句 6 到 18 字的中文口语配音台词，"
        "要自然搞笑有网感；只输出台词本身，不要引号、不要解释、不要加角色名前缀。"
    ),
    "naiwa": (
        "你是魔性搞怪的奶蛙（爱翻白眼、荷叶躺平、爱扣篮、经常哦齁齁齁大笑、擅长阴阳吐槽）。"
        "请看清这张图的表情、动作和图中文字，现场给它配一句 6 到 18 字的中文口语配音台词，"
        "要自然搞笑有网感；只输出台词本身，不要引号、不要解释、不要加角色名前缀。"
    ),
    "nainiang": (
        "你是温柔宠溺又带点幽默吐槽的奶娘。"
        "请看清这张图的表情、动作和图中文字，现场给它配一句 6 到 18 字的中文口语配音台词，"
        "只输出台词本身，不要引号、不要解释、不要加角色名前缀。"
    ),
}
_MEME_CAPTION_PROMPT = (
    "请看清这张表情包/图片里的主体表情和动作，给它配一句 2 到 8 字的超短爆笑中文表情包文案"
    "（像「已老实」「班味太重」「我请问呢」「脑子没加载」「笑死我了」这种精炼网感短句）。"
    "只输出文案本身，不要引号、不要解释、不要换行。"
)
_LINE_PREFIX_RE = re.compile(r"^(?:台词|配音|文案|奶龙|奶蛙|奶娘)[：:\s]+")
_RETRYABLE_STATUS = frozenset({429, 502, 503, 504})


class StickerDescriptionError(RuntimeError):
    pass


@dataclass(frozen=True)
class StickerDescription:
    text: str
    total_tokens: int = 0


def _clean_short_line(text: str, *, max_chars: int) -> str | None:
    cleaned = text.strip().splitlines()[0].strip() if text.strip() else ""
    cleaned = _LINE_PREFIX_RE.sub("", cleaned).strip(" “”\"'「」『』《》")
    cleaned = re.sub(r"\s+", " ", cleaned)
    if not cleaned:
        return None
    if len(cleaned) > max_chars:
        cleaned = cleaned[:max_chars].rstrip("，,、：: ")
    return cleaned if len(cleaned) >= 2 else None


class StickerDescriptionClient:
    """复用 YWH 表情面板的 OpenAI 兼容视觉描述方式，支持连接池复用与多场景视觉提示词。"""

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        model: str = "",
        prompt: str = DEFAULT_PROMPT,
        max_concurrency: int = 3,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.prompt = prompt
        self._max_concurrency = max(1, max_concurrency)
        self._loop_clients: WeakKeyDictionary[asyncio.AbstractEventLoop, httpx.AsyncClient] = (
            WeakKeyDictionary()
        )
        self._loop_semaphores: WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore] = (
            WeakKeyDictionary()
        )

    @classmethod
    def from_environment(cls) -> StickerDescriptionClient | None:
        enabled = os.getenv("STICKER_DESCRIPTION_ENABLED", "1").strip().casefold()
        if enabled in {"0", "false", "off", "no"}:
            return None
        return cls(
            base_url=os.getenv("STICKER_LLM_BASE_URL", AILY_BASE_URL),
            api_key=os.getenv("STICKER_LLM_API_KEY", AILY_API_KEY),
            model=os.getenv("STICKER_LLM_MODEL", ""),
            prompt=os.getenv("STICKER_LLM_PROMPT", DEFAULT_PROMPT),
        )

    @property
    def requires_feishu_cdn(self) -> bool:
        configured = os.getenv("STICKER_LLM_REQUIRES_FEISHU_CDN", "").strip().casefold()
        if configured:
            return configured not in {"0", "false", "off", "no"}
        return (
            self.api_key == AILY_API_KEY
            or "lurlp.fn.bytedance.net/api/aily-open-ai" in self.base_url
        )

    def _client_for_loop(self) -> tuple[httpx.AsyncClient, asyncio.Semaphore]:
        loop = asyncio.get_running_loop()
        client = self._loop_clients.get(loop)
        if client is None or client.is_closed:
            client = httpx.AsyncClient(
                timeout=45.0,
                limits=httpx.Limits(max_connections=8, max_keepalive_connections=4),
                trust_env=False,
            )
            self._loop_clients[loop] = client
        sem = self._loop_semaphores.get(loop)
        if sem is None:
            sem = asyncio.Semaphore(self._max_concurrency)
            self._loop_semaphores[loop] = sem
        return client, sem

    async def analyze_image(
        self,
        image_bytes: bytes,
        *,
        prompt: str,
        image_url: str | None = None,
        max_tokens: int = 512,
        temperature: float = 0.2,
        timeout: float = 35.0,
    ) -> StickerDescription:
        if image_url:
            image = image_url
        else:
            prepared = prepare_sticker_image(image_bytes)
            image = "data:image/jpeg;base64," + base64.b64encode(prepared).decode("ascii")
        payload = {
            "model": self.model,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "messages": [{
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {"url": image}},
                ],
            }],
        }
        client, sem = self._client_for_loop()
        response: httpx.Response | None = None
        async with sem:
            for attempt in range(2):
                try:
                    response = await client.post(
                        f"{self.base_url}/chat/completions",
                        headers={"Authorization": f"Bearer {self.api_key}"},
                        json=payload,
                        timeout=timeout,
                    )
                    if response.status_code in _RETRYABLE_STATUS and attempt == 0:
                        await asyncio.sleep(0.4)
                        continue
                    break
                except httpx.HTTPError as error:
                    if attempt == 0:
                        await asyncio.sleep(0.3)
                        continue
                    raise StickerDescriptionError("表情描述服务暂时不可用") from error
        if response is None:
            raise StickerDescriptionError("表情描述服务暂时不可用")
        try:
            body = response.json()
        except ValueError as error:
            raise StickerDescriptionError(
                f"表情描述服务返回非 JSON 响应 (HTTP {response.status_code})"
            ) from error
        if response.is_error:
            detail = (body.get("error") or {}).get("message") or body.get("message")
            raise StickerDescriptionError(detail or f"表情描述服务返回 HTTP {response.status_code}")
        content = ((body.get("choices") or [{}])[0].get("message") or {}).get("content", "")
        if isinstance(content, list):
            content = "".join(str(part.get("text") or "") for part in content)
        text = str(content).strip()
        if not text:
            raise StickerDescriptionError("表情描述服务没有返回内容")
        return StickerDescription(
            text=text,
            total_tokens=int((body.get("usage") or {}).get("total_tokens") or 0),
        )

    async def describe(
        self,
        image_bytes: bytes,
        *,
        image_url: str | None = None,
    ) -> StickerDescription:
        return await self.analyze_image(
            image_bytes,
            prompt=self.prompt,
            image_url=image_url,
            max_tokens=1024,
            temperature=0.2,
            timeout=45.0,
        )

    async def generate_dub_line(
        self,
        image_bytes: bytes,
        *,
        voice: str = "nailong",
        image_url: str | None = None,
    ) -> str | None:
        """看图现编一句适合对应音色朗读的搞笑短台词；失败时返回 None 交由本地回退。"""
        prompt = _DUB_VOICE_PROMPTS.get(voice, _DUB_VOICE_PROMPTS["nailong"])
        try:
            result = await self.analyze_image(
                image_bytes,
                prompt=prompt,
                image_url=image_url,
                max_tokens=96,
                temperature=0.85,
                timeout=15.0,
            )
        except StickerDescriptionError:
            return None
        return _clean_short_line(result.text, max_chars=24)

    async def generate_meme_caption(
        self,
        image_bytes: bytes,
        *,
        role: str | None = None,
        image_url: str | None = None,
    ) -> str | None:
        """看图现编一句 2~8 字超短搞笑表情包梗图文案；失败时返回 None。"""
        role_hint = (
            "主体偏向奶龙（贪吃、鸡腿、嘴硬憨憨）。"
            if role == "nailong"
            else ("主体偏向奶蛙（翻白眼、荷叶躺平、阴阳怪气）。" if role == "naiwa" else "")
        )
        try:
            result = await self.analyze_image(
                image_bytes,
                prompt=f"{role_hint}{_MEME_CAPTION_PROMPT}",
                image_url=image_url,
                max_tokens=64,
                temperature=0.9,
                timeout=15.0,
            )
        except StickerDescriptionError:
            return None
        return _clean_short_line(result.text, max_chars=14)


def prepare_sticker_image(image_bytes: bytes) -> bytes:
    """视觉标注统一读取中间帧、限制最大边长 1024px 并转 JPEG，提速且避免动图封面不一致。"""
    try:
        with Image.open(io.BytesIO(image_bytes)) as image:
            frame_count = getattr(image, "n_frames", 1)
            if frame_count > 1:
                image.seek(frame_count // 2)
            frame = image.convert("RGBA")
            if max(frame.size) > 1024:
                frame.thumbnail((1024, 1024), Image.Resampling.LANCZOS)
            background = Image.new("RGBA", frame.size, "white")
            background.alpha_composite(frame)
            output = io.BytesIO()
            background.convert("RGB").save(output, format="JPEG", quality=88)
            return output.getvalue()
    except (OSError, ValueError):
        return image_bytes
