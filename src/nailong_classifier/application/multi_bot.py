from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable, Iterable, Mapping
from contextlib import suppress
from dataclasses import dataclass, field
from enum import StrEnum
from typing import TYPE_CHECKING, Any, Generic, TypeVar

if TYPE_CHECKING:
    from ..adapters.config import AdapterConfig
    from .dispatch import SpeechDispatcher
    from .work_scheduler import WorkScheduler

LOGGER = logging.getLogger(__name__)

T = TypeVar("T")
BotRunner = Callable[[], Awaitable[None]]
AuxiliaryFn = Callable[["BotDescriptor", Any], Awaitable[T]]


class BotRole(StrEnum):
    """Role of a managed bot instance inside the gateway."""

    PRIMARY = "primary"
    AUXILIARY = "auxiliary"


class BotHealth(StrEnum):
    """Observed runtime health of a managed bot instance."""

    HEALTHY = "healthy"
    DEGRADED = "degraded"
    STOPPED = "stopped"


@dataclass(frozen=True)
class BotDescriptor:
    """Immutable metadata describing a primary or auxiliary bot instance."""

    instance_id: str
    platform: str
    role: BotRole = BotRole.PRIMARY
    capabilities: frozenset[str] = field(default_factory=frozenset)
    weight: int = 1
    max_concurrency: int = 4
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.instance_id, str) or not self.instance_id.strip():
            raise ValueError("instance_id must be a non-empty string")
        if not isinstance(self.platform, str) or not self.platform.strip():
            raise ValueError("platform must be a non-empty string")
        if not isinstance(self.role, BotRole):
            object.__setattr__(self, "role", BotRole(self.role))
        if not isinstance(self.capabilities, frozenset):
            caps: Iterable[str] = self.capabilities
            object.__setattr__(
                self,
                "capabilities",
                frozenset(str(cap).strip() for cap in caps if str(cap).strip()),
            )
        if self.weight < 1:
            raise ValueError("weight must be at least 1")
        if self.max_concurrency < 1:
            raise ValueError("max_concurrency must be at least 1")

    @classmethod
    def from_adapter_config(cls, config: AdapterConfig) -> BotDescriptor:
        """Build a BotDescriptor from an AdapterConfig without requiring config schema edits."""
        settings = config.settings if isinstance(config.settings, Mapping) else {}
        raw_role = settings.get("role", BotRole.PRIMARY)
        raw_caps = settings.get("capabilities", ())
        if isinstance(raw_caps, str):
            raw_caps = (raw_caps,)
        weight = int(settings.get("weight", 1))
        max_concurrency = int(settings.get("max_concurrency", 4))
        return cls(
            instance_id=config.instance_id,
            platform=config.platform,
            role=BotRole(raw_role),
            capabilities=frozenset(str(c).strip() for c in raw_caps if str(c).strip()),
            weight=weight,
            max_concurrency=max_concurrency,
            metadata={"legacy": config.legacy},
        )


@dataclass(frozen=True)
class BotRuntimeStatus:
    """Point-in-time health and load snapshot for a managed bot."""

    instance_id: str
    platform: str
    role: BotRole
    capabilities: tuple[str, ...]
    health: BotHealth
    in_flight: int
    max_concurrency: int
    weight: int
    consecutive_failures: int
    total_dispatched: int
    total_failures: int
    last_error: str | None
    running: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "instance_id": self.instance_id,
            "platform": self.platform,
            "role": self.role.value,
            "capabilities": list(self.capabilities),
            "health": self.health.value,
            "in_flight": self.in_flight,
            "max_concurrency": self.max_concurrency,
            "weight": self.weight,
            "consecutive_failures": self.consecutive_failures,
            "total_dispatched": self.total_dispatched,
            "total_failures": self.total_failures,
            "last_error": self.last_error,
            "running": self.running,
        }


@dataclass(frozen=True)
class AuxiliaryDispatchResult(Generic[T]):
    """Outcome of dispatching isolated work to an auxiliary helper bot."""

    ok: bool
    instance_id: str | None = None
    value: T | None = None
    error: BaseException | None = None
    reason: str | None = None


