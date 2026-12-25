from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import mimetypes
import os
import secrets
import sqlite3
import threading
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Final
from zoneinfo import ZoneInfo

import uvicorn
from PIL import Image, ImageOps
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException
from starlette.middleware import Middleware
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import FileResponse, HTMLResponse, JSONResponse, Response
from starlette.routing import Route

from ..domain.annual_report import decode_annual_token
from ..imaging.annual_report_poster import (
    render_group_annual_poster,
    render_personal_annual_poster,
)
from ..imaging.milk_text import STATIC_ASSETS, MilkTextOptions, render_milk_text
from ..integrations.sticker_descriptions import (
    StickerDescriptionClient,
    StickerDescriptionError,
)
from ..persistence.annual_report import (
    build_group_annual_report,
    build_personal_annual_report,
)
from ..persistence.storage import BotStore

LOCAL_TIMEZONE: Final = ZoneInfo("Asia/Shanghai")
PUBLIC_LABELS: Final = ("nailong", "naiwa")
PUBLIC_LABEL_SET: Final = set(PUBLIC_LABELS)
LABEL_NAMES: Final = {"nailong": "奶龙", "naiwa": "奶蛙", "other": "其他"}
SORT_ORDERS: Final = {
    "newest": "first_seen_at DESC, id DESC",
    "oldest": "first_seen_at ASC, id ASC",
    "popular": "seen_count DESC, first_seen_at DESC, id DESC",
    "rare": "seen_count ASC, first_seen_at DESC, id DESC",
}
THUMBNAIL_SIZE: Final = 480
THUMBNAIL_VERSION: Final = "v1"
IMMUTABLE_CACHE: Final = "public, max-age=31536000, immutable"
STATIC_CACHE: Final = "public, max-age=3600, stale-while-revalidate=86400"
IMAGE_MEDIA_TYPES: Final = {
    "GIF": "image/gif",
    "JPEG": "image/jpeg",
    "MPO": "image/jpeg",
    "PNG": "image/png",
    "WEBP": "image/webp",
}


@dataclass(frozen=True)
class GalleryAsset:
    id: int
    sha256: str
    label: str
    confidence: float
    file_name: str
    first_seen_at: str
    seen_count: int
    corrected: bool
    origin: str
    discoverer_name: str | None
    description: str | None
    description_source: str | None
    description_status: str
    description_error: str | None


