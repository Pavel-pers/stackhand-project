"""Uniform hardware GPU occupancy sampler for Phase I-6 (I11 / E17 / Invariant 6).

Streams read-only ``nvidia-smi`` utilization and VRAM samples from the L40 GPU host
over SSH (or an injected async line stream in offline tests), stamping each sample with
local ``time.monotonic_ns()`` on arrival to eliminate macOS↔L40 NTP clock skew.

Locked public API shared with Group E (``E-F07`` / ``E17``):
- ``GPU_MEASUREMENT_SOURCE = "nvidia_smi_l40_100ms"``
- ``GpuSample``
- ``GpuIntervalMeasurement`` (with ``.active_gpu_seconds`` and ``.to_dict()``)
- ``GpuSamplerProtocol``
- ``parse_nvidia_smi_line``
- ``integrate_gpu_samples``
- ``HardwareGpuSampler`` (``.for_ssh(...)``, injectable ``line_stream``, async context manager)
"""

from __future__ import annotations

import asyncio
import math
from collections.abc import AsyncIterable, Callable, Sequence
from contextlib import suppress
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from time import monotonic_ns
from typing import Any, Protocol, Self, runtime_checkable

GPU_MEASUREMENT_SOURCE: str = "nvidia_smi_l40_100ms"
DEFAULT_SAMPLE_INTERVAL_MS: int = 100
DEFAULT_MAX_SAMPLE_GAP_NS: int = 2_000_000_000  # 2.0 s gap ceiling for 100 ms stream


def _default_utc_now() -> datetime:
    return datetime.now(UTC)


def _require_non_neg_int(value: Any, name: str) -> int:
    if type(value) is not int or value < 0:
        raise ValueError(f"{name} must be a non-negative int, got {value!r}")
    return value


def _parse_int_metric(raw: str, *, suffixes: tuple[str, ...] = ()) -> int | None:
    text = raw.strip()
    if not text:
        return None
    upper = text.upper()
    if upper in ("N/A", "[N/A]", "NOT SUPPORTED", "[NOT SUPPORTED]"):
        return None
    for suffix in suffixes:
        if text.endswith(suffix):
            text = text[: -len(suffix)].strip()
    try:
        return int(text)
    except ValueError:
        try:
            fval = float(text)
        except ValueError:
            return None
        if not math.isfinite(fval):
            return None
        return round(fval)


@dataclass(frozen=True)
class GpuSample:
    """Single parsed ``nvidia-smi`` observation stamped with local monotonic time on arrival."""

    monotonic_ns: int
    captured_utc: datetime
    remote_timestamp: str
    gpu_util_pct: int
    memory_used_mib: int

    def __post_init__(self) -> None:
        _require_non_neg_int(self.monotonic_ns, "GpuSample.monotonic_ns")
        if (
            not isinstance(self.captured_utc, datetime)
            or self.captured_utc.tzinfo is None
            or self.captured_utc.utcoffset() is None
        ):
            raise ValueError("GpuSample.captured_utc must be a timezone-aware datetime")
        if not isinstance(self.remote_timestamp, str) or not self.remote_timestamp.strip():
            raise ValueError("GpuSample.remote_timestamp must be a non-empty string")
        if type(self.gpu_util_pct) is not int or not (0 <= self.gpu_util_pct <= 100):
            raise ValueError(
                f"GpuSample.gpu_util_pct must be an int in [0, 100], got {self.gpu_util_pct!r}"
            )
        _require_non_neg_int(self.memory_used_mib, "GpuSample.memory_used_mib")


