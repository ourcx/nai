from __future__ import annotations

import asyncio
import logging
from types import SimpleNamespace

import pytest

import nailong_classifier.adapters.feishu as feishu
import nailong_classifier.application.bot as bot
from nailong_classifier.adapters.base import ErrorCode, IdentityScope, SendError
from nailong_classifier.adapters.feishu_process import ProcessFeishuAdapter
from nailong_classifier.application.inference_dispatch import InferenceDispatcher
from nailong_classifier.application.services import BackendServices, SerializedPredictor
from nailong_classifier.domain.milk_kinship import (
    KINSHIP_DIALOGUES,
    KINSHIP_QUOTE_DIALOGUES,
    pick_milk_kinship_dialogue,
)
from nailong_classifier.persistence.storage import BotStore

EVENT_TYPE = "im.chat.member.user.added_v1"


def run_welcomes(
    tmp_path, monkeypatch, events, *, legacy=False, lookup="李雷",
    send_outcomes=(True,), concurrent=False, proactive=True,
):
    """假 SDK 注入原始事件，走真实归一化、父进程 ACK 与共享欢迎业务。"""
    sent, lookups, acknowledgements = [], [], []
    scope = IdentityScope("feishu", "welcome-test", legacy=legacy)
    store = BotStore(tmp_path)
    if not proactive:
        chat_id = scope.key("chat", "chat")
        store.record_chat(chat_id, "group")
        store.set_proactive_enabled(chat_id, False)
    monkeypatch.setattr(
        bot, "milk_name_options",
        lambda name, **_: iter((f"奶蛙最爱的 {bot.milk_nickname_variants(name)[0]}",)),
    )

    class Channel:
        client = SimpleNamespace()

        def __init__(self, **kwargs):
            self.raw_handlers = {}

        def on(self, event, handler):
            pass

        def on_raw_event(self, event, handler):
            self.raw_handlers[event] = handler

        async def connect(self):
            callback = self.raw_handlers[EVENT_TYPE]
            if concurrent:
                await asyncio.gather(*(callback(event) for event in events))
            else:
                for event in events:
                    await callback(event)

        async def send(self, chat_id, content, options=None):
            sent.append((chat_id, content))
            outcome = send_outcomes[min(len(sent) - 1, len(send_outcomes) - 1)]
            if isinstance(outcome, Exception):
                raise outcome
            if isinstance(outcome, SendError):
                return SimpleNamespace(success=False, message_id=None, error=outcome)
            return SimpleNamespace(
                success=outcome, message_id="welcome-response" if outcome else None,
                error=None if outcome else SendError("test_failure", "private error details"),
            )

        async def get_chat_members(self, chat_id, **kwargs):
            return []

        async def upload_media(self, source, *, kind):
            assert kind == "image"
            assert source.path.endswith("card-banner-milk-kinship.png")
            return "img_v3_test_kinship_banner"

    monkeypatch.setattr(feishu, "FeishuChannel", Channel)
    monkeypatch.setattr("sys.argv", ["nailong-bot"])
    args = bot.parse_args()
    args.state_dir = tmp_path
    args.catalog_document_id = args.catalog_section_block_id = None
    args.random_push_probability = args.douyin_video_push_probability = 0
    args.douyin_cookie_file = None
    predictor = SerializedPredictor(SimpleNamespace(device="cpu", threshold=0.65))
    inference = InferenceDispatcher(predictor)
    services = BackendServices(predictor, store, inference_dispatcher=inference)

    async def exercise():
        sdk = feishu.FeishuAdapter(scope, app_id="dummy", app_secret="dummy")
        parent = ProcessFeishuAdapter(scope, app_id="dummy", app_secret="dummy")

        async def resolve(raw_id, *, fallback):
            lookups.append(raw_id)
            if isinstance(lookup, Exception):
                raise lookup
            return lookup or fallback

        async def resolve_real_name(raw_id):
            lookups.append(raw_id)
            return "李雷" if raw_id == "ou_inviter" else None

        async def acknowledge(frame):
            acknowledgements.append(frame)

        async def rpc(method, *args, **kwargs):
            return await getattr(sdk, method)(*args, **kwargs)

        async def forward(payload):
            await parent._dispatch("test-event", "members_added", payload)

        sdk.contacts.resolve = resolve
        sdk.contacts.resolve_real_name = resolve_real_name
        sdk.on("members_added", forward)
        parent._rpc = rpc
        parent._send = acknowledge
        try:
            await bot.run_adapter(args, parent, services)
        finally:
            await inference.close()
        # 所有平台调用都已替换为本地假 SDK，不启动真实 worker 或访问网络。
        assert parent._process is None

    asyncio.run(exercise())
    return store, scope, sent, lookups, acknowledgements