class GalleryRepository:
    """读取机器人资产库；Web 端不修改分类或原图。"""

    def __init__(self, state_dir: Path) -> None:
        self.state_dir = state_dir.resolve()
        self.database_path = self.state_dir / "bot.sqlite3"
        self.assets_dir = (self.state_dir / "assets").resolve()

    def _connect(self) -> sqlite3.Connection:
        if not self.database_path.is_file():
            raise FileNotFoundError(f"Asset database does not exist: {self.database_path}")
        connection = sqlite3.connect(self.database_path, timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA query_only = ON")
        connection.execute("PRAGMA busy_timeout = 10000")
        return connection

    def stats(self) -> dict[str, int]:
        counts = {label: 0 for label in PUBLIC_LABELS}
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT label, COUNT(*) AS count
                FROM assets
                WHERE label IN (?, ?)
                GROUP BY label
                """,
                PUBLIC_LABELS,
            ).fetchall()
        for row in rows:
            if row["label"] in counts:
                counts[row["label"]] = int(row["count"])
        counts["total"] = sum(counts.values())
        return counts

    def personal_annual_report(
        self,
        *,
        year: int,
        user_hash: str,
        chat_hash: str | None = None,
    ):
        with self._connect() as connection:
            return build_personal_annual_report(
                connection,
                year=year,
                user_hash=user_hash,
                chat_hash=chat_hash,
            )

    def group_annual_report(
        self,
        *,
        year: int,
        chat_hash: str,
    ):
        with self._connect() as connection:
            return build_group_annual_report(
                connection,
                year=year,
                chat_hash=chat_hash,
            )

    def list_assets(
        self,
        *,
        label: str | None,
        page: int,
        page_size: int,
        sort: str,
        search: str = "",
        annotation: str = "all",
    ) -> tuple[list[GalleryAsset], int]:
        where = ["label = ?"] if label else ["label IN (?, ?)"]
        parameters: list[object] = [label] if label else list(PUBLIC_LABELS)
        if annotation == "ready":
            where.append("description_status = 'ready'")
        elif annotation == "pending":
            where.append("description_status != 'ready'")
        where_sql = "WHERE " + " AND ".join(where)
        order_by = SORT_ORDERS[sort]
        offset = (page - 1) * page_size
        with self._connect() as connection:
            discoverer_column = self._discoverer_column(connection)
            rows = connection.execute(
                f"""
                SELECT id, sha256, label, confidence, file_name, first_seen_at,
                       seen_count, corrected, origin, {discoverer_column},
                       description, description_source, description_status,
                       description_error
                FROM assets
                {where_sql}
                ORDER BY {order_by}
                """,  # noqa: S608
                parameters,
            ).fetchall()
        assets = [self._asset_from_row(row) for row in rows]
        if search.strip():
            normalized = BotStore._normalize_sticker_query(search)
            ranked = []
            for asset in assets:
                description = BotStore._normalize_sticker_query(asset.description or "")
                if not description:
                    continue
                contains = normalized in description
                covers = set(normalized) <= set(description)
                overlap = len(set(normalized) & set(description))
                ranked.append(((contains, covers, overlap), asset))
            ranked.sort(key=lambda item: item[0], reverse=True)
            assets = [asset for _score, asset in ranked if any(_score)]
        total = len(assets)
        return (assets[offset : offset + page_size], total)

    def get_asset(self, asset_id: int, *, other: bool = False) -> GalleryAsset | None:
        labels = ("other",) if other else PUBLIC_LABELS
        placeholders = ", ".join("?" for _ in labels)
        with self._connect() as connection:
            discoverer_column = self._discoverer_column(connection)
            row = connection.execute(
                f"""
                SELECT id, sha256, label, confidence, file_name, first_seen_at,
                       seen_count, corrected, origin, {discoverer_column}
                       , description, description_source, description_status,
                       description_error
                FROM assets
                WHERE id = ? AND label IN ({placeholders})
                """,  # noqa: S608
                (asset_id, *labels),
            ).fetchone()
        return self._asset_from_row(row) if row else None

    def asset_path(self, asset: GalleryAsset) -> Path:
        path = (self.assets_dir / asset.file_name).resolve()
        if not path.is_relative_to(self.assets_dir):
            raise FileNotFoundError("Asset path escapes the asset directory")
        if not path.is_file():
            raise FileNotFoundError(path)
        return path

    @staticmethod
    def _asset_from_row(row: sqlite3.Row) -> GalleryAsset:
        return GalleryAsset(
            id=int(row["id"]),
            sha256=row["sha256"],
            label=row["label"],
            confidence=float(row["confidence"]),
            file_name=row["file_name"],
            first_seen_at=row["first_seen_at"],
            seen_count=int(row["seen_count"]),
            corrected=bool(row["corrected"]),
            origin=row["origin"],
            discoverer_name=row["discoverer_name"],
            description=row["description"],
            description_source=row["description_source"],
            description_status=row["description_status"] or "pending",
            description_error=row["description_error"],
        )

    def annotation_stats(self) -> dict[str, int]:
        counts = {
            "pending": 0,
            "processing": 0,
            "ready": 0,
            "failed": 0,
            "manual": 0,
        }
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT description_status, COUNT(*) AS count
                FROM assets
                WHERE label IN (?, ?)
                GROUP BY description_status
                """,
                PUBLIC_LABELS,
            ).fetchall()
        for row in rows:
            status = row["description_status"] or "pending"
            if status in counts:
                counts[status] = int(row["count"])
        counts["total"] = sum(counts.values())
        return counts

    def random_quote(self, query: str = "") -> dict[str, object] | None:
        store = BotStore(self.state_dir)
        record = store.random_quote(query)
        return asdict(record) if record else None

    @staticmethod
    def _discoverer_column(connection: sqlite3.Connection) -> str:
        columns = {
            row["name"] for row in connection.execute("PRAGMA table_info(assets)").fetchall()
        }
        return "discoverer_name" if "discoverer_name" in columns else "NULL AS discoverer_name"