@dataclass
class _ManagedBot:
    descriptor: BotDescriptor
    adapter: Any = None
    runner: BotRunner | None = None
    health: BotHealth = BotHealth.HEALTHY
    in_flight: int = 0
    consecutive_failures: int = 0
    total_dispatched: int = 0
    total_failures: int = 0
    last_error: str | None = None
    task: asyncio.Task[None] | None = None
    semaphore: asyncio.Semaphore = field(init=False)

    def __post_init__(self) -> None:
        self.semaphore = asyncio.Semaphore(self.descriptor.max_concurrency)

    @property
    def running(self) -> bool:
        return self.task is not None and not self.task.done()

    def status(self) -> BotRuntimeStatus:
        return BotRuntimeStatus(
            instance_id=self.descriptor.instance_id,
            platform=self.descriptor.platform,
            role=self.descriptor.role,
            capabilities=tuple(sorted(self.descriptor.capabilities)),
            health=self.health,
            in_flight=self.in_flight,
            max_concurrency=self.descriptor.max_concurrency,
            weight=self.descriptor.weight,
            consecutive_failures=self.consecutive_failures,
            total_dispatched=self.total_dispatched,
            total_failures=self.total_failures,
            last_error=self.last_error,
            running=self.running,
        )


class MultiBotOrchestrator:
    """Supervises primary and auxiliary bots with health-aware routing and fault isolation."""

    def __init__(
        self,
        *,
        degrade_threshold: int = 3,
        default_auxiliary_timeout: float = 15.0,
    ) -> None:
        if degrade_threshold < 1:
            raise ValueError("degrade_threshold must be at least 1")
        if default_auxiliary_timeout <= 0:
            raise ValueError("default_auxiliary_timeout must be positive")
        self._degrade_threshold = degrade_threshold
        self._default_auxiliary_timeout = default_auxiliary_timeout
        self._bots: dict[str, _ManagedBot] = {}

    def register(
        self,
        descriptor: BotDescriptor,
        adapter: Any = None,
        *,
        runner: BotRunner | None = None,
    ) -> None:
        if descriptor.instance_id in self._bots:
            raise ValueError(f"Bot already registered: {descriptor.instance_id}")
        self._bots[descriptor.instance_id] = _ManagedBot(
            descriptor=descriptor,
            adapter=adapter,
            runner=runner,
        )

    def unregister(self, instance_id: str) -> None:
        self._bots.pop(instance_id, None)

    def get(self, instance_id: str) -> BotDescriptor | None:
        bot = self._bots.get(instance_id)
        return bot.descriptor if bot is not None else None

    def get_adapter(self, instance_id: str) -> Any | None:
        bot = self._bots.get(instance_id)
        return bot.adapter if bot is not None else None

    def descriptors(
        self,
        *,
        platform: str | None = None,
        role: BotRole | str | None = None,
    ) -> list[BotDescriptor]:
        resolved_role = BotRole(role) if role is not None else None
        return [
            managed.descriptor
            for managed in self._bots.values()
            if (platform is None or managed.descriptor.platform == platform)
            and (resolved_role is None or managed.descriptor.role is resolved_role)
        ]

    def mark_healthy(self, instance_id: str) -> None:
        bot = self._require(instance_id)
        bot.health = BotHealth.HEALTHY
        bot.consecutive_failures = 0
        bot.last_error = None

    def mark_degraded(self, instance_id: str, reason: str | None = None) -> None:
        bot = self._require(instance_id)
        bot.health = BotHealth.DEGRADED
        if reason is not None:
            bot.last_error = reason

    def mark_stopped(self, instance_id: str, reason: str | None = None) -> None:
        bot = self._require(instance_id)
        bot.health = BotHealth.STOPPED
        if reason is not None:
            bot.last_error = reason

    def record_success(self, instance_id: str) -> None:
        bot = self._require(instance_id)
        bot.consecutive_failures = 0
        if bot.health is BotHealth.DEGRADED:
            bot.health = BotHealth.HEALTHY
            bot.last_error = None

    def record_failure(
        self,
        instance_id: str,
        error: BaseException | str | None = None,
    ) -> None:
        bot = self._require(instance_id)
        bot.consecutive_failures += 1
        bot.total_failures += 1
        if error is not None:
            bot.last_error = (
                f"{type(error).__name__}: {error}"
                if isinstance(error, BaseException)
                else str(error)
            )
        if (
            bot.health is not BotHealth.STOPPED
            and bot.consecutive_failures >= self._degrade_threshold
        ):
            bot.health = BotHealth.DEGRADED

    def start_bot(
        self,
        instance_id: str,
        runner: BotRunner | None = None,
    ) -> asyncio.Task[None]:
        bot = self._require(instance_id)
        effective_runner = runner or bot.runner
        if effective_runner is None:
            raise ValueError(f"No runner configured for bot: {instance_id}")
        if bot.running and bot.task is not None:
            return bot.task
        bot.runner = effective_runner
        bot.health = BotHealth.HEALTHY
        bot.last_error = None
        bot.task = asyncio.create_task(
            self._supervise(bot, effective_runner),
            name=f"bot:{instance_id}",
        )
        return bot.task

    async def start_all(self) -> list[asyncio.Task[None]]:
        started: list[asyncio.Task[None]] = []
        for instance_id, bot in self._bots.items():
            if bot.runner is not None and not bot.running:
                started.append(self.start_bot(instance_id))
        return started

    async def run_all(self, *, isolate_auxiliary: bool = True) -> None:
        """Start all bots with runners and supervise them until primary bots finish."""
        await self.start_all()
        primary_tasks = [
            bot.task
            for bot in self._bots.values()
            if bot.task is not None and bot.descriptor.role is BotRole.PRIMARY
        ]
        auxiliary_tasks = [
            bot.task
            for bot in self._bots.values()
            if bot.task is not None and bot.descriptor.role is BotRole.AUXILIARY
        ]
        try:
            if primary_tasks:
                await asyncio.gather(*primary_tasks)
            elif auxiliary_tasks:
                await asyncio.gather(
                    *auxiliary_tasks,
                    return_exceptions=isolate_auxiliary,
                )
        finally:
            await self.close()

    async def stop_bot(self, instance_id: str) -> None:
        bot = self._require(instance_id)
        task = bot.task
        if task is not None and not task.done():
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
        bot.task = None
        bot.health = BotHealth.STOPPED
        if bot.adapter is not None and hasattr(bot.adapter, "close"):
            try:
                await bot.adapter.close()
            except Exception:
                LOGGER.exception(
                    "Managed bot adapter close failed instance=%s",
                    instance_id,
                )

    async def close(self) -> None:
        tasks = [
            bot.task
            for bot in self._bots.values()
            if bot.task is not None and not bot.task.done()
        ]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        for instance_id, bot in self._bots.items():
            bot.task = None
            bot.health = BotHealth.STOPPED
            if bot.adapter is not None and hasattr(bot.adapter, "close"):
                try:
                    await bot.adapter.close()
                except Exception:
                    LOGGER.exception(
                        "Managed bot adapter close failed instance=%s",
                        instance_id,
                    )

    async def __aenter__(self) -> MultiBotOrchestrator:
        await self.start_all()
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.close()

    def select_bot(
        self,
        platform: str | None = None,
        *,
        capability: str | None = None,
        preferred_id: str | None = None,
        role: BotRole | str | None = None,
        allow_degraded: bool = True,
    ) -> BotDescriptor | None:
        """Select the best available bot using health-aware, weighted least-loaded routing."""
        resolved_role = BotRole(role) if role is not None else None
        candidates: list[_ManagedBot] = []
        for bot in self._bots.values():
            if bot.health is BotHealth.STOPPED:
                continue
            if not allow_degraded and bot.health is BotHealth.DEGRADED:
                continue
            if platform is not None and bot.descriptor.platform != platform:
                continue
            if resolved_role is not None and bot.descriptor.role is not resolved_role:
                continue
            if capability is not None and capability not in bot.descriptor.capabilities:
                continue
            candidates.append(bot)

        if not candidates:
            return None

        if preferred_id is not None:
            for candidate in candidates:
                if (
                    candidate.descriptor.instance_id == preferred_id
                    and candidate.health is BotHealth.HEALTHY
                    and candidate.in_flight < candidate.descriptor.max_concurrency
                ):
                    return candidate.descriptor

        best = min(
            candidates,
            key=lambda b: (
                0 if b.health is BotHealth.HEALTHY else 1,
                0 if b.in_flight < b.descriptor.max_concurrency else 1,
                b.in_flight / b.descriptor.weight,
                b.in_flight / b.descriptor.max_concurrency,
                b.total_dispatched,
                b.descriptor.instance_id,
            ),
        )
        return best.descriptor

    async def dispatch_auxiliary(
        self,
        capability: str,
        fn: AuxiliaryFn[T],
        *,
        platform: str | None = None,
        preferred_id: str | None = None,
        timeout: float | None = None,
        fallback_to_primary: bool = False,
    ) -> AuxiliaryDispatchResult[T]:
        """Run work on an auxiliary bot with bounded concurrency, timeout, and fault isolation."""
        effective_timeout = (
            self._default_auxiliary_timeout if timeout is None else timeout
        )
        if effective_timeout <= 0:
            raise ValueError("timeout must be positive")

        descriptor = self.select_bot(
            platform,
            capability=capability,
            preferred_id=preferred_id,
            role=BotRole.AUXILIARY,
        )
        if descriptor is None and fallback_to_primary:
            descriptor = self.select_bot(
                platform,
                capability=capability,
                preferred_id=preferred_id,
                role=BotRole.PRIMARY,
            )
        if descriptor is None:
            return AuxiliaryDispatchResult(ok=False, reason="no_available_bot")

        bot = self._bots[descriptor.instance_id]
        deadline = time.monotonic() + effective_timeout
        acquired = False
        try:
            await asyncio.wait_for(bot.semaphore.acquire(), timeout=effective_timeout)
            acquired = True
        except TimeoutError as error:
            self.record_failure(descriptor.instance_id, error)
            return AuxiliaryDispatchResult(
                ok=False,
                instance_id=descriptor.instance_id,
                error=error,
                reason="concurrency_limited",
            )

        bot.in_flight += 1
        bot.total_dispatched += 1
        try:
            remaining = max(0.001, deadline - time.monotonic())
            value = await asyncio.wait_for(
                fn(descriptor, bot.adapter),
                timeout=remaining,
            )
        except asyncio.CancelledError:
            raise
        except TimeoutError as error:
            self.record_failure(descriptor.instance_id, error)
            LOGGER.warning(
                "Auxiliary bot dispatch timed out instance=%s capability=%s timeout=%.2fs",
                descriptor.instance_id,
                capability,
                effective_timeout,
            )
            return AuxiliaryDispatchResult(
                ok=False,
                instance_id=descriptor.instance_id,
                error=error,
                reason="timeout",
            )
        except Exception as error:
            self.record_failure(descriptor.instance_id, error)
            LOGGER.warning(
                "Auxiliary bot dispatch failed instance=%s capability=%s error=%s",
                descriptor.instance_id,
                capability,
                type(error).__name__,
            )
            return AuxiliaryDispatchResult(
                ok=False,
                instance_id=descriptor.instance_id,
                error=error,
                reason="error",
            )
        else:
            self.record_success(descriptor.instance_id)
            return AuxiliaryDispatchResult(
                ok=True,
                instance_id=descriptor.instance_id,
                value=value,
            )
        finally:
            bot.in_flight = max(0, bot.in_flight - 1)
            if acquired:
                bot.semaphore.release()

    def health_snapshot(
        self,
        *,
        scheduler: WorkScheduler | None = None,
        speech_dispatcher: SpeechDispatcher | None = None,
    ) -> dict[str, Any]:
        statuses = {
            instance_id: bot.status() for instance_id, bot in self._bots.items()
        }
        healthy = sum(1 for s in statuses.values() if s.health is BotHealth.HEALTHY)
        degraded = sum(1 for s in statuses.values() if s.health is BotHealth.DEGRADED)
        stopped = sum(1 for s in statuses.values() if s.health is BotHealth.STOPPED)
        primary = sum(1 for s in statuses.values() if s.role is BotRole.PRIMARY)
        auxiliary = sum(1 for s in statuses.values() if s.role is BotRole.AUXILIARY)

        if not statuses or stopped == len(statuses):
            overall = BotHealth.STOPPED.value
        elif degraded > 0 or stopped > 0:
            overall = BotHealth.DEGRADED.value
        else:
            overall = BotHealth.HEALTHY.value

        payload: dict[str, Any] = {
            "overall": overall,
            "counts": {
                "total": len(statuses),
                "healthy": healthy,
                "degraded": degraded,
                "stopped": stopped,
                "primary": primary,
                "auxiliary": auxiliary,
            },
            "bots": {
                instance_id: status.to_dict()
                for instance_id, status in statuses.items()
            },
        }
        if scheduler is not None:
            payload["lanes"] = {
                name: stats.to_dict()
                for name, stats in scheduler.snapshot().items()
            }
        if speech_dispatcher is not None:
            payload["speech"] = speech_dispatcher.snapshot()
        return payload

    async def _supervise(self, bot: _ManagedBot, runner: BotRunner) -> None:
        instance_id = bot.descriptor.instance_id
        try:
            await runner()
        except asyncio.CancelledError:
            bot.health = BotHealth.STOPPED
            raise
        except Exception as error:
            bot.total_failures += 1
            bot.consecutive_failures += 1
            bot.last_error = f"{type(error).__name__}: {error}"
            if bot.descriptor.role is BotRole.AUXILIARY:
                bot.health = BotHealth.DEGRADED
                LOGGER.exception(
                    "Auxiliary bot runner failed and was isolated instance=%s",
                    instance_id,
                )
                return
            bot.health = BotHealth.STOPPED
            LOGGER.exception(
                "Primary bot runner crashed instance=%s",
                instance_id,
            )
            raise
        else:
            bot.health = BotHealth.STOPPED

    def _require(self, instance_id: str) -> _ManagedBot:
        try:
            return self._bots[instance_id]
        except KeyError as error:
            raise KeyError(f"unknown bot: {instance_id}") from error
