"""将奶蛙创作大赛登记的作品写入对应赛道飞书文档的 4 列表格（作品｜作者｜创作灵感｜投票）。"""

from __future__ import annotations

import asyncio
import json
import mimetypes
import re
import time
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from lark_channel.client import Client
from lark_channel.core.enum import AccessTokenType, HttpMethod
from lark_channel.core.model import BaseRequest
from requests_toolbelt import MultipartEncoder

from ..domain.contest import ContestDocumentWork

TEXT_BLOCK_TYPE = 2
IMAGE_BLOCK_TYPE = 27
TABLE_BLOCK_TYPE = 31
CLIENT_TOKEN_NAMESPACE = uuid.UUID("c3d59876-0d9c-491b-a17e-4b3e5d7a1024")
WORK_LINK = re.compile(r"https?://[^\s<>\[\]()]+", re.IGNORECASE)


class ContestDocumentError(RuntimeError):
    def __init__(
        self,
        operation: str,
        *,
        status_code: int | None,
        code: int | None,
        message: str,
    ) -> None:
        super().__init__(
            f"{operation} failed: status={status_code} code={code} message={message}"
        )
        self.operation = operation
        self.status_code = status_code
        self.code = code


class ContestDocumentClient:
    """使用租户机器人身份把登记作品填入各赛道飞书文档的 4 列表格。

    表格固定 4 列：
    - 第 1 列（作品）：作品名、链接、封面图
    - 第 2 列（作者）：作者 @mention（有 open_id 时）或纯文本作者名
    - 第 3 列（创作灵感）：作品简介 / 创作灵感
    - 第 4 列（投票）：保留文档中原有的投票小组件，不改动
    """

    def __init__(self, client: Client) -> None:
        self.client = client
        self._node_cache: dict[str, str] = {}
        self._edit_lock = asyncio.Lock()
        self._submissions: dict[str, tuple[ContestDocumentWork, ...]] = {}
        self._submissions_until = 0.0

    @staticmethod
    def _request(
        method: HttpMethod,
        uri: str,
        *,
        paths: dict[str, str] | None = None,
        queries: dict[str, Any] | None = None,
        body: Any = None,
        headers: dict[str, str] | None = None,
    ) -> BaseRequest:
        builder = (
            BaseRequest.builder()
            .http_method(method)
            .uri(uri)
            .token_types({AccessTokenType.TENANT})
        )
        if paths:
            builder = builder.paths(paths)
        if queries:
            builder = builder.queries([(k, str(v)) for k, v in queries.items()])
        if body is not None:
            builder = builder.body(body)
        if headers:
            builder = builder.headers(headers)
        return builder.build()

    @staticmethod
    def _parse_response(operation: str, response: Any) -> dict[str, Any]:
        raw = getattr(response, "raw", None)
        status_code = getattr(raw, "status_code", None)
        payload: dict[str, Any] = {}
        if raw and getattr(raw, "content", None):
            try:
                decoded = json.loads(raw.content.decode("utf-8"))
                if isinstance(decoded, dict):
                    payload = decoded
            except Exception:
                pass
        code = payload.get("code")
        if status_code is None or not (200 <= status_code < 300) or code not in {None, 0}:
            raise ContestDocumentError(
                operation,
                status_code=status_code,
                code=code,
                message=str(payload.get("msg") or getattr(response, "msg", "") or "unknown"),
            )
        return payload.get("data") or {}

    async def resolve_document_id(self, wiki_token: str) -> str:
        cached = self._node_cache.get(wiki_token)
        if cached:
            return cached
        response = await self.client.arequest(
            self._request(
                HttpMethod.GET,
                "/open-apis/wiki/v2/spaces/get_node",
                queries={"token": wiki_token},
            )
        )
        data = self._parse_response("resolve contest wiki node", response)
        node = data.get("node") or {}
        obj_token = node.get("obj_token")
        obj_type = node.get("obj_type")
        if not obj_token or obj_type not in {"docx", "doc"}:
            raise ContestDocumentError(
                "resolve contest wiki node",
                status_code=None,
                code=None,
                message=f"unsupported wiki node obj_type={obj_type}",
            )
        doc_id = str(obj_token)
        self._node_cache[wiki_token] = doc_id
        return doc_id

    async def _list_all_blocks(self, document_id: str) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        page_token: str | None = None
        while True:
            queries: dict[str, Any] = {"page_size": 500, "document_revision_id": -1}
            if page_token:
                queries["page_token"] = page_token
            response = await self.client.arequest(
                self._request(
                    HttpMethod.GET,
                    "/open-apis/docx/v1/documents/:document_id/blocks",
                    paths={"document_id": document_id},
                    queries=queries,
                )
            )
            data = self._parse_response("list contest document blocks", response)
            items.extend(data.get("items") or [])
            if not data.get("has_more"):
                break
            page_token = data.get("page_token")
            if not page_token:
                break
        return items

    @staticmethod
    def _is_empty_text_block(block: dict[str, Any]) -> bool:
        if block.get("block_type") != TEXT_BLOCK_TYPE:
            return False
        elements = (block.get("text") or {}).get("elements") or []
        for elem in elements:
            if not isinstance(elem, dict):
                continue
            if "mention_user" in elem or "mention_doc" in elem or "file" in elem:
                return False
            text_run = elem.get("text_run")
            if isinstance(text_run, dict) and str(text_run.get("content") or "").strip():
                return False
        return True

    @classmethod
    def _is_cell_empty(
        cls,
        cell_id: str,
        blocks_by_id: dict[str, dict[str, Any]],
    ) -> bool:
        cell = blocks_by_id.get(cell_id) or {}
        child_ids = cell.get("children") or []
        if not child_ids:
            return True
        for cid in child_ids:
            child = blocks_by_id.get(cid)
            if child is None or not cls._is_empty_text_block(child):
                return False
        return True

    @staticmethod
    def _find_submission_table(
        blocks: list[dict[str, Any]],
    ) -> tuple[str, int, int, list[str]]:
        for block in blocks:
            if block.get("block_type") != TABLE_BLOCK_TYPE:
                continue
            table = block.get("table") or {}
            prop = table.get("property") or {}
            rows = int(prop.get("row_size") or 0)
            cols = int(prop.get("column_size") or 0)
            cells = [str(c) for c in (table.get("cells") or [])]
            if rows >= 1 and cols >= 3 and len(cells) >= rows * cols:
                return str(block["block_id"]), rows, cols, cells
        raise ContestDocumentError(
            "locate contest submission table",
            status_code=None,
            code=None,
            message="no submission table found in track document",
        )

    async def _write_cell_text(
        self,
        *,
        document_id: str,
        cell_id: str,
        blocks_by_id: dict[str, dict[str, Any]],
        elements: list[dict[str, Any]],
        client_token: str,
    ) -> None:
        cell = blocks_by_id.get(cell_id) or {}
        child_ids = cell.get("children") or []
        first_child = blocks_by_id.get(child_ids[0]) if child_ids else None
        if first_child is not None and self._is_empty_text_block(first_child):
            response = await self.client.arequest(
                self._request(
                    HttpMethod.PATCH,
                    "/open-apis/docx/v1/documents/:document_id/blocks/:block_id",
                    paths={
                        "document_id": document_id,
                        "block_id": str(first_child["block_id"]),
                    },
                    queries={"document_revision_id": -1, "client_token": client_token},
                    body={"update_text_elements": {"elements": elements}},
                )
            )
            self._parse_response("update contest table cell", response)
            return

        response = await self.client.arequest(
            self._request(
                HttpMethod.POST,
                "/open-apis/docx/v1/documents/:document_id/blocks/:block_id/children",
                paths={"document_id": document_id, "block_id": cell_id},
                queries={"document_revision_id": -1, "client_token": client_token},
                body={
                    "index": -1,
                    "children": [
                        {
                            "block_type": TEXT_BLOCK_TYPE,
                            "text": {"elements": elements},
                        }
                    ],
                },
            )
        )
        self._parse_response("append contest table cell text", response)

    def _upload_image_sync(self, image_path: Path, image_block_id: str) -> Any:
        image_bytes = image_path.read_bytes()
        mime_type = mimetypes.guess_type(image_path.name)[0] or "application/octet-stream"
        form = MultipartEncoder(
            fields={
                "file_name": image_path.name,
                "parent_type": "docx_image",
                "parent_node": image_block_id,
                "size": str(len(image_bytes)),
                "file": (image_path.name, image_bytes, mime_type),
            }
        )
        request = self._request(
            HttpMethod.POST,
            "/open-apis/drive/v1/medias/upload_all",
            headers={"Content-Type": form.content_type},
            body=form,
        )
        return self.client.request(request)

    @staticmethod
    def _cell_blocks(cell_id: str, by_id: dict[str, dict]) -> list[dict]:
        children = []
        for child_id in by_id.get(cell_id, {}).get("children") or []:
            if child_id in by_id:
                children.append(by_id[child_id])
                children.extend(ContestDocumentClient._cell_blocks(child_id, by_id))
        return children

    @staticmethod
    def _text_elements(blocks: list[dict]) -> list[dict]:
        return [
            element
            for block in blocks
            for value in block.values()
            if isinstance(value, dict)
            for element in value.get("elements") or []
        ]

    @classmethod
    def _parse_work(
        cls, document_id: str, row_cells: list[str], by_id: dict[str, dict],
    ) -> ContestDocumentWork:
        work_blocks, author_blocks, summary_blocks = (
            cls._cell_blocks(cell, by_id) for cell in row_cells[:3]
        )
        work_text = cls._text_elements(work_blocks)
        author_text = cls._text_elements(author_blocks)
        summary_text = cls._text_elements(summary_blocks)
        work_lines = "".join(e.get("text_run", {}).get("content", "") for e in work_text)
        lines = [line.strip() for line in work_lines.splitlines() if line.strip()]
        link_targets = [
            element.get("text_run", {}).get("text_element_style", {}).get("link", {}).get("url")
            for element in work_text
        ]
        link = next(
            (url for url in [*link_targets, *lines] if url and WORK_LINK.fullmatch(url)), None,
        )
        title = next((line.strip("《》") for line in lines if not WORK_LINK.fullmatch(line)), "")
        if not title and link:
            try:
                url = urlsplit(link)
                title = url.path.rstrip("/").rsplit("/", 1)[-1] or (url.hostname or "")
            except ValueError:
                link = None
        if not title:
            file_names = (
                block.get("file", {}).get("name") or block.get("file", {}).get("file_name")
                for block in work_blocks
            )
            title = next((name for name in file_names if name), "")
        author_name = "".join(e.get("text_run", {}).get("content", "") for e in author_text)
        author_open_id = next(
            (
                element["mention_user"]["user_id"]
                for element in author_text
                if element.get("mention_user", {}).get("user_id")
            ),
            None,
        )
        summary = "".join(e.get("text_run", {}).get("content", "") for e in summary_text)
        # 有的投稿把作品图片插在创作灵感列，投票列的组件始终排除。
        images = tuple(dict.fromkeys(
            block["image"]["token"]
            for block in [*work_blocks, *summary_blocks]
            if block.get("image", {}).get("token")
        ))
        anchor = next(
            (block["block_id"] for block in work_blocks if not cls._is_empty_text_block(block)),
            row_cells[0],
        )
        return ContestDocumentWork(
            document_id=document_id,
            anchor=anchor,
            title=title[:120] or "图片或附件作品",
            author_name=author_name.strip()[:80],
            author_open_id=author_open_id,
            summary=summary.strip()[:500],
            link_url=link,
            image_tokens=images[:4],
        )

    async def list_entries(
        self, wiki_tokens: tuple[str, ...],
    ) -> dict[str, tuple[ContestDocumentWork, ...]]:
        async with self._edit_lock:
            if (
                self._submissions.keys() == set(wiki_tokens)
                and time.monotonic() < self._submissions_until
            ):
                return self._submissions.copy()

            entries = {}
            for token in wiki_tokens:
                document_id = await self.resolve_document_id(token)
                blocks = await self._list_all_blocks(document_id)
                _, rows, cols, cells = self._find_submission_table(blocks)
                blocks_by_id = {b["block_id"]: b for b in blocks if b.get("block_id")}
                # 跳过表头，只统计「作品」列。空白行也预置了投票组件。
                entries[token] = tuple(
                    self._parse_work(
                        document_id, cells[row * cols:(row + 1) * cols], blocks_by_id,
                    )
                    for row in range(1, rows)
                    if not self._is_cell_empty(cells[row * cols], blocks_by_id)
                )
            self._submissions = entries
            self._submissions_until = time.monotonic() + 60
            return entries.copy()

    async def count_entries(self, wiki_tokens: tuple[str, ...]) -> dict[str, int]:
        entries = await self.list_entries(wiki_tokens)
        return {token: len(works) for token, works in entries.items()}

    async def append_entry(
        self,
        *,
        wiki_token: str,
        entry_id: int,
        track_name: str,
        title: str,
        author_name: str,
        author_open_id: str | None = None,
        summary: str = "",
        link_url: str | None = None,
        image_path: str | Path | None = None,
    ) -> dict[str, Any]:
        del track_name  # 文档本身已按赛道分篇
        async with self._edit_lock:
            # 写入可能部分成功，下次统计需要重新读表。
            self._submissions_until = 0.0
            document_id = await self.resolve_document_id(wiki_token)
            blocks = await self._list_all_blocks(document_id)
            blocks_by_id = {str(b.get("block_id")): b for b in blocks if b.get("block_id")}
            table_id, rows, cols, cells = self._find_submission_table(blocks)

            target_row: int | None = None
            for row_idx in range(1, rows):
                row_cells = cells[row_idx * cols : (row_idx + 1) * cols]
                # 只检查前 3 列（作品/作者/创作灵感），第 4 列保留预置投票组件
                if all(self._is_cell_empty(cid, blocks_by_id) for cid in row_cells[:3]):
                    target_row = row_idx
                    break

            if target_row is None:
                row_token = str(
                    uuid.uuid5(CLIENT_TOKEN_NAMESPACE, f"{document_id}:{entry_id}:add_row")
                )
                add_resp = await self.client.arequest(
                    self._request(
                        HttpMethod.PATCH,
                        "/open-apis/docx/v1/documents/:document_id/blocks/:block_id",
                        paths={"document_id": document_id, "block_id": table_id},
                        queries={"document_revision_id": -1, "client_token": row_token},
                        body={"insert_table_row": {"row_index": -1}},
                    )
                )
                self._parse_response("insert contest table row", add_resp)
                blocks = await self._list_all_blocks(document_id)
                blocks_by_id = {str(b.get("block_id")): b for b in blocks if b.get("block_id")}
                table_id, rows, cols, cells = self._find_submission_table(blocks)
                target_row = rows - 1

            row_cells = cells[target_row * cols : (target_row + 1) * cols]
            work_cell_id, author_cell_id, inspiration_cell_id = (
                row_cells[0],
                row_cells[1],
                row_cells[2],
            )

            # 第 1 列：作品（标题 + 可选链接 + 可选封面图）
            work_elements: list[dict[str, Any]] = [
                {"text_run": {"content": f"《{title}》"}},
            ]
            if link_url:
                work_elements.append({"text_run": {"content": "\n"}})
                work_elements.append(
                    {
                        "text_run": {
                            "content": link_url,
                            "text_element_style": {"link": {"url": link_url}},
                        }
                    }
                )
            await self._write_cell_text(
                document_id=document_id,
                cell_id=work_cell_id,
                blocks_by_id=blocks_by_id,
                elements=work_elements,
                client_token=str(
                    uuid.uuid5(CLIENT_TOKEN_NAMESPACE, f"{document_id}:{entry_id}:work")
                ),
            )

            image_uploaded = False
            if image_path:
                img_file = Path(image_path)
                if img_file.is_file():
                    img_token = str(
                        uuid.uuid5(CLIENT_TOKEN_NAMESPACE, f"{document_id}:{entry_id}:img")
                    )
                    img_resp = await self.client.arequest(
                        self._request(
                            HttpMethod.POST,
                            "/open-apis/docx/v1/documents/:document_id/blocks/:block_id/children",
                            paths={"document_id": document_id, "block_id": work_cell_id},
                            queries={"document_revision_id": -1, "client_token": img_token},
                            body={
                                "index": -1,
                                "children": [{"block_type": IMAGE_BLOCK_TYPE, "image": {}}],
                            },
                        )
                    )
                    img_data = self._parse_response("create contest cell image block", img_resp)
                    created = img_data.get("children") or []
                    if created and created[0].get("block_id"):
                        image_block_id = str(created[0]["block_id"])
                        up_resp = await asyncio.to_thread(
                            self._upload_image_sync, img_file, image_block_id
                        )
                        up_data = self._parse_response("upload contest image", up_resp)
                        file_token = up_data.get("file_token")
                        if file_token:
                            patch_token = str(
                                uuid.uuid5(
                                    CLIENT_TOKEN_NAMESPACE,
                                    f"{document_id}:{entry_id}:patch",
                                )
                            )
                            patch_resp = await self.client.arequest(
                                self._request(
                                    HttpMethod.PATCH,
                                    "/open-apis/docx/v1/documents/:document_id/blocks/:block_id",
                                    paths={
                                        "document_id": document_id,
                                        "block_id": image_block_id,
                                    },
                                    queries={
                                        "document_revision_id": -1,
                                        "client_token": patch_token,
                                    },
                                    body={"replace_image": {"token": str(file_token)}},
                                )
                            )
                            self._parse_response("attach contest image", patch_resp)
                            image_uploaded = True

            # 第 2 列：作者（优先用飞书 @人，兜底纯文本作者名）
            if author_open_id and author_open_id.startswith("ou_"):
                author_elements: list[dict[str, Any]] = [
                    {"mention_user": {"user_id": author_open_id}}
                ]
            else:
                author_elements = [{"text_run": {"content": author_name}}]
            await self._write_cell_text(
                document_id=document_id,
                cell_id=author_cell_id,
                blocks_by_id=blocks_by_id,
                elements=author_elements,
                client_token=str(
                    uuid.uuid5(CLIENT_TOKEN_NAMESPACE, f"{document_id}:{entry_id}:author")
                ),
            )

            # 第 3 列：创作灵感
            inspiration_text = summary or f"通过机器人登记参赛（编号 #{entry_id}）"
            await self._write_cell_text(
                document_id=document_id,
                cell_id=inspiration_cell_id,
                blocks_by_id=blocks_by_id,
                elements=[{"text_run": {"content": inspiration_text}}],
                client_token=str(
                    uuid.uuid5(CLIENT_TOKEN_NAMESPACE, f"{document_id}:{entry_id}:insp")
                ),
            )

            return {
                "document_id": document_id,
                "row_index": target_row,
                "image_uploaded": image_uploaded,
            }