class ThumbnailCache:
    """把原图转成浏览用 WebP，并把结果永久缓存在磁盘。"""

    def __init__(self, cache_dir: Path, *, size: int = THUMBNAIL_SIZE) -> None:
        self.cache_dir = cache_dir.resolve()
        self.size = size
        # Pillow 解码时会把整张原图展开到内存。串行生成可避免多人同时翻页时
        # 几张高分辨率 PNG 叠加，把轻量 Web 服务顶到内存上限。
        self._render_lock = threading.Lock()

    def etag(self, asset: GalleryAsset) -> str:
        return f'"thumb-{THUMBNAIL_VERSION}-{self.size}-{asset.sha256}"'

    def get_or_create(self, asset: GalleryAsset, source: Path) -> Path:
        target = self._cache_path(asset)
        if target.is_file():
            return target
        with self._render_lock:
            if target.is_file():
                return target
            target.parent.mkdir(parents=True, exist_ok=True)
            # 固定临时文件名：即使进程被强制终止，下次生成也会覆盖并最终替换它，
            # 不会在缓存目录里留下按 PID 累积的残片。
            temporary = target.with_name(f".{target.name}.tmp")
            try:
                with Image.open(source) as raw_image:
                    raw_image.seek(0)
                    # JPEG/MPO 支持在解码阶段直接降采样，避免为缩略图展开完整像素。
                    raw_image.draft("RGB", (self.size, self.size))
                    orientation = raw_image.getexif().get(274)
                    # exif_transpose 在无需旋转时也会复制整张图。大 PNG 可因此瞬间
                    # 多占上百 MB；只有确实带旋转信息时才创建副本。
                    image = (
                        ImageOps.exif_transpose(raw_image)
                        if orientation not in {None, 1}
                        else raw_image
                    )
                    if image.mode not in {"RGB", "RGBA"}:
                        image = image.convert("RGBA" if "transparency" in image.info else "RGB")
                    image.thumbnail((self.size, self.size), Image.Resampling.LANCZOS)
                    image.save(temporary, "WEBP", quality=72, method=6)
                temporary.replace(target)
            finally:
                temporary.unlink(missing_ok=True)
        return target

    def _cache_path(self, asset: GalleryAsset) -> Path:
        name = f"{asset.sha256}-{self.size}-{THUMBNAIL_VERSION}.webp"
        return self.cache_dir / asset.sha256[:2] / name


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)
        path = request.url.path
        if path in {"/3d", "/3d/"}:
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; img-src 'self' data: blob:; "
                "connect-src 'self' blob: data:; worker-src 'self' blob:; "
                "style-src 'self' 'unsafe-inline'; script-src 'self'; "
                "base-uri 'none'; frame-ancestors 'none'; form-action 'none'"
            )
        else:
            image_sources = "'self' data:"
            if path in {"/", "/text/"}:
                image_sources += " blob:"
            response.headers["Content-Security-Policy"] = (
                f"default-src 'self'; img-src {image_sources}; style-src 'self'; "
                "script-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'"
            )
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        if path == "/api/milk-text" or path.startswith("/api/other/"):
            response.headers["Cache-Control"] = "no-store"
        return response


MODELS_3D_ALLOWLIST: Final[frozenset[str]] = frozenset({
    "nailong_classic.glb",
    "nai_drumstick.glb",
    "nai_coder.glb",
    "sigma_naiwa.glb",
})


ANNUAL_ILLUSTRATIONS: Final[dict[str, Path]] = {
    name: Path(__file__).resolve().parents[1] / "assets" / name
    for name in (
        "card-banner-nailong-portal.png",
        "card-banner-nailong-drumstick.png",
        "card-banner-naiwa-umbrella.png",
        "card-banner-nailong-lotus.png",
        "card-banner-synchronized-dance.png",
        "card-banner-ginkgo-harvest.png",
    )
}


def _static_dir() -> Path:
    return Path(__file__).with_name("assets")


def _json_etag(payload: object) -> str:
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    return f'"{hashlib.sha256(encoded).hexdigest()}"'


def _not_modified(request: Request, etag: str) -> bool:
    return request.headers.get("if-none-match") == etag


def _image_media_type(path: Path) -> str:
    guessed = mimetypes.guess_type(path.name)[0]
    if guessed and guessed.startswith("image/"):
        return guessed
    try:
        with Image.open(path) as image:
            return IMAGE_MEDIA_TYPES.get(image.format or "", "application/octet-stream")
    except (OSError, ValueError):
        return "application/octet-stream"


