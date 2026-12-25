from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest
from test_hdr_bot import run_mock_bot
from test_qq_adapter import event, image_bytes, mock_adapter, reply_text

from nailong_classifier.application import bot
from nailong_classifier.application.services import BackendServices, SerializedPredictor
from nailong_classifier.persistence.storage import BotStore


@pytest.mark.parametrize(
    "text,chat_type,mentioned,unknown",
    [
        ("help", "group", True, False),
        (" HELP ", "p2p", False, False),
        ("/help", "p2p", False, False),
        ("帮助", "p2p", False, False),
        ("猜图帮", "p2p", False, True),
    ],
)
def test_feishu_help_and_unknown_commands_reply_with_usage(
    tmp_path, monkeypatch, text, chat_type, mentioned, unknown
):
    sent, _ = run_mock_bot(
        tmp_path, monkeypatch, text=text, chat_type=chat_type,
        mentioned_bot=mentioned, random_push_probability=0,
    )
    assert len(sent) == 1
    content, options = sent[0]
    assert "card" in content
    assert "奶龙图鉴" in content["fallback_text"]
    assert "私聊直接发" in content["fallback_text"]
    assert ("没认出这个指令" in content["fallback_text"]) is unknown
    assert options == {"reply_to": "source-id"}


@pytest.mark.parametrize("text", ["你几岁", ""])
@pytest.mark.parametrize("chat", [True, False])
def test_feishu_group_mention_reply(tmp_path, monkeypatch, text, chat):
    monkeypatch.setattr(bot, "choose_chat_reply", lambda: chat)
    monkeypatch.delenv("NAILONG_QWEN_URL", raising=False)
    sent, _ = run_mock_bot(
        tmp_path, monkeypatch, text=text, mentioned_bot=True, random_push_probability=0,
    )
    assert len(sent) == 1
    content, _ = sent[0]
    if chat:
        assert set(content) == {"text"}
        assert 0 < len(content["text"]) <= 64
        assert "\n" not in content["text"]
    else:
        assert "奶龙玩法" in str(content["card"])
        assert "没认出这个指令" not in str(content)


def test_explicit_help_does_not_draw_chat_reply(tmp_path, monkeypatch):
    monkeypatch.setattr(bot, "choose_chat_reply", lambda: pytest.fail("explicit help drew a reply"))
    sent, _ = run_mock_bot(
        tmp_path, monkeypatch, text="帮助", mentioned_bot=True, random_push_probability=0,
    )
    assert len(sent) == 1
    assert "奶龙玩法" in str(sent[0][0]["card"])


@pytest.mark.parametrize(
    "text,chat_type,mentioned,expected",
    [
        ("奶龙表情 点赞", "p2p", False, "1000000000000000001"),
        ("奶蛙表情：奶龙 OK", "group", True, "1000000000000000002"),
        ("奶龙表情", "p2p", False, "list"),
        ("奶龙表情 点赞", "group", False, None),
    ],
)
def test_feishu_enterprise_emoji_commands(
    tmp_path, monkeypatch, text, chat_type, mentioned, expected
):
    mapping = tmp_path / "emoji-ids.json"
    mapping.write_text(
        '{"点赞":"1000000000000000001","OK":"1000000000000000002"}', encoding="utf-8"
    )
    monkeypatch.setenv("NAILONG_FEISHU_EMOJI_IDS_FILE", str(mapping))
    sent, _ = run_mock_bot(
        tmp_path, monkeypatch, text=text, chat_type=chat_type,
        mentioned_bot=mentioned, random_push_probability=0,
    )
    if expected is None:
        assert not sent
        return
    content, options = sent[0]
    assert len(sent) == 1
    assert options == {"reply_to": "source-id"}
    if expected == "list":
        assert "点赞" in content["text"] and "OK" in content["text"]
    else:
        from lark_channel.channel._coerce import coerce_outbound
        from lark_channel.channel.outbound.sender import _build_post

        request = _build_post(coerce_outbound(content))
        assert request["msg_type"] == "post"
        assert json.loads(request["content"])["zh_cn"]["content"] == [
            [{"tag": "emotion", "emoji_type": expected}]
        ]


