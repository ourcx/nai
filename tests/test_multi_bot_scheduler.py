from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from nailong_classifier.adapters.base import IdentityScope, SendError, SendResult
from nailong_classifier.adapters.config import AdapterConfig
from nailong_classifier.application.dispatch import DeliveryGateway, SpeechDispatcher
from nailong_classifier.application.multi_bot import (
    BotDescriptor,
    BotHealth,
    BotRole,
    MultiBotOrchestrator,
)
from nailong_classifier.application.work_scheduler import (
    CircuitState,
    LaneConfig,
    LaneStats,
    OverloadPolicy,
    TaskContext,
    WorkOutcome,
    WorkPriority,
    WorkScheduler,
)


def test_work_scheduler_priority_ordering() -> None:
    async def exercise() -> list[str]:
        gate = asyncio.Event()
        started = asyncio.Event()
        order: list[str] = []

        async def blocker(_ctx: TaskContext) -> str:
            started.set()
            await gate.wait()
            order.append("blocker")
            return "blocker"

        async def record(ctx: TaskContext) -> str:
            order.append(str(ctx.job))
            return str(ctx.job)

        async with WorkScheduler(
            {"main": LaneConfig(concurrency=1, queue_capacity=8, timeout=5.0)}
        ) as scheduler:
            t0 = asyncio.create_task(
                scheduler.submit("main", blocker, TaskContext(job="blocker", chat="c0"))
            )
            await started.wait()

            t_low = asyncio.create_task(
                scheduler.submit(
                    "main",
                    record,
                    TaskContext(job="low", chat="c1"),
                    priority=WorkPriority.LOW,
                )
            )
            t_norm = asyncio.create_task(
                scheduler.submit(
                    "main",
                    record,
                    TaskContext(job="normal", chat="c2"),
                    priority=WorkPriority.NORMAL,
                )
            )
            t_high = asyncio.create_task(
                scheduler.submit(
                    "main",
                    record,
                    TaskContext(job="high", chat="c3"),
                    priority=WorkPriority.HIGH,
                )
            )
            await asyncio.sleep(0)
            gate.set()
            results = await asyncio.gather(t0, t_low, t_norm, t_high)
            assert all(r.ok for r in results)
        return order

    assert asyncio.run(exercise()) == ["blocker", "high", "normal", "low"]


def test_work_scheduler_per_chat_fair_round_robin() -> None:
    async def exercise() -> list[str]:
        gate = asyncio.Event()
        started = asyncio.Event()
        order: list[str] = []

        async def blocker(_ctx: TaskContext) -> None:
            started.set()
            await gate.wait()

        async def record(ctx: TaskContext) -> str:
            order.append(str(ctx.job))
            return str(ctx.job)

        async with WorkScheduler(
            {"fair": LaneConfig(concurrency=1, queue_capacity=10, timeout=5.0)}
        ) as scheduler:
            t0 = asyncio.create_task(
                scheduler.submit("fair", blocker, TaskContext(job="block", chat="init"))
            )
            await started.wait()

            # Chat A floods 3 tasks before Chat B and Chat C submit 1 each.
            tasks = [
                asyncio.create_task(
                    scheduler.submit("fair", record, TaskContext(job="A1", chat="chat-a"))
                ),
                asyncio.create_task(
                    scheduler.submit("fair", record, TaskContext(job="A2", chat="chat-a"))
                ),
                asyncio.create_task(
                    scheduler.submit("fair", record, TaskContext(job="A3", chat="chat-a"))
                ),
                asyncio.create_task(
                    scheduler.submit("fair", record, TaskContext(job="B1", chat="chat-b"))
                ),
                asyncio.create_task(
                    scheduler.submit("fair", record, TaskContext(job="C1", chat="chat-c"))
                ),
            ]
            await asyncio.sleep(0)
            gate.set()
            results = await asyncio.gather(t0, *tasks)
            assert all(r.ok for r in results)
        return order

    assert asyncio.run(exercise()) == ["A1", "B1", "C1", "A2", "A3"]