def _asset_json(asset: GalleryAsset) -> dict[str, object]:
    payload = asdict(asset)
    payload.pop("file_name")
    payload.pop("sha256")
    payload["label_name"] = LABEL_NAMES[asset.label]
    revision = asset.sha256[:12]
    # 代理会缓存公开缩略图，其他类使用单独的路径，每次读取都要验口令。
    media = "api/other/media" if asset.label == "other" else "media"
    if asset.label == "other":
        payload["discoverer_name"] = None
    payload["thumbnail_url"] = f"{media}/{asset.id}/thumbnail?rev={revision}"
    payload["original_url"] = f"{media}/{asset.id}/original?rev={revision}"
    return payload


def create_app(state_dir: Path) -> Starlette:
    repository = GalleryRepository(state_dir)
    thumbnails = ThumbnailCache(state_dir / "preview-cache" / "thumbnails")
    static_dir = _static_dir()
    admin_token = os.getenv("WEB_ADMIN_TOKEN", "")
    sticker_describer = StickerDescriptionClient.from_environment()

    def require_admin(request: Request) -> None:
        if not admin_token:
            raise HTTPException(status_code=503, detail="Web management is disabled")
        authorization = request.headers.get("authorization", "")
        supplied = (
            authorization.removeprefix("Bearer ").strip()
            if authorization.startswith("Bearer ")
            else request.headers.get("x-admin-token", "")
        )
        if not supplied or not secrets.compare_digest(supplied, admin_token):
            raise HTTPException(status_code=401, detail="Invalid management token")

    async def index(_request: Request) -> Response:
        return HTMLResponse(
            (static_dir / "index.html").read_text(encoding="utf-8"),
            headers={"Cache-Control": "no-cache"},
        )

    async def static_file(request: Request) -> Response:
        name = request.path_params["name"]
        if name in STATIC_ASSETS:
            return FileResponse(STATIC_ASSETS[name], headers={"Cache-Control": STATIC_CACHE})
        if name in ANNUAL_ILLUSTRATIONS and ANNUAL_ILLUSTRATIONS[name].is_file():
            return FileResponse(ANNUAL_ILLUSTRATIONS[name], headers={"Cache-Control": STATIC_CACHE})
        if name not in {
            "app.css",
            "app.js",
            "milk-text.css",
            "milk-text.js",
            "annual.css",
            "annual.js",
            "models3d.css",
            "models3d.js",
            "model-viewer.min.js",
        }:
            raise HTTPException(status_code=404)
        return FileResponse(static_dir / name, headers={"Cache-Control": STATIC_CACHE})

    async def models_3d_page(_request: Request) -> Response:
        return HTMLResponse(
            (static_dir / "models3d.html").read_text(encoding="utf-8"),
            headers={"Cache-Control": "no-cache"},
        )

    async def model_3d_file(request: Request) -> Response:
        name = request.path_params["name"]
        if name not in MODELS_3D_ALLOWLIST:
            raise HTTPException(status_code=404)
        path = static_dir / "models" / name
        if not path.is_file():
            raise HTTPException(status_code=404)
        return FileResponse(
            path,
            media_type="model/gltf-binary",
            headers={"Cache-Control": "public, max-age=86400"},
        )

    async def text_editor(_request: Request) -> Response:
        return HTMLResponse(
            (static_dir / "milk-text.html").read_text(encoding="utf-8"),
            headers={"Cache-Control": "no-cache"},
        )

    async def annual_page(_request: Request) -> Response:
        return HTMLResponse(
            (static_dir / "annual.html").read_text(encoding="utf-8"),
            headers={"Cache-Control": "no-cache"},
        )

    def _verify_annual_request(request: Request):
        token = request.query_params.get("t", "").strip()
        year_param = int(request.path_params["year"])
        payload = decode_annual_token(token)
        if payload is None or payload.year != year_param:
            raise HTTPException(status_code=403, detail="年度报告链接无效或已过期，请在群里重新发送「年度报告」获取。")
        return payload, token

    async def api_annual_report(request: Request) -> Response:
        payload, token = _verify_annual_request(request)
        if payload.scope == "group":
            report = await run_in_threadpool(
                repository.group_annual_report,
                year=payload.year,
                chat_hash=payload.chat_hash or "",
            )
        else:
            report = await run_in_threadpool(
                repository.personal_annual_report,
                year=payload.year,
                user_hash=payload.user_hash or "",
                chat_hash=None,
            )
        return JSONResponse(
            {
                "scope": payload.scope,
                "report": report.to_dict(),
                "poster_url": f"/api/annual/{payload.year}/poster.png?t={token}",
            },
            headers={"Cache-Control": "private, no-store"},
        )

    async def api_annual_poster(request: Request) -> Response:
        payload, _ = _verify_annual_request(request)
        if payload.scope == "group":
            report = await run_in_threadpool(
                repository.group_annual_report,
                year=payload.year,
                chat_hash=payload.chat_hash or "",
            )
            png = await run_in_threadpool(
                render_group_annual_poster,
                report,
                assets_dir=repository.assets_dir,
            )
            filename = f"nailong-group-annual-{payload.year}.png"
        else:
            report = await run_in_threadpool(
                repository.personal_annual_report,
                year=payload.year,
                user_hash=payload.user_hash or "",
                chat_hash=None,
            )
            png = await run_in_threadpool(
                render_personal_annual_poster,
                report,
                assets_dir=repository.assets_dir,
            )
            filename = f"nailong-annual-{payload.year}.png"
        return Response(
            png,
            media_type="image/png",
            headers={
                "Cache-Control": "private, max-age=300",
                "Content-Disposition": f'inline; filename="{filename}"',
            },
        )

    async def api_milk_text(request: Request) -> Response:
        # Limit the streamed body before parsing: a sticker only needs a few short options.
        body = bytearray()
        async for chunk in request.stream():
            body.extend(chunk)
            if len(body) > 4096:
                return JSONResponse({"error": "文字请求太长了。"}, status_code=413)
        try:
            payload = json.loads(body)
            if not isinstance(payload, dict):
                raise ValueError("请填写文字和样式。")
            options = MilkTextOptions(
                text=payload.get("text", ""),
                character=payload.get("character", "random"),
                palette=payload.get("palette", "random"),
                layout=payload.get("layout", "random"),
                background=payload.get("background", "random"),
                avatar=payload.get("avatar", "random"),
                motion=payload.get("motion", "random"),
                font_size=payload.get("font_size"),
                stroke=payload.get("stroke"),
                tilt=payload.get("tilt"),
                amplitude=payload.get("amplitude"),
                duration_ms=payload.get("duration_ms"),
            )
            if any(
                not isinstance(value, str)
                for value in (options.text, options.character, options.palette,
                              options.layout, options.background, options.avatar, options.motion)
            ):
                raise ValueError("文字和样式格式不正确。")
            image = await run_in_threadpool(render_milk_text, options)
        except (ValueError, UnicodeError) as error:
            return JSONResponse({"error": str(error)}, status_code=400)
        animated = image.startswith(b"GIF8")
        return Response(
            image,
            media_type="image/gif" if animated else "image/png",
            headers={
                "Cache-Control": "no-store",
                "Content-Disposition": (
                    'inline; filename="milk-text.gif"' if animated
                    else 'inline; filename="milk-text.png"'
                ),
            },
        )

    async def list_assets(request: Request, *, other: bool = False) -> Response:
        query = request.query_params
        label = "other" if other else query.get("label") or None
        if not other and label not in PUBLIC_LABEL_SET | {None}:
            raise HTTPException(status_code=400, detail="Unsupported label")
        sort = query.get("sort", "newest")
        if sort not in SORT_ORDERS:
            raise HTTPException(status_code=400, detail="Unsupported sort order")
        try:
            page = max(1, int(query.get("page", "1")))
            page_size = min(60, max(12, int(query.get("page_size", "36"))))
        except ValueError as error:
            raise HTTPException(status_code=400, detail="Invalid pagination") from error
        search = query.get("q", "").strip()[:200]
        annotation = query.get("annotation", "all")
        if annotation not in {"all", "ready", "pending"}:
            raise HTTPException(status_code=400, detail="Unsupported annotation filter")
        assets, total = await run_in_threadpool(
            repository.list_assets,
            label=label,
            page=page,
            page_size=page_size,
            sort=sort,
            search=search,
            annotation=annotation,
        )
        payload = {
            "items": [_asset_json(asset) for asset in assets],
            "page": page,
            "page_size": page_size,
            "total": total,
            "has_more": page * page_size < total,
        }
        if other:
            return JSONResponse(payload)
        etag = _json_etag(payload)
        headers = {
            "Cache-Control": "private, no-cache",
            "ETag": etag,
        }
        if _not_modified(request, etag):
            return Response(status_code=304, headers=headers)
        return JSONResponse(payload, headers=headers)

    async def api_assets(request: Request) -> Response:
        return await list_assets(request)

    async def api_other_assets(request: Request) -> Response:
        require_admin(request)
        return await list_assets(request, other=True)

    async def api_annotations(_request: Request) -> Response:
        stats = await run_in_threadpool(repository.annotation_stats)
        return JSONResponse(stats, headers={"Cache-Control": "private, no-cache"})

    async def api_update_description(request: Request) -> Response:
        require_admin(request)
        asset_id = request.path_params["asset_id"]
        if await run_in_threadpool(repository.get_asset, asset_id) is None:
            raise HTTPException(status_code=404)
        body = await request.body()
        if len(body) > 4096:
            raise HTTPException(status_code=413, detail="Description is too long")
        try:
            payload = json.loads(body)
            description = payload.get("description", "").strip()
        except (json.JSONDecodeError, AttributeError) as error:
            raise HTTPException(status_code=400, detail="Invalid JSON") from error
        if not description:
            raise HTTPException(status_code=400, detail="Description is required")
        store = BotStore(state_dir)
        asset = await run_in_threadpool(
            store.set_asset_description,
            asset_id,
            description,
            source="web",
        )
        if asset is None:
            raise HTTPException(status_code=404)
        return JSONResponse({"item": _asset_json(repository.get_asset(asset_id))})

    async def api_backfill_annotations(request: Request) -> Response:
        require_admin(request)
        if sticker_describer is None:
            raise HTTPException(status_code=503, detail="Sticker description service is disabled")
        if sticker_describer.requires_feishu_cdn:
            raise HTTPException(
                status_code=503,
                detail="Aily annotations are processed by the Feishu bot worker",
            )
        try:
            payload = await request.json()
            limit = min(20, max(1, int(payload.get("limit", 10))))
        except (ValueError, TypeError, AttributeError, json.JSONDecodeError) as error:
            raise HTTPException(status_code=400, detail="Invalid limit") from error
        store = BotStore(state_dir)
        assets = await run_in_threadpool(store.unannotated_assets, limit=limit)
        completed: list[int] = []
        failed: list[int] = []

        semaphore = asyncio.Semaphore(2)

        async def annotate(asset) -> None:
            claimed = await run_in_threadpool(store.claim_asset_description, asset.id)
            if not claimed:
                return
            async with semaphore:
                try:
                    image_bytes = await run_in_threadpool(asset.path.read_bytes)
                    result = await sticker_describer.describe(image_bytes)
                    await run_in_threadpool(
                        store.set_asset_description,
                        asset.id,
                        result.text,
                        source="aily",
                    )
                    completed.append(asset.id)
                except (OSError, StickerDescriptionError) as error:
                    await run_in_threadpool(
                        store.mark_asset_description_failed,
                        asset.id,
                        str(error),
                    )
                    failed.append(asset.id)

        await asyncio.gather(*(annotate(asset) for asset in assets))
        await run_in_threadpool(store.export_sticker_quote_document)
        return JSONResponse({
            "completed": completed,
            "failed": failed,
            "remaining": store.annotation_stats()["pending"],
        })

    async def api_random_quote(request: Request) -> Response:
        query = request.query_params.get("q", "").strip()[:200]
        record = await run_in_threadpool(repository.random_quote, query)
        if record is None:
            raise HTTPException(status_code=404, detail="Quote archive is empty")
        return JSONResponse(record, headers={"Cache-Control": "no-store"})

    async def quote_document(request: Request) -> Response:
        require_admin(request)
        store = BotStore(state_dir)
        path = await run_in_threadpool(store.export_sticker_quote_document)
        return FileResponse(
            path,
            media_type="text/markdown; charset=utf-8",
            filename="表情语录档案.md",
            headers={"Cache-Control": "no-store"},
        )

    async def api_stats(request: Request) -> Response:
        stats = await run_in_threadpool(repository.stats)
        payload = {
            **stats,
            "generated_at": datetime.now(LOCAL_TIMEZONE).isoformat(timespec="seconds"),
        }
        # generated_at 不参与 ETag，让数据库没变化时客户端仍可复用响应。
        etag = _json_etag(stats)
        headers = {
            "Cache-Control": "private, no-cache",
            "ETag": etag,
        }
        if _not_modified(request, etag):
            return Response(status_code=304, headers=headers)
        return JSONResponse(payload, headers=headers)

    async def thumbnail(request: Request, *, other: bool = False) -> Response:
        asset_id = request.path_params["asset_id"]
        asset = await run_in_threadpool(repository.get_asset, asset_id, other=other)
        if not asset:
            raise HTTPException(status_code=404)
        etag = thumbnails.etag(asset)
        headers = {} if other else {"Cache-Control": IMMUTABLE_CACHE, "ETag": etag}
        if not other and _not_modified(request, etag):
            return Response(status_code=304, headers=headers)
        try:
            source = repository.asset_path(asset)
            cached = await run_in_threadpool(thumbnails.get_or_create, asset, source)
        except (FileNotFoundError, OSError, ValueError) as error:
            raise HTTPException(status_code=404, detail="Image is unavailable") from error
        return FileResponse(cached, media_type="image/webp", headers=headers)

    async def original(request: Request, *, other: bool = False) -> Response:
        asset_id = request.path_params["asset_id"]
        asset = await run_in_threadpool(repository.get_asset, asset_id, other=other)
        if not asset:
            raise HTTPException(status_code=404)
        etag = f'"original-{asset.sha256}"'
        headers = {} if other else {"Cache-Control": IMMUTABLE_CACHE, "ETag": etag}
        if not other and _not_modified(request, etag):
            return Response(status_code=304, headers=headers)
        try:
            source = repository.asset_path(asset)
        except FileNotFoundError as error:
            raise HTTPException(status_code=404, detail="Image is unavailable") from error
        media_type = await run_in_threadpool(_image_media_type, source)
        return FileResponse(source, media_type=media_type, headers=headers)

    async def other_media(request: Request) -> Response:
        require_admin(request)
        kind = request.path_params["kind"]
        if kind == "thumbnail":
            return await thumbnail(request, other=True)
        if kind == "original":
            return await original(request, other=True)
        raise HTTPException(status_code=404)

    async def health(_request: Request) -> Response:
        try:
            stats = await run_in_threadpool(repository.stats)
        except (FileNotFoundError, sqlite3.Error) as error:
            return JSONResponse({"status": "error", "detail": str(error)}, status_code=503)
        return JSONResponse({"status": "ok", "assets": stats["total"]})

    app = Starlette(
        debug=False,
        middleware=[Middleware(SecurityHeadersMiddleware)],
        routes=[
            Route("/", index),
            Route("/text/", text_editor),
            Route("/3d", models_3d_page),
            Route("/3d/", models_3d_page),
            Route("/models/{name:str}", model_3d_file),
            Route("/annual/{year:int}", annual_page),
            Route("/static/{name:str}", static_file),
            Route("/api/annual/{year:int}", api_annual_report),
            Route("/api/annual/{year:int}/poster.png", api_annual_poster),
            Route("/api/milk-text", api_milk_text, methods=["POST"]),
            Route("/api/assets", api_assets),
            Route("/api/other/assets", api_other_assets),
            Route("/api/other/media/{asset_id:int}/{kind:str}", other_media),
            Route("/api/assets/{asset_id:int}/description", api_update_description, methods=["PATCH"]),
            Route("/api/annotations", api_annotations),
            Route("/api/annotations/backfill", api_backfill_annotations, methods=["POST"]),
            Route("/api/quotes/random", api_random_quote),
            Route("/api/quotes/document", quote_document),
            Route("/api/stats", api_stats),
            Route("/media/{asset_id:int}/thumbnail", thumbnail),
            Route("/media/{asset_id:int}/original", original),
            Route("/healthz", health),
        ],
    )
    return app


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run the Nailong image gallery")
    parser.add_argument("--host", default=os.getenv("WEB_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.getenv("WEB_PORT", "8765")))
    parser.add_argument(
        "--state-dir",
        type=Path,
        default=Path(os.getenv("BOT_STATE_DIR", "runtime")),
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    uvicorn.run(
        create_app(args.state_dir),
        host=args.host,
        port=args.port,
        access_log=False,
        server_header=False,
    )


if __name__ == "__main__":
    main()