@pytest.mark.parametrize("text", ["help", "/help", "纠正为奶牛", "随便聊聊"])
def test_normal_feishu_group_chat_does_not_show_usage(tmp_path, monkeypatch, text):
    monkeypatch.setattr(BotStore, "proactive_enabled", lambda self, chat_id: False)
    sent, _ = run_mock_bot(
        tmp_path, monkeypatch, text=text, random_push_probability=0,
    )
    assert sent == []


def test_help_takes_priority_over_quoted_image_and_member_lookup(tmp_path, monkeypatch):
    sent, _ = run_mock_bot(
        tmp_path, monkeypatch, text="help", mentioned_bot=True, quoted_image=True,
        mentions=[SimpleNamespace(open_id="user-b", name="奶友乙", is_bot=False)],
        random_push_probability=0,
    )
    assert len(sent) == 1
    assert "可以这样玩" in sent[0][0]["fallback_text"]


@pytest.mark.parametrize("quoted", [False, True])
def test_unknown_text_with_image_keeps_image_workflow(tmp_path, monkeypatch, quoted):
    sent, _ = run_mock_bot(
        tmp_path, monkeypatch, text="识别一下", mentioned_bot=True,
        image=not quoted, quoted_image=quoted, random_push_probability=0,
    )
    assert len(sent) == 1
    assert "text" not in sent[0][0]
    assert "card" in sent[0][0]


def test_qq_help_unknown_commands_and_normal_chat(tmp_path, monkeypatch):
    monkeypatch.setattr("sys.argv", ["nailong-bot"])
    args = bot.parse_args()
    args.state_dir = tmp_path
    args.catalog_document_id = args.catalog_section_block_id = None
    args.random_push_probability = args.douyin_video_push_probability = 0
    store = BotStore(tmp_path)
    predictor = SerializedPredictor(SimpleNamespace(device="cpu", threshold=0.65))
    inference = bot.InferenceDispatcher(predictor)
    services = BackendServices(predictor, store, inference_dispatcher=inference)
    monkeypatch.setattr(BotStore, "proactive_enabled", lambda self, chat_id: False)
    monkeypatch.delenv("NAILONG_QWEN_URL", raising=False)

    async def exercise():
        adapter, calls = await mock_adapter()

        async def connect_events():
            cases = [
                ("GROUP_AT_MESSAGE_CREATE", "help", True, "奶龙玩法"),
                ("GROUP_AT_MESSAGE_CREATE", "/help", True, "奶龙玩法"),
                ("GROUP_AT_MESSAGE_CREATE", "", True, None),
                ("GROUP_AT_MESSAGE_CREATE", "", False, "奶龙玩法"),
                ("GROUP_AT_MESSAGE_CREATE", "你几岁", True, None),
                ("GROUP_AT_MESSAGE_CREATE", "你几岁", False, "奶龙玩法"),
                ("C2C_MESSAGE_CREATE", "帮助", True, "奶龙玩法"),
                ("C2C_MESSAGE_CREATE", "你几岁", True, "没认出这个指令"),
            ]
            for index, (event_type, text, chat, expected) in enumerate(cases):
                monkeypatch.setattr(bot, "choose_chat_reply", lambda choice=chat: choice)
                data = event(text, id=f"help-{index}")
                if event_type == "C2C_MESSAGE_CREATE":
                    data["content"] = text
                before = len(calls)
                await adapter.handle_event(event_type, data)
                messages = [p for path, p in calls[before:] if path.endswith("/messages")]
                assert len(messages) == 1
                assert messages[0]["msg_id"] == data["id"]
                if expected:
                    assert expected in reply_text(messages[0])
                else:
                    assert messages[0]["msg_type"] == 0
                    assert 0 < len(reply_text(messages[0])) <= 64
                    assert "\n" not in reply_text(messages[0])

            before = len(calls)
            for index, text in enumerate(["help", "纠正为奶牛", "随便聊聊"]):
                data = event(id=f"normal-{index}")
                data["content"] = text
                await adapter.handle_event("GROUP_MESSAGE_CREATE", data)
            assert len(calls) == before

        adapter.connect = connect_events
        try:
            await bot.run_adapter(args, adapter, services)
        finally:
            await adapter.close()

    asyncio.run(exercise())