@dataclass(frozen=True)
class GpuIntervalMeasurement:
    """Integrated hardware GPU occupancy over one local monotonic interval ``[start, end]``."""

    source: str
    start_monotonic_ns: int
    end_monotonic_ns: int
    wall_ns: int
    active_gpu_time_ns: int
    util_weighted_gpu_time_ns: int
    sample_count: int
    active_sample_count: int
    mean_util_pct: float | None
    peak_util_pct: int | None
    peak_vram_mib: int | None
    complete: bool
    missing_reason: str | None = None

    @property
    def active_gpu_seconds(self) -> float:
        """Active GPU occupancy duration in seconds (``active_gpu_time_ns / 1e9``)."""
        return self.active_gpu_time_ns / 1e9

    def to_dict(self) -> dict[str, Any]:
        """Serialize measurement into a JSON-ready dictionary including ``active_gpu_seconds``."""
        data = asdict(self)
        data["active_gpu_seconds"] = self.active_gpu_seconds
        return data


@runtime_checkable
class GpuSamplerProtocol(Protocol):
    """Structural protocol consumed by ``TurnRunner`` and Group E eval harness (E17)."""

    def measure_interval(
        self,
        start_monotonic_ns: int,
        end_monotonic_ns: int,
    ) -> GpuIntervalMeasurement: ...


def parse_nvidia_smi_line(
    line: str,
    *,
    monotonic_ns: int,
    captured_utc: datetime,
) -> GpuSample | None:
    """Parse one CSV line from ``nvidia-smi --query-gpu=timestamp,utilization.gpu,memory.used``.

    Returns ``None`` on blank, comment, header, ``[N/A]``, malformed, or out-of-range lines.
    """
    _require_non_neg_int(monotonic_ns, "monotonic_ns")
    if (
        not isinstance(captured_utc, datetime)
        or captured_utc.tzinfo is None
        or captured_utc.utcoffset() is None
    ):
        raise ValueError("captured_utc must be a timezone-aware datetime")

    if not isinstance(line, str):
        return None
    stripped = line.strip()
    if not stripped or stripped.startswith("#"):
        return None

    parts = [part.strip() for part in stripped.split(",")]
    if len(parts) < 3:
        return None

    remote_ts = parts[0]
    if not remote_ts or remote_ts.lower() == "timestamp":
        return None

    util_pct = _parse_int_metric(parts[1], suffixes=("%",))
    mem_mib = _parse_int_metric(parts[2], suffixes=("MiB", "MB"))
    if util_pct is None or mem_mib is None:
        return None
    if not (0 <= util_pct <= 100) or mem_mib < 0:
        return None

    return GpuSample(
        monotonic_ns=monotonic_ns,
        captured_utc=captured_utc.astimezone(UTC),
        remote_timestamp=remote_ts,
        gpu_util_pct=util_pct,
        memory_used_mib=mem_mib,
    )


def _incomplete_measurement(
    *,
    source: str,
    start_monotonic_ns: int,
    end_monotonic_ns: int,
    wall_ns: int,
    sample_count: int,
    active_sample_count: int,
    missing_reason: str,
) -> GpuIntervalMeasurement:
    return GpuIntervalMeasurement(
        source=source,
        start_monotonic_ns=start_monotonic_ns,
        end_monotonic_ns=end_monotonic_ns,
        wall_ns=wall_ns,
        active_gpu_time_ns=0,
        util_weighted_gpu_time_ns=0,
        sample_count=sample_count,
        active_sample_count=active_sample_count,
        mean_util_pct=None,
        peak_util_pct=None,
        peak_vram_mib=None,
        complete=False,
        missing_reason=missing_reason,
    )