def test_work_scheduler_stats_snapshot_and_circuit_breaker() -> None:
    async def exercise() -> None:
        gate = asyncio.Event()
        started = asyncio.Event()

        async def slow(_ctx: TaskContext) -> str:
            started.set()
            await gate.wait()
            return "ok"

        async def boom(_ctx: TaskContext) -> None:
            raise RuntimeError("boom")

        async def hang(_ctx: TaskContext) -> None:
            await asyncio.sleep(1.0)

        scheduler = WorkScheduler(
            {
                "work": LaneConfig(
                    concurrency=1,
                    queue_capacity=1,
                    timeout=0.05,
                    overload_policy=OverloadPolicy.DEGRADE_TEXT,
                    circuit_failure_threshold=2,
                    circuit_reset_timeout=0.05,
                ),
                "proactive": LaneConfig(
                    concurrency=1,
                    queue_capacity=2,
                    timeout=1.0,
                    overload_policy=OverloadPolicy.DROP,
                    default_priority=WorkPriority.LOW,
                ),
            }
        )
        await scheduler.start()
        try:
            # Verify active & queued stats + queue_full degradation
            t_active = asyncio.create_task(
                scheduler.submit("work", slow, TaskContext(job="slow", chat="c1"))
            )
            await started.wait()
            t_queued = asyncio.create_task(
                scheduler.submit(
                    "work",
                    lambda _c: asyncio.sleep(0, result="q"),
                    TaskContext(job="q", chat="c2"),
                )
            )
            await asyncio.sleep(0)

            mid = scheduler.lane_stats("work")
            assert isinstance(mid, LaneStats)
            assert mid.active == 1
            assert mid.queued == 1
            assert mid.circuit_open is False

            overflow = await scheduler.submit(
                "work", lambda _c: asyncio.sleep(0), TaskContext(job="overflow", chat="c3")
            )
            assert overflow.outcome is WorkOutcome.DEGRADE_TEXT
            assert overflow.reason == "queue_full"

            gate.set()
            res_active, res_queued = await asyncio.gather(t_active, t_queued)
            assert res_active.ok and res_queued.ok

            # Trigger timeout + error -> opens circuit breaker (threshold=2)
            r_timeout = await scheduler.submit("work", hang, TaskContext(job="hang", chat="c1"))
            assert r_timeout.outcome is WorkOutcome.TIMEOUT
            r_fail = await scheduler.submit("work", boom, TaskContext(job="boom", chat="c1"))
            assert r_fail.outcome is WorkOutcome.FAILED

            r_open = await scheduler.submit(
                "work", lambda _c: asyncio.sleep(0), TaskContext(job="blocked", chat="c1")
            )
            assert r_open.outcome is WorkOutcome.DEGRADE_TEXT
            assert r_open.reason == "circuit_open"

            snap = scheduler.snapshot()
            work_stats = snap["work"]
            assert work_stats.completed == 2
            assert work_stats.failed == 2
            assert work_stats.timed_out == 1
            assert work_stats.degraded == 2
            assert work_stats.circuit_open is True
            assert work_stats.circuit_state is CircuitState.OPEN
            # JSON serializable
            encoded = json.dumps({k: v.to_dict() for k, v in snap.items()})
            assert '"circuit_open": true' in encoded
        finally:
            await scheduler.close()

    asyncio.run(exercise())


def test_delivery_gateway_and_speech_dispatcher_snapshots() -> None:
    async def exercise() -> None:
        class FakeAdapter:
            scope = IdentityScope("feishu", "main")

            async def send(self, chat_id: str, content: dict, options=None) -> SendResult:
                if content.get("fail"):
                    return SendResult(False, error=SendError("unknown", "nope"))
                return SendResult(True, message_id="m1")

            async def update_card(self, message_id: str, card: dict) -> SendResult:
                return SendResult(True, message_id=message_id)

        gw = DeliveryGateway(FakeAdapter(), concurrency=4)
        await gw.send("c1", {"text": "hi"})
        await gw.send("c1", {"fail": True})
        await gw.update_card("m1", {"card": {}})

        snap = gw.snapshot()
        assert snap["instance_id"] == "main"
        assert snap["platform"] == "feishu"
        assert snap["capacity"] == 4
        assert snap["available_permits"] == 4
        assert snap["in_flight"] == 0
        assert snap["sent_total"] == 2
        assert snap["failed_total"] == 1

        speech = SpeechDispatcher(SimpleNamespace(), queue_capacity=2)
        s_snap = speech.snapshot()
        assert s_snap["closed"] is False
        assert s_snap["busy"] is False
        assert set(s_snap["voices"].keys()) == {"nailong", "naiwa", "nainiang"}
        assert s_snap["voices"]["nailong"]["circuit_open"] is False

    asyncio.run(exercise())