@pytest.mark.parametrize("legacy", [False, True])
@pytest.mark.parametrize("envelope", [False, True])
def test_member_events_welcome_nested_ids_missing_names_and_deduplicate(
    tmp_path, monkeypatch, caplog, legacy, envelope,
):
    caplog.set_level(logging.INFO)
    data = {
        "chat_id": "private-chat",
        "users": [
            {"user_id": {"open_id": "private-a", "user_id": "different-id"}, "name": "王小明"},
            {"user_id": {"open_id": "private-b"}},
            {"open_id": "private-c", "name": " 张雪奶 "},
            {"user_id": "private-d", "name": "赵小李"},
            {"user_id": {"open_id": "private-a"}, "name": "重复昵称"},
            {"user_id": {"union_id": "wrong-id"}, "name": "无效"},
            None,
        ],
    }
    event = {"event": data} if envelope else data
    store, scope, sent, lookups, acks = run_welcomes(
        tmp_path, monkeypatch, [event, event], legacy=legacy,
    )
    assert lookups == ["private-b"]
    assert len(sent) == 1
    assert sent[0][0] == "private-chat"
    text = sent[0][1]["text"]
    assert "王小明→奶蛙最爱的 奶小明" in text
    assert "李雷→奶蛙最爱的 奶雷" in text
    assert "张雪奶→奶蛙最爱的 张雪奶" in text
    assert "赵小李→奶蛙最爱的 奶小李" in text
    assert "重复昵称" not in text
    for raw_id, name in [("private-a", "王小明"), ("private-b", "李雷")]:
        assert store.milk_family_member(scope.key("user", raw_id)).display_name == name
        assert store.milk_name_for_user(scope.key("user", raw_id)).milk_name == (
            f"奶蛙最爱的 {bot.milk_nickname_variants(name)[0]}"
        )
    assert len(acks) == 2
    assert all(frame == ("ack", "test-event") for frame in acks)
    assert "Feishu member event received" in caplog.text
    assert "members=4 missing_names=1" in caplog.text
    assert "Milk name welcome sent" in caplog.text
    assert "reason=no_new_members" in caplog.text
    assert all(value not in caplog.text for value in ("private-chat", "private-a", "王小明"))

    # 服务重启后成功记录仍然生效，不能给同一个人再发一次。
    assert not BotStore(tmp_path).claim_milk_name_welcome(
        scope.key("chat", "private-chat"), scope.key("user", "private-a")
    )


@pytest.mark.parametrize("lookup", ["", RuntimeError("private lookup error"), "   "])
def test_missing_contact_permissions_still_welcome_newcomer(tmp_path, monkeypatch, lookup):
    event = {"event": {"chat_id": "chat", "users": [{"user_id": {"open_id": "user"}}]}}
    store, scope, sent, _, _ = run_welcomes(tmp_path, monkeypatch, [event], lookup=lookup)
    assert sent[0][1]["text"] == "新奶友「新朋友」进群，奶名已定：奶蛙最爱的 奶朋友。"
    assert store.milk_family_member(scope.key("user", "user")).display_name == "新朋友"