@pytest.mark.parametrize("text,chat_type,quoted", [
    ("随机奶图", "group", True),
    (" 来张奶图 ", "p2p", False),
    ("来张随机奶图", "group", False),
])
def test_feishu_random_milk_request_returns_one_plain_image(
    tmp_path, monkeypatch, text, chat_type, quoted,
):
    sent, _ = run_mock_bot(
        tmp_path, monkeypatch, text=text, chat_type=chat_type, mentioned_bot=True,
        quoted_image=quoted, hdr_probability=1, random_push_probability=0,
        mentions=[SimpleNamespace(open_id="user-b", name="奶友乙", is_bot=False)],
    )
    assert len(sent) == 1
    content, options = sent[0]
    assert set(content) == {"image"}
    assert isinstance(content["image"]["source"], str)
    assert options == {"reply_to": "source-id"}


@pytest.mark.parametrize("seed_label", ["naiwa", "other"])
def test_qq_random_milk_request_uses_milk_gallery_and_handles_empty(
    tmp_path, monkeypatch, seed_label,
):
    monkeypatch.setattr("sys.argv", ["nailong-bot"])
    args = bot.parse_args()
    args.state_dir = tmp_path
    args.catalog_document_id = args.catalog_section_block_id = None
    args.random_push_probability = args.douyin_video_push_probability = 0
    store = BotStore(tmp_path)
    store.register_seed(image_bytes(), seed_label)
    predictor = SerializedPredictor(SimpleNamespace(device="cpu", threshold=0.65))

    async def exercise():
        adapter, calls = await mock_adapter()

        async def connect_events():
            for index, event_type in enumerate(("GROUP_AT_MESSAGE_CREATE", "C2C_MESSAGE_CREATE")):
                data = event("随机奶图", id=f"random-{index}")
                if event_type == "C2C_MESSAGE_CREATE":
                    data["content"] = "随机奶图"
                await adapter.handle_event(event_type, data)

        adapter.connect = connect_events
        try:
            await bot.run_adapter(args, adapter, BackendServices(predictor, store, None))
            messages = [payload for path, payload in calls if path.endswith("/messages")]
            assert len(messages) == 2
            assert [payload["msg_id"] for payload in messages] == ["random-0", "random-1"]
            if seed_label == "naiwa":
                assert all(payload["msg_type"] == 7 and "media" in payload for payload in messages)
            else:
                assert all("图库里还没有奶图" in reply_text(payload) for payload in messages)
        finally:
            await adapter.close()

    asyncio.run(exercise())


@pytest.mark.parametrize("generated,accepted", [
    ("奶龙听完天线都打结了！", True),
    ("我的大肚肚真的很酷酷，才不听你瞎说！", True),
    ("哦齁齁齁哈哈哈哈哈！旁边奶蛙都捧腹笑倒在荷叶上了", True),
    ("我可是奶蛙哦，哈哈哈哈哈", False),
    ("奶龙先啃口鸡腿！", False),
    ("我今年才四十二岁呢，奶龙先躺一会儿。", False),
    ("奶龙先躺一会儿。——语录档案", False),
])
def test_model_mention_line_uses_only_chat_content(monkeypatch, generated, accepted):
    from nailong_classifier.integrations import mention_chat

    async def model_post(self, url, *, headers, json):
        assert json["message"] == "你咋想的"
        assert "lines" in json and "source" not in json
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"text": generated})

    monkeypatch.setenv("NAILONG_QWEN_URL", "http://127.0.0.1/reply")
    monkeypatch.setenv("NAILONG_QWEN_TOKEN", "test")
    monkeypatch.setattr(mention_chat.httpx.AsyncClient, "post", model_post)
    reply = asyncio.run(mention_chat.mention_chat_reply("你咋想的", ""))
    assert bool(reply)
    assert (reply == generated) is accepted

