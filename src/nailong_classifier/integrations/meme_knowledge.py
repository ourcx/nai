from __future__ import annotations

import hashlib
import logging
import os
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

import httpx
from gengwiki import GengWiki

from ..domain.meme_remix import remix_quote, safe_for_auto_remix

if TYPE_CHECKING:
    from ..persistence.storage import BotStore

LOGGER = logging.getLogger(__name__)
CNMEME_SITE_URL = "https://cnmeme.wiki"


class MemeKnowledgeError(RuntimeError):
    """外部梗库都不可用时的统一错误。

    单个来源失败不影响另一个来源更新，也不会删掉已有本地缓存。
    """


@dataclass(frozen=True)
class MemeKnowledgeSync:
    memes: int
    quotes: int
    stale: bool


class MemeKnowledgeClient:
    """把梗Wiki 和梗大全的公开词条同步到机器人本地库。"""

    def __init__(
        self,
        state_dir: Path,
        *,
        gengwiki_client: Any | None = None,
        cnmeme_client: httpx.Client | None = None,
    ) -> None:
        self.gengwiki_enabled = self._enabled("GENGWIKI_ENABLED")
        self.client = gengwiki_client
        if self.gengwiki_enabled and self.client is None:
            self.client = GengWiki(
                os.getenv("GENGWIKI_API_KEY") or None,
                home=state_dir / "gengwiki",
                quotes="both",
                meme_frequency=0,
                quote_frequency=0,
                sticker_frequency=0,
            )
        self.cnmeme_enabled = self._enabled("CNMEME_ENABLED")
        self.cnmeme_site_url = (
            os.getenv("CNMEME_SITE_URL", CNMEME_SITE_URL).strip().rstrip("/")
            or CNMEME_SITE_URL
        )
        self.cnmeme = cnmeme_client or httpx.Client(
            base_url=self.cnmeme_site_url,
            timeout=httpx.Timeout(10.0),
            headers={"User-Agent": "nailong-classifier/1.0 (+meme-lookup)"},
            follow_redirects=True,
        )

    @classmethod
    def from_environment(cls, state_dir: Path) -> MemeKnowledgeClient | None:
        if not cls._enabled("GENGWIKI_ENABLED") and not cls._enabled("CNMEME_ENABLED"):
            return None
        return cls(state_dir)

    def sync(self, store: BotStore) -> MemeKnowledgeSync:
        meme_count = 0
        quote_count = 0
        stale = False
        failures: list[Exception] = []

        if self.client is not None:
            try:
                memes = self.client.trending(limit=20)
                people = self.client.people()
                meme_rows = [
                    {
                        "source_id": meme.slug,
                        "title": meme.title,
                        "aliases": meme.aliases,
                        "summary": meme.summary,
                        "usage_scenario": meme.usage_scenario,
                        "source_url": (
                            f"{self.client.site_url}/m/{quote(meme.slug)}"
                            if meme.slug
                            else self.client.site_url
                        ),
                    }
                    for meme in memes
                ]
                quote_rows = [
                    {
                        "source_id": (
                            f"{person.id or person.name}:"
                            f"{hashlib.sha256(line.encode()).hexdigest()[:16]}"
                        ),
                        "speaker": person.name,
                        "text": line,
                        "tags": person.tags,
                        "context": person.bio,
                        "source_url": self.client.site_url,
                    }
                    for person in people
                    for line in person.quotes
                    if line.strip()
                ]
                store.replace_meme_knowledge(
                    source="gengwiki",
                    memes=meme_rows,
                    quotes=quote_rows,
                )
                meme_count += len(meme_rows)
                quote_count = len(quote_rows)
                stale = self.client.stale
            except Exception as error:
                failures.append(error)
                LOGGER.warning("梗Wiki 同步失败，保留本地缓存", exc_info=True)

        if self.cnmeme_enabled:
            try:
                cnmeme_rows = self._cnmeme_search("", limit=30)
                store.replace_meme_knowledge(
                    source="cnmeme",
                    memes=cnmeme_rows,
                    quotes=[],
                )
                remix_rows = []
                for item in cnmeme_rows:
                    title = str(item["title"])
                    summary = str(item.get("summary") or "")
                    aliases = " ".join(str(value) for value in item.get("aliases") or ())
                    if not safe_for_auto_remix(title, f"{summary} {aliases}"):
                        continue
                    text, speaker = remix_quote(title)
                    remix_rows.append({
                        "source_id": f"remix:{item['source_id']}",
                        "speaker": speaker,
                        "text": text,
                        "tags": ["梗大全", "二创", title],
                        "context": (
                            f"根据梗大全词条「{title}」生成的奶系二创，"
                            "不是百科原文。"
                        ),
                        "source_url": item["source_url"],
                    })
                store.replace_meme_knowledge(
                    source="cnmeme-remix",
                    memes=[],
                    quotes=remix_rows,
                )
                meme_count += len(cnmeme_rows)
                quote_count += len(remix_rows)
            except Exception as error:
                failures.append(error)
                LOGGER.warning("梗大全同步失败，保留本地缓存", exc_info=True)

        expected_sources = int(self.client is not None) + int(self.cnmeme_enabled)
        if expected_sources and len(failures) == expected_sources:
            raise MemeKnowledgeError("外部梗库暂时都不可用") from failures[-1]
        return MemeKnowledgeSync(
            memes=meme_count,
            quotes=quote_count,
            stale=stale or bool(failures),
        )

    def lookup(self, store: BotStore, query: str) -> None:
        failures: list[Exception] = []
        succeeded = 0
        if self.client is not None:
            try:
                found = self.client.find_memes(query, limit=5)
                store.upsert_meme_entries(
                    source="gengwiki",
                    memes=[
                        {
                            "source_id": meme.slug or hashlib.sha256(
                                f"{meme.title}:{meme.summary}".encode()
                            ).hexdigest()[:16],
                            "title": meme.title,
                            "aliases": meme.aliases,
                            "summary": meme.summary,
                            "usage_scenario": meme.usage_scenario,
                            "source_url": (
                                f"{self.client.site_url}/m/{quote(meme.slug)}"
                                if meme.slug else self.client.site_url
                            ),
                        }
                        for meme in found
                    ],
                )
                succeeded += 1
            except Exception as error:
                failures.append(error)
                LOGGER.warning("梗Wiki 查询失败，继续查询梗大全", exc_info=True)

        if self.cnmeme_enabled:
            try:
                store.upsert_meme_entries(
                    source="cnmeme",
                    memes=self._cnmeme_search(query, limit=5),
                )
                succeeded += 1
            except Exception as error:
                failures.append(error)
                LOGGER.warning("梗大全查询失败，继续使用本地缓存", exc_info=True)

        if not succeeded:
            raise MemeKnowledgeError("外部梗库暂时都不可用") from failures[-1]

    def _cnmeme_search(self, query: str, *, limit: int) -> list[dict[str, object]]:
        response = self.cnmeme.get(
            "/api/v1/public/memes",
            params={"q": query, "limit": max(1, min(limit, 30))},
        )
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict) or not isinstance(payload.get("items"), list):
            raise ValueError("梗大全返回了无法识别的数据")
        rows: list[dict[str, object]] = []
        for item in payload["items"]:
            if not isinstance(item, dict):
                continue
            slug = str(item.get("slug") or "").strip()
            title = str(item.get("title") or "").strip()
            if not slug or not title:
                continue
            aliases = [
                str(value).strip()
                for value in (
                    *self._string_list(item.get("aliases")),
                    *self._string_list(item.get("keywords")),
                    *self._string_list(item.get("tags")),
                )
                if str(value).strip()
            ]
            rows.append({
                "source_id": slug,
                "title": title,
                "aliases": list(dict.fromkeys(aliases)),
                "summary": str(item.get("summary") or "").strip(),
                "usage_scenario": "",
                "source_url": f"{self.cnmeme_site_url}/entry/{quote(slug)}",
            })
        return rows

    @staticmethod
    def _string_list(value: object) -> tuple[str, ...]:
        if not isinstance(value, list):
            return ()
        return tuple(item for item in value if isinstance(item, str))

    @staticmethod
    def _enabled(name: str) -> bool:
        return os.getenv(name, "1").strip().casefold() not in {
            "0", "false", "off", "no",
        }

    def refresh(self) -> None:
        if self.client is not None:
            self.client.refresh()

    def close(self) -> None:
        if self.client is not None:
            self.client.close()
        self.cnmeme.close()


__all__ = ["MemeKnowledgeClient", "MemeKnowledgeError", "MemeKnowledgeSync"]