@pytest.mark.parametrize("failure", [False, RuntimeError("private send error")])
def test_failed_batch_welcome_can_retry_without_rewelcoming_successes(
    tmp_path, monkeypatch, caplog, failure,
):
    caplog.set_level(logging.INFO)

    def newcomer(user, name):
        return {"user_id": {"open_id": user}, "name": name}

    first = {"event": {"chat_id": "chat", "users": [newcomer("old", "王小明")]}}
    batch = {"event": {"chat_id": "chat", "users": [
        newcomer("old", "王小明"), newcomer("new-a", "李雷"), newcomer("new-b", "赵小李"),
    ]}}
    _, _, sent, _, acks = run_welcomes(
        tmp_path, monkeypatch, [first, batch, batch, batch],
        send_outcomes=(True, failure, True),
    )
    assert len(sent) == 3
    assert "王小明" in sent[0][1]["text"]
    assert "王小明" not in sent[1][1]["text"]
    assert sent[1][1] == sent[2][1]
    assert "李雷→奶蛙最爱的 奶雷" in sent[2][1]["text"]
    assert "赵小李→奶蛙最爱的 奶小李" in sent[2][1]["text"]
    assert len(acks) == 4
    assert "private send error" not in caplog.text
    assert "private error details" not in caplog.text


def test_concurrent_duplicate_member_events_send_one_welcome(tmp_path, monkeypatch):
    event = {"event": {"chat_id": "chat", "users": [{"open_id": "user", "name": "王小明"}]}}
    _, _, sent, _, acks = run_welcomes(
        tmp_path, monkeypatch, [event, event, event], concurrent=True,
    )
    assert len(sent) == 1
    assert len(acks) == 3


def test_invited_newcomers_form_kinships_and_get_both_blessings(tmp_path, monkeypatch):
    event = {"event": {
        "chat_id": "chat",
        "operator_id": {"open_id": "ou_inviter", "user_id": "different-id"},
        "users": [
            {"user_id": {"open_id": "ou_guest"}, "name": "王小明"},
            {"user_id": {"open_id": "ou_guest2"}, "name": "小红"},
        ],
    }}
    store, scope, sent, lookups, _ = run_welcomes(
        tmp_path, monkeypatch, [event, event],
        send_outcomes=(SendError(ErrorCode.SEND_TIMEOUT), True),
    )
    assert len(sent) == 2
    assert sent[0] == sent[1]
    assert lookups == ["ou_inviter", "ou_inviter"]
    content = sent[1][1]
    card = content["card"]
    saved_names = [store.milk_name_for_user(scope.key("user", user)).milk_name
                   for user in ("ou_guest", "ou_guest2")]
    inviter_milk = store.milk_name_for_user(scope.key("user", "ou_inviter")).milk_name
    banner, body = card["body"]["elements"]
    assert banner["img_key"] == "img_v3_test_kinship_banner"
    elements = body["elements"]
    title = elements[0]["columns"][0]["elements"][0]
    assert title["content"] == "**奶亲见证**"
    assert elements[1] == {"tag": "markdown", "text_size": "heading", "content": "**结奶亲啦！**"}
    assert elements[2]["text"]["content"] == f"邀请人  李雷（奶名：{inviter_milk}）"
    assert elements[3]["text"]["content"] == (
        f"新奶友  王小明（奶名：{saved_names[0]}）、小红（奶名：{saved_names[1]}）"
    )
    lines = [item["content"] for item in elements[2:] if item["tag"] == "markdown"]
    nailong, naiwa = pick_milk_kinship_dialogue(
        scope.key("chat", "chat"), scope.key("user", "ou_inviter"),
        [scope.key("user", user) for user in ("ou_guest", "ou_guest2")],
    )
    assert lines == [
        f"**奶龙**　{nailong}",
        f"**奶蛙**　{naiwa}",
    ]


def test_kinship_speech_reads_real_names_and_milk_names():
    spoken = bot.format_milk_kinship_speech(
        ("李雷", "奶雷"), [("王小明", "奶小明")], "我来盖章！",
    )
    assert spoken == "结奶亲啦！邀请人李雷，奶名奶雷。新奶友王小明，奶名奶小明。我来盖章！"