@pytest.mark.parametrize("message,kind", [
    ("你是奶蛙吗", "_IDENTITY_LINES"),
    ("你是不是奶娃？", "_IDENTITY_LINES"),
    ("奶蛙手里有鸡腿吗", "_DRUMSTICK_OWNER_LINES"),
    ("奶蛙在干嘛", "_FROG_LINES"),
    ("🤔", "_REACTION_LINES"),
    ("奶龙饿了吗", "_DRAGON_FOOD_LINES"),
    ("🍗", "_DRAGON_FOOD_LINES"),
])
@pytest.mark.parametrize("online", [True, False])
def test_mention_role_lines_and_fallback(monkeypatch, message, kind, online):
    from nailong_classifier.integrations import mention_chat

    choices = {mention_chat.plain_line(s) for s in getattr(mention_chat, kind)}
    if online:
        async def model_post(self, url, *, headers, json):
            assert json["verbatim"] and 1 <= len(json["lines"]) <= 4
            assert set(json["lines"]) <= choices
            return SimpleNamespace(raise_for_status=lambda: None, json=lambda: {
                "text": "我可是奶蛙哦，小心鸡腿咬你！",
            })
        monkeypatch.setenv("NAILONG_QWEN_URL", "http://127.0.0.1/reply")
        monkeypatch.setenv("NAILONG_QWEN_TOKEN", "test")
        monkeypatch.setattr(mention_chat.httpx.AsyncClient, "post", model_post)
    else:
        monkeypatch.delenv("NAILONG_QWEN_URL", raising=False)
    reply = asyncio.run(mention_chat.mention_chat_reply(message, "奶蛙抢到了鸡腿"))
    assert reply in choices
    if kind == "_DRAGON_FOOD_LINES":
        assert "奶蛙" not in reply
    else:
        assert "鸡腿" not in reply
    if kind == "_IDENTITY_LINES":
        assert "我是奶龙" in reply


def test_banter_rotates_matching_lines_and_reuses_oldest(monkeypatch):
    from nailong_classifier.domain.group_banter import TOPICS
    from nailong_classifier.integrations.mention_chat import mention_chat_reply

    monkeypatch.delenv("NAILONG_QWEN_URL", raising=False)
    pool = next(set(t.replies) for t in TOPICS if "甩锅" in t.cues)
    history = []
    for _ in range(len(pool) + 1):
        reply = asyncio.run(mention_chat_reply("你别甩锅", "", tuple(history)))
        assert reply in pool and not reply.endswith(("。", ".", "．"))
        history.append(reply)
    assert set(history[:-1]) == pool
    assert history[-1] == history[0]


def test_related_play_invitation_then_chat(monkeypatch):
    from nailong_classifier.domain.group_banter import INVITATION_LINES, TOPICS
    from nailong_classifier.integrations.mention_chat import (
        mention_chat_reply,
        select_mention_reply,
    )

    monkeypatch.delenv("NAILONG_QWEN_URL", raising=False)
    topic = next(t for t in TOPICS if "玩什么" in t.cues)
    selected = asyncio.run(select_mention_reply("今天玩什么", ""))
    invite = selected.text
    assert (invite, selected.play) in {(item.text, item.play) for item in topic.invites}
    history = [invite]
    for _ in range(3):
        line = asyncio.run(mention_chat_reply("今天玩什么", "", tuple(history)))
        assert line in topic.replies and line not in INVITATION_LINES
        history.append(line)
    again = asyncio.run(mention_chat_reply("今天玩什么", "", tuple(history)))
    assert again in {item.text for item in topic.invites} and again != invite


@pytest.mark.parametrize("message", ["你只会敲木鱼吗", "你是不是只知道叠被子？"])
def test_replies_pick_up_group_members_words(monkeypatch, message):
    from nailong_classifier.integrations.mention_chat import mention_chat_reply

    monkeypatch.delenv("NAILONG_QWEN_URL", raising=False)
    reply = asyncio.run(mention_chat_reply(message, ""))
    assert ("敲木鱼" if "敲木鱼" in message else "叠被子") in reply


@pytest.mark.parametrize("text,want", [
    ("我反应过来了。", "我反应过来了"), ("我反应过来了... ", "我反应过来了"),
    ("第一句。然后呢？", "第一句。然后呢？"), ("你说「好。」", "你说「好」"),
])
def test_chat_trailing_periods(text, want):
    from nailong_classifier.integrations.mention_chat import plain_line

    assert plain_line(text) == want


@pytest.mark.parametrize("message,cue", [
    ("你的大肚肚怎么这么圆", "大肚肚"),
    ("暴暴龙又来了怎么办", "暴暴龙"),
    ("来一段奶蛙大笑", "奶蛙大笑"),
])
def test_classic_nailong_lines_and_naiwa_laugh_topics(monkeypatch, message, cue):
    from nailong_classifier.domain.group_banter import TOPICS
    from nailong_classifier.integrations.mention_chat import mention_chat_reply, plain_line

    monkeypatch.delenv("NAILONG_QWEN_URL", raising=False)
    topic = next(t for t in TOPICS if cue in t.cues)
    pool = {plain_line(line) for line in topic.replies}
    assert "" not in pool
    reply = asyncio.run(mention_chat_reply(message, ""))
    assert reply in pool