def integrate_gpu_samples(
    samples: Sequence[GpuSample],
    *,
    start_monotonic_ns: int,
    end_monotonic_ns: int,
    active_threshold_pct: int = 1,
    source: str = GPU_MEASUREMENT_SOURCE,
    max_gap_ns: int = DEFAULT_MAX_SAMPLE_GAP_NS,
) -> GpuIntervalMeasurement:
    """Integrate hardware GPU occupancy over ``[start_monotonic_ns, end_monotonic_ns]``.

    Uses local ``monotonic_ns`` timestamps exclusively (immune to macOS↔L40 NTP clock skew).
    Consecutive sample intervals ``[t_i, t_{i+1}]`` are clipped cleanly to ``[start, end]``
    using zero-order hold from ``s_i``. Small leading/trailing partial ticks up to
    ``max_gap_ns`` are covered by the boundary sample; missing coverage or gaps larger than
    ``max_gap_ns`` return ``complete=False`` with ``active_gpu_time_ns=0`` and explicit
    ``missing_reason`` so unmeasured GPU time is NEVER fabricated.
    """
    _require_non_neg_int(start_monotonic_ns, "start_monotonic_ns")
    _require_non_neg_int(end_monotonic_ns, "end_monotonic_ns")
    if end_monotonic_ns < start_monotonic_ns:
        raise ValueError(
            f"end_monotonic_ns ({end_monotonic_ns}) must be >= start_monotonic_ns ({start_monotonic_ns})"
        )
    if type(active_threshold_pct) is not int or not (0 <= active_threshold_pct <= 100):
        raise ValueError(
            f"active_threshold_pct must be an int in [0, 100], got {active_threshold_pct!r}"
        )
    if not isinstance(source, str) or not source.strip():
        raise ValueError("source must be a non-empty string")
    if type(max_gap_ns) is not int or max_gap_ns <= 0:
        raise ValueError(f"max_gap_ns must be a positive int, got {max_gap_ns!r}")

    wall_ns = end_monotonic_ns - start_monotonic_ns
    if not samples:
        return _incomplete_measurement(
            source=source,
            start_monotonic_ns=start_monotonic_ns,
            end_monotonic_ns=end_monotonic_ns,
            wall_ns=wall_ns,
            sample_count=0,
            active_sample_count=0,
            missing_reason="no_gpu_samples",
        )

    ordered = sorted(samples, key=lambda s: s.monotonic_ns)
    before = [s for s in ordered if s.monotonic_ns < start_monotonic_ns]
    in_range = [s for s in ordered if start_monotonic_ns <= s.monotonic_ns <= end_monotonic_ns]
    after = [s for s in ordered if s.monotonic_ns > end_monotonic_ns]

    s_before = before[-1] if before else None
    s_after = after[0] if after else None

    in_range_count = len(in_range)
    in_range_active = sum(1 for s in in_range if s.gpu_util_pct >= active_threshold_pct)

    # Require either at least one sample inside [start, end] OR bracketing samples on both sides.
    if not in_range and not (s_before is not None and s_after is not None):
        return _incomplete_measurement(
            source=source,
            start_monotonic_ns=start_monotonic_ns,
            end_monotonic_ns=end_monotonic_ns,
            wall_ns=wall_ns,
            sample_count=0,
            active_sample_count=0,
            missing_reason="no_samples_covering_interval",
        )

    if wall_ns == 0:
        if in_range:
            return GpuIntervalMeasurement(
                source=source,
                start_monotonic_ns=start_monotonic_ns,
                end_monotonic_ns=end_monotonic_ns,
                wall_ns=0,
                active_gpu_time_ns=0,
                util_weighted_gpu_time_ns=0,
                sample_count=in_range_count,
                active_sample_count=in_range_active,
                mean_util_pct=round(sum(s.gpu_util_pct for s in in_range) / in_range_count, 4),
                peak_util_pct=max(s.gpu_util_pct for s in in_range),
                peak_vram_mib=max(s.memory_used_mib for s in in_range),
                complete=True,
                missing_reason=None,
            )
        assert s_before is not None and s_after is not None
        if s_after.monotonic_ns - s_before.monotonic_ns > max_gap_ns:
            return _incomplete_measurement(
                source=source,
                start_monotonic_ns=start_monotonic_ns,
                end_monotonic_ns=end_monotonic_ns,
                wall_ns=0,
                sample_count=0,
                active_sample_count=0,
                missing_reason="sample_gap_exceeded",
            )
        return GpuIntervalMeasurement(
            source=source,
            start_monotonic_ns=start_monotonic_ns,
            end_monotonic_ns=end_monotonic_ns,
            wall_ns=0,
            active_gpu_time_ns=0,
            util_weighted_gpu_time_ns=0,
            sample_count=1,
            active_sample_count=1 if s_before.gpu_util_pct >= active_threshold_pct else 0,
            mean_util_pct=float(s_before.gpu_util_pct),
            peak_util_pct=s_before.gpu_util_pct,
            peak_vram_mib=s_before.memory_used_mib,
            complete=True,
            missing_reason=None,
        )

    window: list[GpuSample] = []
    if s_before is not None:
        window.append(s_before)
    window.extend(in_range)
    if s_after is not None:
        window.append(s_after)

    segments: list[tuple[int, GpuSample]] = []

    # Leading edge when no sample precedes start_monotonic_ns.
    if s_before is None and window[0].monotonic_ns > start_monotonic_ns:
        lead_ns = window[0].monotonic_ns - start_monotonic_ns
        if lead_ns > max_gap_ns:
            return _incomplete_measurement(
                source=source,
                start_monotonic_ns=start_monotonic_ns,
                end_monotonic_ns=end_monotonic_ns,
                wall_ns=wall_ns,
                sample_count=in_range_count,
                active_sample_count=in_range_active,
                missing_reason="leading_sample_gap_exceeded",
            )
        segments.append((lead_ns, window[0]))

    # Consecutive sample pairs clipped to [start_monotonic_ns, end_monotonic_ns].
    for idx in range(len(window) - 1):
        left = window[idx]
        right = window[idx + 1]
        lo = max(left.monotonic_ns, start_monotonic_ns)
        hi = min(right.monotonic_ns, end_monotonic_ns)
        if hi > lo:
            if right.monotonic_ns - left.monotonic_ns > max_gap_ns:
                return _incomplete_measurement(
                    source=source,
                    start_monotonic_ns=start_monotonic_ns,
                    end_monotonic_ns=end_monotonic_ns,
                    wall_ns=wall_ns,
                    sample_count=in_range_count,
                    active_sample_count=in_range_active,
                    missing_reason="sample_gap_exceeded",
                )
            segments.append((hi - lo, left))

    # Trailing edge when queried live right before the next 100 ms sample arrives.
    if s_after is None and window[-1].monotonic_ns < end_monotonic_ns:
        tail_ns = end_monotonic_ns - window[-1].monotonic_ns
        if tail_ns > max_gap_ns:
            return _incomplete_measurement(
                source=source,
                start_monotonic_ns=start_monotonic_ns,
                end_monotonic_ns=end_monotonic_ns,
                wall_ns=wall_ns,
                sample_count=in_range_count,
                active_sample_count=in_range_active,
                missing_reason="trailing_sample_gap_exceeded",
            )
        segments.append((tail_ns, window[-1]))

    covered_ns = sum(dt for dt, _ in segments)
    if covered_ns != wall_ns:
        return _incomplete_measurement(
            source=source,
            start_monotonic_ns=start_monotonic_ns,
            end_monotonic_ns=end_monotonic_ns,
            wall_ns=wall_ns,
            sample_count=in_range_count,
            active_sample_count=in_range_active,
            missing_reason="incomplete_interval_coverage",
        )

    active_ns = sum(dt for dt, s in segments if s.gpu_util_pct >= active_threshold_pct)
    weighted_exact_ns = sum(dt * s.gpu_util_pct for dt, s in segments) / 100.0
    util_weighted_ns = round(weighted_exact_ns)
    mean_util = round((weighted_exact_ns * 100.0) / wall_ns, 4)

    peak_candidates_map: dict[int, GpuSample] = {id(s): s for _, s in segments}
    for s in in_range:
        peak_candidates_map[id(s)] = s
    peak_candidates = list(peak_candidates_map.values())

    sample_set = in_range if in_range else peak_candidates
    sample_count = len(sample_set)
    active_sample_count = sum(1 for s in sample_set if s.gpu_util_pct >= active_threshold_pct)

    return GpuIntervalMeasurement(
        source=source,
        start_monotonic_ns=start_monotonic_ns,
        end_monotonic_ns=end_monotonic_ns,
        wall_ns=wall_ns,
        active_gpu_time_ns=active_ns,
        util_weighted_gpu_time_ns=util_weighted_ns,
        sample_count=sample_count,
        active_sample_count=active_sample_count,
        mean_util_pct=mean_util,
        peak_util_pct=max(s.gpu_util_pct for s in peak_candidates),
        peak_vram_mib=max(s.memory_used_mib for s in peak_candidates),
        complete=True,
        missing_reason=None,
    )