def test_kinship_card_rejection_falls_back_to_text_once(tmp_path, monkeypatch):
    event = {"chat_id": "chat", "operator_id": {"open_id": "ou_inviter"},
             "users": [{"open_id": "ou_guest", "name": "王小明"}]}
    _, _, sent, _, _ = run_welcomes(
        tmp_path, monkeypatch, [event, event],
        send_outcomes=(SendError(ErrorCode.NOT_SUPPORTED), True),
    )
    assert len(sent) == 2
    assert "card" in sent[0][1]
    assert "结奶亲啦" in sent[1][1]["text"]
    for line in sent[0][1]["card"]["body"]["elements"][1]["elements"][-2:]:
        assert line["content"].split("　", 1)[1] in sent[1][1]["text"]


def test_kinship_dialogues_draw_from_both_libraries():
    pool = KINSHIP_DIALOGUES + KINSHIP_QUOTE_DIALOGUES
    assert len(set(pool)) == len(pool) >= 100
    assert KINSHIP_QUOTE_DIALOGUES
    drawn = {pick_milk_kinship_dialogue("chat", "inviter", [str(i)]) for i in range(1500)}
    assert drawn == set(pool)
    assert pick_milk_kinship_dialogue("chat", "inviter", ["a", "b"]) == (
        pick_milk_kinship_dialogue("chat", "inviter", ["b", "a"])
    )


@pytest.mark.parametrize("operator", [None, {"open_id": "ou_guest"}, {"user_id": "internal-id"}])
def test_join_without_distinct_inviter_keeps_normal_welcome(tmp_path, monkeypatch, operator):
    event = {"chat_id": "chat", "operator_id": operator,
             "users": [{"open_id": "ou_guest", "name": "王小明"}]}
    store, _, sent, lookups, _ = run_welcomes(tmp_path, monkeypatch, [event])
    assert len(sent) == 1
    assert "结奶亲" not in sent[0][1]["text"]
    assert not lookups
    with store._connect() as connection:
        assert connection.execute("SELECT COUNT(*) FROM milk_kinships").fetchone()[0] == 0


def test_quiet_group_records_first_inviter_without_sending_blessings(tmp_path, monkeypatch):
    event = {"chat_id": "chat", "operator_id": {"open_id": "ou_inviter"},
             "users": [{"open_id": "ou_guest", "name": "王小明"}]}
    rejoin = {**event, "operator_id": {"open_id": "ou_other"}}
    store, scope, sent, _, _ = run_welcomes(
        tmp_path, monkeypatch, [event, event, rejoin], proactive=False,
    )
    assert not sent
    with BotStore(tmp_path)._connect() as connection:
        rows = connection.execute("SELECT * FROM milk_kinships").fetchall()
    assert len(rows) == 1
    assert rows[0]["inviter_hash"] == store.identity_hash(scope.key("user", "ou_inviter"))
    assert rows[0]["newcomer_hash"] == store.identity_hash(scope.key("user", "ou_guest"))


def test_newcomer_names_use_random_factory_and_same_nicknames_still_stay_unique(
    tmp_path, monkeypatch,
):
    event = {"event": {"chat_id": "chat", "users": [
        {"open_id": "first", "name": "韩婉清"},
        {"open_id": "second", "name": "韩婉清"},
    ]}}
    store, scope, sent, _, _ = run_welcomes(
        tmp_path, monkeypatch, [event, event],
    )
    first = store.milk_name_for_user(scope.key("user", "first"))
    second = store.milk_name_for_user(scope.key("user", "second"))
    assert len(sent) == 1
    assert "奶蛙最爱的 奶婉清" in {first.milk_name, second.milk_name}
    assert first.milk_name != second.milk_name
    assert first.original_name == second.original_name == "韩婉清"


@pytest.mark.parametrize("event", [
    None,
    {"event": None},
    {"event": {"chat_id": "", "users": []}},
    {"event": {"chat_id": "chat", "users": {}}},
    {"event": {"chat_id": "chat", "users": [None, {"name": "无身份"}]}},
    {"event": {"chat_id": "chat", "users": []}},
])
def test_malformed_or_empty_member_events_are_diagnosed_without_sending(
    tmp_path, monkeypatch, caplog, event,
):
    caplog.set_level(logging.INFO)
    _, _, sent, lookups, _ = run_welcomes(tmp_path, monkeypatch, [event])
    assert not sent
    assert not lookups
    assert "Feishu member event received" in caplog.text