def test_all_mention_and_banter_lines_pass_plain_line():
    from nailong_classifier.domain.group_banter import TOPICS
    from nailong_classifier.integrations import mention_chat

    pools = [
        mention_chat._IDENTITY_LINES,
        mention_chat._FROG_LINES,
        mention_chat._DRAGON_FOOD_LINES,
        mention_chat._DRUMSTICK_OWNER_LINES,
        mention_chat._BANTER_LINES,
        mention_chat._REACTION_LINES,
        *(topic.replies for topic in TOPICS),
    ]
    for pool in pools:
        for line in pool:
            assert mention_chat.plain_line(line), f"line rejected by plain_line: {line!r}"


def test_feishu_invitation_draws_and_replay_stays_quiet(tmp_path, monkeypatch):
    monkeypatch.setattr(bot, "choose_chat_reply", lambda: True)
    monkeypatch.setattr(bot.secrets, "randbelow", lambda n: 0 if n == 3 else n - 1)
    monkeypatch.delenv("NAILONG_QWEN_URL", raising=False)
    args = dict(text="今天有点倒霉", mentioned_bot=True, random_push_probability=0)
    sent, _ = run_mock_bot(tmp_path, monkeypatch, **args)
    assert len(sent) == 2
    assert any(word in sent[0][0]["text"] for word in ("奶运", "奶签"))
    assert "今日奶运" in json.dumps(sent[1][0], ensure_ascii=False), sent[1][0]
    assert sent[0][1]["reply_to"] == "source-id"
    assert "user-a" in json.dumps(sent[1][0], ensure_ascii=False)
    replayed, _ = run_mock_bot(tmp_path, monkeypatch, **args)
    assert not replayed


def test_qq_group_blocks_invited_guess(tmp_path, monkeypatch):
    from test_entertainment import record

    from nailong_classifier.domain.group_banter import TOPICS, InvitedPlay
    from nailong_classifier.integrations.mention_chat import (
        MentionReply,
        select_mention_reply,
    )

    monkeypatch.delenv("NAILONG_QWEN_URL", raising=False)
    selected_no_guess = asyncio.run(select_mention_reply("今天玩什么", "", allow_guess=False))
    assert selected_no_guess.play is not InvitedPlay.GUESS

    monkeypatch.setattr("sys.argv", ["nailong-bot"])
    monkeypatch.setattr(bot, "choose_chat_reply", lambda: True)
    guess = next(i for t in TOPICS for i in t.invites if i.play is InvitedPlay.GUESS)

    async def select(*args, **kwargs):
        assert kwargs.get("allow_guess") is False
        return MentionReply(guess.text, guess.play)

    monkeypatch.setattr(bot, "select_mention_reply", select)
    args = bot.parse_args()
    args.state_dir = tmp_path
    args.catalog_document_id = args.catalog_section_block_id = None
    store = BotStore(tmp_path)
    record(store, image_bytes(), label="naiwa", message_id="bot:v1:qq:qq-main:message:seed")
    predictor = SerializedPredictor(SimpleNamespace(device="cpu", threshold=0.65))
    services = BackendServices(
        predictor, store, inference_dispatcher=bot.InferenceDispatcher(predictor),
    )

    async def exercise():
        adapter, calls = await mock_adapter()

        async def connect():
            data = event("玩什么", id="first")
            kind = "GROUP_AT_MESSAGE_CREATE"
            chat_id = adapter.normalize_message(kind, data).chat_id
            before = len(calls)
            await adapter.handle_event(kind, data)
            sent = [payload for path, payload in calls[before:] if path.endswith("/messages")]
            assert len(sent) == 1
            assert reply_text(sent[0]) == guess.text
            assert not any(m.get("media") for m in sent)
            assert store.open_guess_round(chat_id=chat_id) is None

        adapter.connect = connect
        try:
            await bot.run_adapter(args, adapter, services)
        finally:
            await adapter.close()

    asyncio.run(exercise())