def test_multi_bot_select_routing_health_and_fallback() -> None:
    orch = MultiBotOrchestrator(degrade_threshold=2)
    orch.register(
        BotDescriptor(
            instance_id="fs-main",
            platform="feishu",
            role=BotRole.PRIMARY,
            capabilities=frozenset({"chat", "card"}),
            weight=1,
            max_concurrency=2,
        )
    )
    orch.register(
        BotDescriptor(
            instance_id="fs-helper-a",
            platform="feishu",
            role=BotRole.AUXILIARY,
            capabilities=frozenset({"image", "broadcast"}),
            weight=1,
            max_concurrency=2,
        )
    )
    orch.register(
        BotDescriptor(
            instance_id="fs-helper-b",
            platform="feishu",
            role=BotRole.AUXILIARY,
            capabilities=frozenset({"image", "voice"}),
            weight=3,
            max_concurrency=4,
        )
    )
    orch.register(
        BotDescriptor(
            instance_id="qq-main",
            platform="qq",
            role=BotRole.PRIMARY,
            capabilities=frozenset({"chat"}),
            weight=1,
            max_concurrency=2,
        )
    )

    # Preferred healthy bot is selected
    picked = orch.select_bot("feishu", capability="image", preferred_id="fs-helper-a")
    assert picked is not None and picked.instance_id == "fs-helper-a"

    # Simulate load on helper-a; least-loaded selects helper-b
    orch._bots["fs-helper-a"].in_flight = 1
    picked = orch.select_bot("feishu", capability="image")
    assert picked is not None and picked.instance_id == "fs-helper-b"

    # Degrading preferred_id falls back gracefully to healthy peer
    orch.mark_degraded("fs-helper-a", "rate_limited")
    picked = orch.select_bot("feishu", capability="image", preferred_id="fs-helper-a")
    assert picked is not None and picked.instance_id == "fs-helper-b"

    # Stopping helper-b falls back to degraded helper-a when allow_degraded=True, else None
    orch.mark_stopped("fs-helper-b", "shutdown")
    picked = orch.select_bot("feishu", capability="image", allow_degraded=True)
    assert picked is not None and picked.instance_id == "fs-helper-a"
    assert orch.select_bot("feishu", capability="image", allow_degraded=False) is None

    # Platform isolation
    qq_bot = orch.select_bot("qq", capability="chat")
    assert qq_bot is not None and qq_bot.instance_id == "qq-main"

    # AdapterConfig bridge
    cfg = AdapterConfig(
        "aux-1",
        "feishu",
        {
            "role": "auxiliary",
            "capabilities": ["voice", "image"],
            "weight": 2,
            "max_concurrency": 3,
        },
    )
    desc = BotDescriptor.from_adapter_config(cfg)
    assert desc.role is BotRole.AUXILIARY
    assert desc.capabilities == frozenset({"voice", "image"})
    assert desc.weight == 2
    assert desc.max_concurrency == 3


def test_multi_bot_dispatch_auxiliary_isolation_concurrency_and_timeout() -> None:
    async def exercise() -> None:
        orch = MultiBotOrchestrator(degrade_threshold=2, default_auxiliary_timeout=0.5)
        orch.register(
            BotDescriptor(
                instance_id="primary-1",
                platform="feishu",
                role=BotRole.PRIMARY,
                capabilities=frozenset({"broadcast"}),
            ),
            adapter=SimpleNamespace(name="primary-adapter"),
        )
        orch.register(
            BotDescriptor(
                instance_id="aux-img",
                platform="feishu",
                role=BotRole.AUXILIARY,
                capabilities=frozenset({"image"}),
                max_concurrency=1,
            ),
            adapter=SimpleNamespace(name="aux-adapter"),
        )

        # 1) Normal success
        res = await orch.dispatch_auxiliary(
            "image",
            lambda desc, adapter: asyncio.sleep(0, result=f"{desc.instance_id}:{adapter.name}"),
        )
        assert res.ok is True
        assert res.instance_id == "aux-img"
        assert res.value == "aux-img:aux-adapter"

        # 2) Bounded concurrency: second concurrent call times out waiting for slot
        gate = asyncio.Event()
        entered = asyncio.Event()

        async def hold(_desc, _adapter) -> str:
            entered.set()
            await gate.wait()
            return "done"

        first_task = asyncio.create_task(orch.dispatch_auxiliary("image", hold, timeout=1.0))
        await entered.wait()
        limited = await orch.dispatch_auxiliary(
            "image",
            lambda _d, _a: asyncio.sleep(0, result="never"),
            timeout=0.05,
        )
        assert limited.ok is False
        assert limited.reason == "concurrency_limited"
        gate.set()
        assert (await first_task).ok is True

        # 3) Timeout + exception degrade auxiliary bot without raising
        timed_out = await orch.dispatch_auxiliary(
            "image",
            lambda _d, _a: asyncio.sleep(0.5),
            timeout=0.03,
        )
        assert timed_out.ok is False
        assert timed_out.reason == "timeout"

        async def explode(_d, _a) -> None:
            raise RuntimeError("helper crashed")

        errored = await orch.dispatch_auxiliary("image", explode)
        assert errored.ok is False
        assert errored.reason == "error"
        assert isinstance(errored.error, RuntimeError)

        # Two consecutive failures reached degrade_threshold=2 -> DEGRADED
        snap = orch.health_snapshot()
        assert snap["bots"]["aux-img"]["health"] == BotHealth.DEGRADED.value
        assert snap["overall"] == BotHealth.DEGRADED.value

        # Subsequent success recovers DEGRADED -> HEALTHY
        recovered = await orch.dispatch_auxiliary(
            "image", lambda _d, _a: asyncio.sleep(0, result="back")
        )
        assert recovered.ok is True
        assert orch.health_snapshot()["bots"]["aux-img"]["health"] == BotHealth.HEALTHY.value

        # 4) Missing capability -> no_available_bot, or fallback_to_primary=True
        none_res = await orch.dispatch_auxiliary(
            "broadcast", lambda _d, _a: asyncio.sleep(0, result="x")
        )
        assert none_res.ok is False
        assert none_res.reason == "no_available_bot"

        fb_res = await orch.dispatch_auxiliary(
            "broadcast",
            lambda desc, _a: asyncio.sleep(0, result=desc.instance_id),
            fallback_to_primary=True,
        )
        assert fb_res.ok is True
        assert fb_res.instance_id == "primary-1"
        assert fb_res.value == "primary-1"

    asyncio.run(exercise())


