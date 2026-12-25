from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from nailong_classifier.integrations.meme_knowledge import (
    MemeKnowledgeClient,
    MemeKnowledgeError,
)


@dataclass
class FakeStore:
    replaced: list[tuple[str, list[dict[str, object]], list[dict[str, object]]]] = field(
        default_factory=list
    )
    upserted: list[tuple[str, list[dict[str, object]]]] = field(default_factory=list)

    def replace_meme_knowledge(self, *, source, memes, quotes):
        self.replaced.append((source, memes, quotes))

    def upsert_meme_entries(self, *, source, memes):
        self.upserted.append((source, memes))


class FakeGengWiki:
    site_url = "https://geng.example"
    stale = False

    def trending(self, *, limit):
        assert limit == 20
        return [SimpleNamespace(
            slug="old-meme",
            title="旧梗",
            aliases=("老梗",),
            summary="旧梗介绍",
            usage_scenario="聊天",
        )]

    def people(self):
        return [SimpleNamespace(
            id="person-1",
            name="某人",
            tags=("抽象",),
            bio="人物介绍",
            quotes=("这是一句话。",),
        )]

    def find_memes(self, query, *, limit):
        assert query == "奶龙"
        assert limit == 5
        return []

    def refresh(self):
        pass

    def close(self):
        pass


def cnmeme_client(*, status_code=200):
    def handler(request: httpx.Request) -> httpx.Response:
        if status_code != 200:
            return httpx.Response(status_code, request=request)
        assert request.url.path == "/api/v1/public/memes"
        return httpx.Response(200, request=request, json={
            "schema_version": 1,
            "items": [{
                "slug": "奶龙表情包",
                "title": "奶龙表情包",
                "summary": "奶龙二创表情包。",
                "aliases": ["唐龙"],
                "keywords": ["奶龙", "唐龙"],
            }],
        })

    return httpx.Client(
        base_url="https://cnmeme.wiki",
        transport=httpx.MockTransport(handler),
    )


def test_sync_combines_gengwiki_and_cnmeme(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("GENGWIKI_ENABLED", "1")
    monkeypatch.setenv("CNMEME_ENABLED", "1")
    client = MemeKnowledgeClient(
        tmp_path,
        gengwiki_client=FakeGengWiki(),
        cnmeme_client=cnmeme_client(),
    )
    store = FakeStore()

    result = client.sync(store)

    assert result.memes == 2
    assert result.quotes == 2
    assert result.stale is False
    assert [source for source, _, _ in store.replaced] == [
        "gengwiki", "cnmeme", "cnmeme-remix",
    ]
    assert store.replaced[2][0] == "cnmeme-remix"
    assert store.replaced[2][2][0]["context"].endswith("不是百科原文。")
    cnmeme_row = store.replaced[1][1][0]
    assert cnmeme_row["aliases"] == ["唐龙", "奶龙"]
    assert cnmeme_row["source_url"].endswith("/entry/%E5%A5%B6%E9%BE%99%E8%A1%A8%E6%83%85%E5%8C%85")


def test_lookup_uses_cnmeme_when_gengwiki_fails(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("GENGWIKI_ENABLED", "1")
    monkeypatch.setenv("CNMEME_ENABLED", "1")
    gengwiki = FakeGengWiki()
    gengwiki.find_memes = lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError())
    client = MemeKnowledgeClient(
        tmp_path,
        gengwiki_client=gengwiki,
        cnmeme_client=cnmeme_client(),
    )
    store = FakeStore()

    client.lookup(store, "奶龙")

    assert [source for source, _ in store.upserted] == ["cnmeme"]
    assert store.upserted[0][1][0]["title"] == "奶龙表情包"


def test_lookup_raises_only_when_all_sources_fail(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("GENGWIKI_ENABLED", "0")
    monkeypatch.setenv("CNMEME_ENABLED", "1")
    client = MemeKnowledgeClient(tmp_path, cnmeme_client=cnmeme_client(status_code=503))

    with pytest.raises(MemeKnowledgeError):
        client.lookup(FakeStore(), "奶龙")