class HardwareGpuSampler:
    """Async hardware GPU occupancy sampler streaming ``nvidia-smi`` CSV lines.

    Supports two modes:
    1. Live L40 stand sampling via ``HardwareGpuSampler.for_ssh(...)`` spawning a read-only
       ``ssh ... "nvidia-smi --query-gpu=timestamp,utilization.gpu,memory.used --format=csv,noheader,nounits -lms 100"``
       subprocess via ``asyncio.create_subprocess_exec``.
    2. Deterministic offline sampling via ``HardwareGpuSampler(line_stream=...)`` for CPU-only
       unit tests without network or SSH.
    """

    def __init__(
        self,
        *,
        line_stream: AsyncIterable[str] | None = None,
        ssh_cmd: Sequence[str] | None = None,
        source: str = GPU_MEASUREMENT_SOURCE,
        active_threshold_pct: int = 1,
        max_gap_ns: int = DEFAULT_MAX_SAMPLE_GAP_NS,
        wait_for_first_sample: bool = False,
        startup_timeout_s: float = 15.0,
        clock_ns: Callable[[], int] = monotonic_ns,
        utc_now: Callable[[], datetime] = _default_utc_now,
    ) -> None:
        if (line_stream is None) == (ssh_cmd is None):
            raise ValueError("Provide exactly one of line_stream or ssh_cmd")
        if not isinstance(source, str) or not source.strip():
            raise ValueError("source must be a non-empty string")
        if type(active_threshold_pct) is not int or not (0 <= active_threshold_pct <= 100):
            raise ValueError(
                f"active_threshold_pct must be an int in [0, 100], got {active_threshold_pct!r}"
            )
        if type(max_gap_ns) is not int or max_gap_ns <= 0:
            raise ValueError(f"max_gap_ns must be a positive int, got {max_gap_ns!r}")
        if (
            isinstance(startup_timeout_s, bool)
            or not isinstance(startup_timeout_s, (int, float))
            or startup_timeout_s <= 0
        ):
            raise ValueError("startup_timeout_s must be a positive number")

        self._line_stream = line_stream
        self._ssh_cmd: tuple[str, ...] | None = tuple(ssh_cmd) if ssh_cmd is not None else None
        self._source = source
        self._active_threshold_pct = active_threshold_pct
        self._max_gap_ns = max_gap_ns
        self._wait_for_first_sample = wait_for_first_sample
        self._startup_timeout_s = float(startup_timeout_s)
        self._clock_ns = clock_ns
        self._utc_now = utc_now

        self._samples: list[GpuSample] = []
        self._process: asyncio.subprocess.Process | None = None
        self._reader_task: asyncio.Task[None] | None = None
        self._first_sample_event: asyncio.Event | None = None
        self._error: str | None = None
        self._started = False
        self._closed = False

    @classmethod
    def for_ssh(
        cls,
        *,
        ssh_target: str,
        ssh_key: Path | str | None = None,
        interval_ms: int = DEFAULT_SAMPLE_INTERVAL_MS,
        source: str | None = None,
        active_threshold_pct: int = 1,
        max_gap_ns: int | None = None,
        wait_for_first_sample: bool = True,
        startup_timeout_s: float = 15.0,
        clock_ns: Callable[[], int] = monotonic_ns,
        utc_now: Callable[[], datetime] = _default_utc_now,
    ) -> HardwareGpuSampler:
        """Build a live read-only SSH ``nvidia-smi`` sampler targeting the authorized GPU host."""
        if not isinstance(ssh_target, str) or not ssh_target.strip():
            raise ValueError("ssh_target must be a non-empty string")
        if type(interval_ms) is not int or interval_ms < 10:
            raise ValueError(f"interval_ms must be an int >= 10, got {interval_ms!r}")

        resolved_source = (
            source
            if source is not None
            else (
                GPU_MEASUREMENT_SOURCE
                if interval_ms == DEFAULT_SAMPLE_INTERVAL_MS
                else f"nvidia_smi_l40_{interval_ms}ms"
            )
        )
        resolved_max_gap_ns = (
            max_gap_ns
            if max_gap_ns is not None
            else max(DEFAULT_MAX_SAMPLE_GAP_NS, interval_ms * 1_000_000 * 20)
        )

        cmd: list[str] = [
            "ssh",
            "-o",
            "BatchMode=yes",
            "-o",
            "ConnectTimeout=15",
            "-o",
            "ServerAliveInterval=15",
            "-o",
            "ServerAliveCountMax=3",
        ]
        if ssh_key is not None:
            cmd.extend(["-i", str(Path(ssh_key).expanduser())])
        remote_cmd = (
            "nvidia-smi --query-gpu=timestamp,utilization.gpu,memory.used "
            f"--format=csv,noheader,nounits -lms {interval_ms}"
        )
        cmd.extend([ssh_target.strip(), remote_cmd])

        return cls(
            ssh_cmd=cmd,
            source=resolved_source,
            active_threshold_pct=active_threshold_pct,
            max_gap_ns=resolved_max_gap_ns,
            wait_for_first_sample=wait_for_first_sample,
            startup_timeout_s=startup_timeout_s,
            clock_ns=clock_ns,
            utc_now=utc_now,
        )

    @property
    def ssh_cmd(self) -> tuple[str, ...] | None:
        """Read-only SSH command tuple when configured via ``for_ssh``."""
        return self._ssh_cmd

    @property
    def source(self) -> str:
        """Canonical uniform measurement source identifier."""
        return self._source

    @property
    def samples(self) -> tuple[GpuSample, ...]:
        """Immutable snapshot of all collected ``GpuSample`` records in arrival order."""
        return tuple(self._samples)

    @property
    def error(self) -> str | None:
        """Non-secret background reader error string if the stream terminated abnormally."""
        return self._error

    @property
    def is_running(self) -> bool:
        """True while the background sample reader task is actively running."""
        return self._reader_task is not None and not self._reader_task.done()

    def _record_line(self, line: str) -> None:
        sample = parse_nvidia_smi_line(
            line,
            monotonic_ns=self._clock_ns(),
            captured_utc=self._utc_now(),
        )
        if sample is not None:
            self._samples.append(sample)
            if self._first_sample_event is not None and not self._first_sample_event.is_set():
                self._first_sample_event.set()

    async def _read_from_stream(self) -> None:
        assert self._line_stream is not None
        try:
            async for raw_line in self._line_stream:
                self._record_line(raw_line)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            self._error = f"{type(exc).__name__}: {exc}"

    async def _read_from_process(self) -> None:
        assert self._process is not None
        stdout = self._process.stdout
        if stdout is None:
            self._error = "nvidia-smi subprocess stdout unavailable"
            return
        try:
            while True:
                raw_bytes = await stdout.readline()
                if not raw_bytes:
                    break
                self._record_line(raw_bytes.decode("utf-8", errors="replace"))
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            self._error = f"{type(exc).__name__}: {exc}"
        finally:
            if not self._closed and self._process.returncode not in (None, 0):
                stderr_text = ""
                if self._process.stderr is not None:
                    with suppress(Exception):
                        stderr_bytes = await asyncio.wait_for(self._process.stderr.read(), timeout=1.0)
                        stderr_text = stderr_bytes.decode("utf-8", errors="replace").strip()
                self._error = (
                    f"nvidia-smi stream exited with code {self._process.returncode}"
                    + (f": {stderr_text}" if stderr_text else "")
                )

    async def wait_for_samples(self, min_count: int = 1, *, timeout_s: float = 5.0) -> int:
        """Wait up to ``timeout_s`` until at least ``min_count`` samples have arrived or reader stops."""
        deadline = monotonic_ns() + int(timeout_s * 1e9)
        while len(self._samples) < min_count:
            if self._reader_task is None or self._reader_task.done():
                break
            if monotonic_ns() >= deadline:
                break
            await asyncio.sleep(0.01)
        return len(self._samples)

    async def __aenter__(self) -> Self:
        if self._started:
            raise RuntimeError("HardwareGpuSampler cannot be entered more than once")
        self._started = True
        self._first_sample_event = asyncio.Event()

        if self._ssh_cmd is not None:
            self._process = await asyncio.create_subprocess_exec(
                *self._ssh_cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            self._reader_task = asyncio.create_task(
                self._read_from_process(),
                name="stackhand-gpu-sampler-ssh",
            )
        else:
            self._reader_task = asyncio.create_task(
                self._read_from_stream(),
                name="stackhand-gpu-sampler-stream",
            )

        if self._wait_for_first_sample:
            first_wait = asyncio.create_task(self._first_sample_event.wait())
            _done, _pending = await asyncio.wait(
                {first_wait, self._reader_task},
                timeout=self._startup_timeout_s,
                return_when=asyncio.FIRST_COMPLETED,
            )
            if not first_wait.done():
                first_wait.cancel()
                with suppress(asyncio.CancelledError):
                    await first_wait
            if not self._samples:
                await self._close_internal()
                detail = self._error or f"no nvidia-smi sample received within {self._startup_timeout_s:g}s"
                raise RuntimeError(f"HardwareGpuSampler failed to start: {detail}")

        return self

    async def _close_internal(self) -> None:
        self._closed = True
        proc = self._process
        if proc is not None and proc.returncode is None:
            with suppress(ProcessLookupError):
                proc.terminate()
            try:
                await asyncio.wait_for(proc.wait(), timeout=2.0)
            except TimeoutError:
                with suppress(ProcessLookupError):
                    proc.kill()
                with suppress(Exception):
                    await asyncio.wait_for(proc.wait(), timeout=2.0)

        task = self._reader_task
        if task is not None and not task.done():
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
        elif task is not None:
            with suppress(asyncio.CancelledError):
                await task

    async def __aexit__(self, exc_type: object, exc: object, tb: object) -> None:
        await self._close_internal()

    def measure_interval(
        self,
        start_monotonic_ns: int,
        end_monotonic_ns: int,
    ) -> GpuIntervalMeasurement:
        """Integrate collected GPU samples over ``[start_monotonic_ns, end_monotonic_ns]``."""
        measurement = integrate_gpu_samples(
            self._samples,
            start_monotonic_ns=start_monotonic_ns,
            end_monotonic_ns=end_monotonic_ns,
            active_threshold_pct=self._active_threshold_pct,
            source=self._source,
            max_gap_ns=self._max_gap_ns,
        )
        if not measurement.complete and self._error is not None:
            return GpuIntervalMeasurement(
                source=measurement.source,
                start_monotonic_ns=measurement.start_monotonic_ns,
                end_monotonic_ns=measurement.end_monotonic_ns,
                wall_ns=measurement.wall_ns,
                active_gpu_time_ns=0,
                util_weighted_gpu_time_ns=0,
                sample_count=measurement.sample_count,
                active_sample_count=measurement.active_sample_count,
                mean_util_pct=None,
                peak_util_pct=None,
                peak_vram_mib=None,
                complete=False,
                missing_reason=f"{measurement.missing_reason}:{self._error}",
            )
        return measurement


__all__ = [
    "DEFAULT_MAX_SAMPLE_GAP_NS",
    "DEFAULT_SAMPLE_INTERVAL_MS",
    "GPU_MEASUREMENT_SOURCE",
    "GpuIntervalMeasurement",
    "GpuSample",
    "GpuSamplerProtocol",
    "HardwareGpuSampler",
    "integrate_gpu_samples",
    "parse_nvidia_smi_line",
]