def test_multi_bot_supervision_isolates_auxiliary_crash_and_closes_all() -> None:
    async def exercise() -> None:
        closed: list[str] = []
        primary_finished = False

        class FakeAdapter:
            def __init__(self, name: str, *, fail_close: bool = False) -> None:
                self.name = name
                self.fail_close = fail_close

            async def close(self) -> None:
                closed.append(self.name)
                if self.fail_close:
                    raise RuntimeError("close error")

        async def aux_crash() -> None:
            await asyncio.sleep(0.01)
            raise RuntimeError("aux died")

        async def primary_ok() -> None:
            nonlocal primary_finished
            await asyncio.sleep(0.05)
            primary_finished = True

        orch = MultiBotOrchestrator()
        orch.register(
            BotDescriptor("feishu-primary", "feishu", role=BotRole.PRIMARY),
            adapter=FakeAdapter("feishu-primary", fail_close=True),
            runner=primary_ok,
        )
        orch.register(
            BotDescriptor("feishu-aux", "feishu", role=BotRole.AUXILIARY),
            adapter=FakeAdapter("feishu-aux"),
            runner=aux_crash,
        )

        # Auxiliary crash must NOT abort primary bot
        await orch.run_all(isolate_auxiliary=True)
        assert primary_finished is True
        assert set(closed) == {"feishu-primary", "feishu-aux"}

        # Health snapshot with scheduler attached
        scheduler = WorkScheduler({"default": LaneConfig(1, 2, 1.0)})
        snap = orch.health_snapshot(scheduler=scheduler)
        assert snap["overall"] == BotHealth.STOPPED.value
        assert snap["counts"]["total"] == 2
        assert "default" in snap["lanes"]
        json.dumps(snap)

    asyncio.run(exercise())


def test_multi_bot_primary_crash_propagates_and_still_closes_adapters() -> None:
    async def exercise() -> None:
        closed: list[str] = []

        class FakeAdapter:
            def __init__(self, name: str) -> None:
                self.name = name

            async def close(self) -> None:
                closed.append(self.name)

        async def primary_fail() -> None:
            raise RuntimeError("primary boom")

        async def other_wait() -> None:
            await asyncio.Event().wait()

        orch = MultiBotOrchestrator()
        orch.register(
            BotDescriptor("p1", "feishu", role=BotRole.PRIMARY),
            adapter=FakeAdapter("p1"),
            runner=primary_fail,
        )
        orch.register(
            BotDescriptor("p2", "qq", role=BotRole.PRIMARY),
            adapter=FakeAdapter("p2"),
            runner=other_wait,
        )

        with pytest.raises(RuntimeError, match="primary boom"):
            await orch.run_all()
        assert set(closed) == {"p1", "p2"}

    asyncio.run(exercise())
