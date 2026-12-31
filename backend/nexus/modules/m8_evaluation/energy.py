"""Energy meters: read real power during an evaluation where the machine allows it.

What this file does: defines the ``EnergyMeter`` protocol (``start()``, ``stop() ->
EnergyReading``) and five meters: ``macmon`` (Apple Silicon, no root), ``powermetrics``
(macOS, only with a NOPASSWD sudo rule; never prompts, ignores cached sudo credentials),
``rapl`` (Linux CPU-package counters in ``/sys/class/powercap``), ``nvidia-smi`` (CUDA board
power) and ``estimate`` (the ``local_power_watts`` setting x wall time, marked ``estimated``).
``select_meter`` picks one per evaluation (auto order macmon -> powermetrics -> rapl ->
nvidia -> estimate, except on macOS 27 or later, where macmon is opt-in only; or the setting
``energy_meter`` / ``NEXUS_ENERGY_METER`` from the environment or ``.env``) and wraps it in
``GuardedMeter``, which measures a short idle baseline first and falls back to the estimate,
with the reason recorded, when the real meter fails at start or stop. A meter never fails an
evaluation.

Honesty notes: macmon, powermetrics and RAPL measure a whole component (the machine, the SoC,
the CPU package), so their figures include whatever else is running; the idle baseline taken
just before the run gives a net figure (gross - baseline watts x duration, not clamped, so a
negative value shows that background load changed more than the model drew). nvidia-smi
reports every GPU's board power, summed. Every reading names its ``coverage``
(``whole_machine``, ``soc``, ``cpu_package``, ``gpu_board`` or ``estimate``): cost priced from
a partial meter (RAPL, nvidia-smi) leaves out the rest of the machine.
Proposal: M8 Evaluation Harness ("cost per thousand requests"); roadmap Week 2 "Energy meter";
research plan E5 (the laptop footprint).
Connects: ``service.py`` opens one meter per local candidate and writes the samples to
``<evaluation_id>.energy.json``; ``cost.py`` prices measured Wh; settings ``energy_meter`` and
``local_power_watts`` (``core.settings_store``).
"""

from __future__ import annotations

import contextlib
import json
import math
import os
import platform
import re
import shutil
import subprocess
import sys
import threading
import time
from collections import deque
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from pydantic_settings import BaseSettings, SettingsConfigDict

from nexus.config import Settings

ENV_VAR = "NEXUS_ENERGY_METER"
METER_CHOICES = ("auto", "macmon", "powermetrics", "rapl", "nvidia", "estimate")
# The roadmap's order. On macOS 27 or later ``auto`` drops macmon (see ``auto_order``).
AUTO_ORDER = ("macmon", "powermetrics", "rapl", "nvidia")
# The research plan (E5) reports macmon's power readings as broken on macOS 27, the bench
# Mac's release, and uses powermetrics there; from this major release on, macmon is opt-in.
MACMON_UNTRUSTED_FROM_MACOS = 27
BASELINE_SECONDS = 2.0  # idle sampling before each run, for real meters only
SAMPLE_INTERVAL_S = 0.5
STOP_TIMEOUT_S = 3.0
RAPL_ROOT = Path("/sys/class/powercap")
DEFAULT_ESTIMATE_WATTS = 30.0  # same default as the ``local_power_watts`` setting
LATE_SAMPLE_TOLERANCE_S = 0.0005  # sample timestamps are rounded to 1 ms

# What a reading covers (short codes; ``scope`` has the long text).
COVERAGE_WHOLE_MACHINE = "whole_machine"
COVERAGE_SOC = "soc"
COVERAGE_CPU_PACKAGE = "cpu_package"
COVERAGE_GPU_BOARD = "gpu_board"
COVERAGE_ESTIMATE = "estimate"
COVERAGE_UNKNOWN = "unknown"

Clock = Callable[[], float]


class MeterError(RuntimeError):
    """A meter could not start, or stopped without a usable reading."""


@dataclass(frozen=True, slots=True)
class EnergySample:
    """One power sample: seconds since the meter started, and watts."""

    t_s: float
    watts: float


@dataclass(frozen=True, slots=True)
class EnergyReading:
    """What a meter measured over one run.

    Attributes:
        energy_j: Gross energy over the run in joules.
        avg_watts: Mean power over the run.
        duration_s: Wall time between ``start`` and ``stop``.
        source: ``macmon`` / ``powermetrics`` / ``rapl`` / ``nvidia-smi`` / ``estimate``.
        estimated: True when no real power was read (the watts x seconds estimate).
        samples: The power series (empty for the estimate).
        baseline_watts: Idle power measured just before the run (real meters only).
        scope: What the figure covers, in words (whole machine, SoC, CPU package, ...).
        note: How the meter was chosen, and why it fell back if it did.
        baseline_samples: The idle series behind ``baseline_watts``.
        coverage: ``scope`` as a short code: ``whole_machine`` / ``soc`` / ``cpu_package`` /
            ``gpu_board`` / ``estimate`` (the cost basis names it).
    """

    energy_j: float
    avg_watts: float
    duration_s: float
    source: str
    estimated: bool
    samples: tuple[EnergySample, ...] = ()
    baseline_watts: float | None = None
    scope: str = ""
    note: str | None = None
    baseline_samples: tuple[EnergySample, ...] = ()
    coverage: str = COVERAGE_UNKNOWN

    @property
    def energy_wh(self) -> float:
        """Gross energy in watt-hours."""
        return self.energy_j / 3600

    @property
    def energy_j_net(self) -> float | None:
        """Gross minus the idle baseline over the same duration (``None`` without a baseline).

        Not clamped at zero: a negative value means background load changed by more than the
        model drew, i.e. the measurement is noise-dominated.
        """
        if self.baseline_watts is None:
            return None
        return self.energy_j - self.baseline_watts * self.duration_s

    @property
    def energy_wh_net(self) -> float | None:
        """Net energy in watt-hours (``None`` without a baseline)."""
        net = self.energy_j_net
        return None if net is None else net / 3600

    def to_json(self) -> dict[str, Any]:
        """The reading as a JSON-ready dict (what ``<evaluation_id>.energy.json`` stores)."""
        net_j, net_wh = self.energy_j_net, self.energy_wh_net
        return {
            "source": self.source,
            "estimated": self.estimated,
            "scope": self.scope,
            "coverage": self.coverage,
            "note": self.note,
            "energy_j": round(self.energy_j, 4),
            "energy_wh": round(self.energy_wh, 6),
            "energy_j_net": None if net_j is None else round(net_j, 4),
            "energy_wh_net": None if net_wh is None else round(net_wh, 6),
            "avg_watts": round(self.avg_watts, 4),
            "duration_s": round(self.duration_s, 4),
            "baseline_watts": None
            if self.baseline_watts is None
            else round(self.baseline_watts, 4),
            "samples": [{"t_s": s.t_s, "watts": round(s.watts, 4)} for s in self.samples],
            "baseline_samples": [
                {"t_s": s.t_s, "watts": round(s.watts, 4)} for s in self.baseline_samples
            ],
        }


@runtime_checkable
class EnergyMeter(Protocol):
    """Measures energy between ``start`` and ``stop``. ``stop`` may raise ``MeterError``."""

    source: str

    def start(self) -> None:
        """Begin measuring."""
        ...

    def stop(self) -> EnergyReading:
        """Stop measuring and return the reading."""
        ...


def _from_samples(
    samples: list[EnergySample], duration_s: float, source: str, scope: str, coverage: str
) -> EnergyReading:
    """Energy from a fixed-interval power series: mean watts x wall duration.

    The samples arrive at a fixed interval, so the plain mean equals the time-weighted mean
    up to edge effects at the start and end of the window.
    """
    avg = sum(s.watts for s in samples) / len(samples)
    return EnergyReading(
        energy_j=avg * duration_s,
        avg_watts=avg,
        duration_s=duration_s,
        source=source,
        estimated=False,
        samples=tuple(samples),
        scope=scope,
        coverage=coverage,
    )


def _in_window(samples: list[EnergySample], duration_s: float) -> list[EnergySample]:
    """Samples taken up to ``duration_s`` (later ones arrived while the meter was stopping)."""
    return [s for s in samples if s.t_s <= duration_s + LATE_SAMPLE_TOLERANCE_S]


# --- streaming command meters (macmon, powermetrics) ---------------------------------------


class ProcessLike(Protocol):
    """The slice of ``subprocess.Popen`` the streaming meters use (tests pass a fake)."""

    @property
    def stdout(self) -> Iterable[str] | None:
        """Text output, one line per item."""
        ...

    def poll(self) -> int | None:
        """Exit code, or ``None`` while running."""
        ...

    def terminate(self) -> None:
        """Ask the process to exit (SIGTERM)."""
        ...

    def kill(self) -> None:
        """Force the process to exit (SIGKILL)."""
        ...

    def wait(self, timeout: float | None = None) -> int:
        """Wait for exit."""
        ...


PopenFactory = Callable[[list[str]], ProcessLike]


def _popen_text(command: list[str]) -> subprocess.Popen[str]:
    """Run ``command`` with no stdin (nothing can prompt), stderr merged into stdout."""
    return subprocess.Popen(
        command,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    )


def _terminate(proc: ProcessLike, timeout_s: float) -> None:
    """SIGTERM, wait, then SIGKILL if needed (``sudo`` relays SIGTERM to its child)."""
    if proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        proc.kill()
        with contextlib.suppress(subprocess.TimeoutExpired):
            proc.wait(timeout=timeout_s)


class LineParser(Protocol):
    """Turns a command's output lines into watts; ``scope`` / ``coverage`` say what they cover.

    ``skipped`` counts sample lines that carried no usable power figure.
    """

    scope: str
    coverage: str
    skipped: int

    def feed(self, line: str) -> float | None:
        """Return watts when ``line`` completes a sample, else ``None``."""
        ...


class StreamingMeter:
    """Base for meters that read a long-running command's line output in a thread."""

    source = "stream"

    def __init__(
        self,
        command: list[str],
        parser_factory: Callable[[], LineParser],
        *,
        popen: PopenFactory = _popen_text,
        clock: Clock = time.monotonic,
        stop_timeout_s: float = STOP_TIMEOUT_S,
    ) -> None:
        """Bind the command and its parser.

        Args:
            command: The argv to run (never interactive: stdin is closed).
            parser_factory: Builds a fresh parser for every ``start``.
            popen: Starts the process (tests pass a fake).
            clock: Monotonic seconds (tests pass a fake).
            stop_timeout_s: How long ``stop`` waits for the process and the reader thread.
        """
        self.command = command
        self._parser_factory = parser_factory
        self._popen = popen
        self._clock = clock
        self._stop_timeout_s = stop_timeout_s
        self._proc: ProcessLike | None = None
        self._thread: threading.Thread | None = None
        self._parser: LineParser | None = None
        self._samples: list[EnergySample] = []
        self._tail: deque[str] = deque(maxlen=5)
        self._lock = threading.Lock()
        self._t0 = 0.0

    @property
    def thread(self) -> threading.Thread | None:
        """The reader thread of the current or last run (for tests and diagnostics)."""
        return self._thread

    def start(self) -> None:
        """Start the command and the reader thread.

        Raises:
            MeterError: Already running, or the command could not be started.
        """
        if self._proc is not None:
            raise MeterError(f"{self.source} is already running")
        # Fresh buffers per run, handed to the reader, so a reader that outlived an earlier
        # run (the idle baseline) can never write into this one.
        self._parser = self._parser_factory()
        self._samples = []
        self._tail = deque(maxlen=5)
        self._t0 = self._clock()
        try:
            self._proc = self._popen(self.command)
        except OSError as exc:
            raise MeterError(f"could not run {self.command[0]}: {exc}") from exc
        self._thread = threading.Thread(
            target=self._read,
            args=(self._proc, self._parser, self._samples, self._tail, self._t0),
            name=f"energy-{self.source}",
        )
        self._thread.daemon = True
        self._thread.start()

    def _read(
        self,
        proc: ProcessLike,
        parser: LineParser,
        samples: list[EnergySample],
        tail: deque[str],
        t0: float,
    ) -> None:
        stdout = proc.stdout
        if stdout is None:
            return
        try:
            for line in stdout:
                watts = parser.feed(line)
                if watts is None:
                    if line.strip():
                        tail.append(line.strip()[:200])
                    continue
                with self._lock:
                    samples.append(EnergySample(round(self._clock() - t0, 3), watts))
        except (OSError, ValueError):  # the pipe closed while the process was being stopped
            return

    def stop(self) -> EnergyReading:
        """Stop the command, join the reader, and summarise the samples.

        Raises:
            MeterError: Not running, or no sample arrived (the reason includes the last lines
                the command printed, e.g. a usage error).
        """
        proc, thread, parser = self._proc, self._thread, self._parser
        if proc is None or thread is None or parser is None:
            raise MeterError(f"{self.source} was not started")
        duration = self._clock() - self._t0
        self._proc = None
        _terminate(proc, self._stop_timeout_s)
        thread.join(self._stop_timeout_s)
        with self._lock:
            # Lines that arrive while the process is being stopped are after the run.
            samples = _in_window(list(self._samples), duration)
        if not samples:
            detail = " | ".join(self._tail) or "no output"
            raise MeterError(
                f"{self.source} produced no power samples within the run "
                f"(exit code {proc.poll()}): {detail}"
            )
        reading = _from_samples(samples, duration, self.source, parser.scope, parser.coverage)
        notes = []
        if parser.skipped:
            notes.append(f"{parser.skipped} sample line(s) without the chosen power field skipped")
        if thread.is_alive():
            notes.append("reader thread did not exit; the samples are kept")
        return replace(reading, note="; ".join(notes)) if notes else reading


def _number(value: Any) -> float | None:
    """A finite float from a JSON value, else ``None``."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


# Assumed format: macmon v0.6.x ``macmon pipe`` JSON lines (one object per sample, powers in
# watts: ``cpu_power``, ``gpu_power``, ``ane_power``, ``all_power`` = CPU + GPU + ANE,
# ``sys_power`` = whole-machine power from the SMC, ``ram_power``). Older releases lack
# ``sys_power``; the parser then uses ``all_power``, then the sum of the parts.
MACMON_FORMAT = "macmon v0.6.x pipe JSON lines"
MACMON_FIELDS = ("sys_power", "all_power", "parts")
_MACMON_SCOPES = {
    "sys_power": (
        COVERAGE_WHOLE_MACHINE,
        "whole machine (macmon sys_power from the SMC; includes the display and every other "
        "process)",
    ),
    "all_power": (
        COVERAGE_SOC,
        "SoC: CPU + GPU + ANE (macmon all_power; includes other processes)",
    ),
    "parts": (
        COVERAGE_SOC,
        "SoC: CPU + GPU + ANE (sum of macmon parts; includes other processes)",
    ),
}


class MacmonParser:
    """Parses ``macmon pipe`` lines (see ``MACMON_FORMAT``) from one fixed field.

    The first sample with a power figure fixes the field (``sys_power`` when above 0, else
    ``all_power``, else CPU + GPU + ANE), and every later sample is read from that field
    only; a sample without it is skipped and counted (``skipped``), so one reading never
    averages whole-machine and SoC watts. ``MacmonMeter`` hands the field from the idle
    baseline on to the run, so baseline and run share one scope.
    """

    def __init__(self, field: str | None = None) -> None:
        """Start with ``field`` fixed (one of ``MACMON_FIELDS``), or let the first sample fix it."""
        if field is not None and field not in _MACMON_SCOPES:
            raise ValueError(f"unknown macmon field {field!r}")
        self.field = field
        self.skipped = 0
        self.coverage, self.scope = (
            _MACMON_SCOPES[field] if field is not None else (COVERAGE_UNKNOWN, "unknown")
        )

    @staticmethod
    def _value(data: dict[str, Any], field: str) -> float | None:
        if field == "sys_power":
            system = _number(data.get("sys_power"))
            return system if system is not None and system > 0 else None  # 0 W: not reported
        if field == "all_power":
            return _number(data.get("all_power"))
        parts = [_number(data.get(k)) for k in ("cpu_power", "gpu_power", "ane_power")]
        if any(p is not None for p in parts):
            return sum(p for p in parts if p is not None)
        return None

    def feed(self, line: str) -> float | None:
        """Watts for one JSON line from the fixed field, else ``None``."""
        text = line.strip()
        if not text.startswith("{"):
            return None
        try:
            data = json.loads(text)
        except ValueError:
            return None
        if not isinstance(data, dict):
            return None
        if self.field is not None:
            watts = self._value(data, self.field)
            if watts is None:
                self.skipped += 1
            return watts
        for field in MACMON_FIELDS:
            watts = self._value(data, field)
            if watts is not None:
                self.field = field
                self.coverage, self.scope = _MACMON_SCOPES[field]
                return watts
        self.skipped += 1
        return None


class MacmonMeter(StreamingMeter):
    """Apple Silicon power via ``macmon pipe`` (no root needed). Only when on PATH."""

    source = "macmon"

    def __init__(
        self,
        path: str = "macmon",
        *,
        interval_s: float = SAMPLE_INTERVAL_S,
        popen: PopenFactory = _popen_text,
        clock: Clock = time.monotonic,
    ) -> None:
        """Run ``macmon pipe -i <ms>`` (``-i`` is the sample interval in milliseconds)."""
        self.field: str | None = None  # fixed by the first run's first sample, then kept
        super().__init__(
            [path, "pipe", "-i", str(max(100, int(interval_s * 1000)))],
            lambda: MacmonParser(self.field),
            popen=popen,
            clock=clock,
        )

    def stop(self) -> EnergyReading:
        """Stop as ``StreamingMeter.stop``, keeping the power field for the next run."""
        parser = self._parser
        try:
            return super().stop()
        finally:
            if isinstance(parser, MacmonParser) and parser.field is not None:
                self.field = parser.field

    @classmethod
    def detect(
        cls, which: Callable[[str], str | None] = shutil.which
    ) -> tuple[MacmonMeter | None, str]:
        """A meter when ``macmon`` is on PATH, else ``(None, reason)``."""
        path = which("macmon")
        if not path:
            return None, "macmon not on PATH"
        return cls(path), f"macmon at {path}"


_PM_HEADER = re.compile(r"^\*\*\* Sampled system activity")
_PM_COMBINED = re.compile(r"^Combined Power \(CPU \+ GPU \+ ANE\):\s*([\d.]+)\s*(mW|W)\b")
_PM_PART = re.compile(r"^(CPU|GPU|ANE) Power:\s*([\d.]+)\s*(mW|W)\b")
_PM_PACKAGE = re.compile(r"package power[^:]*:\s*([\d.]+)\s*(mW|W)\b", re.IGNORECASE)


def _watts(value: str, unit: str) -> float:
    return float(value) / 1000 if unit == "mW" else float(value)


class PowermetricsParser:
    """Parses ``powermetrics --samplers cpu_power,gpu_power,ane_power`` text output.

    One sample per ``*** Sampled system activity`` block: the ``Combined Power (CPU + GPU +
    ANE)`` line on Apple Silicon; on Intel Macs the ``... package power ...: N W`` line; and if
    neither appears, the sum of the block's ``CPU`` / ``GPU`` / ``ANE Power`` lines (emitted
    when the next block starts, so the last partial block is dropped).
    """

    def __init__(self) -> None:
        """Start outside any block."""
        self.scope = "SoC: CPU + GPU + ANE (powermetrics; includes other processes)"
        self.coverage = COVERAGE_SOC
        self.skipped = 0
        self._parts: dict[str, float] = {}
        self._emitted = False

    def feed(self, line: str) -> float | None:
        """Watts when ``line`` completes a sample, else ``None``."""
        text = line.strip()
        if _PM_HEADER.match(text):
            pending = None if self._emitted or not self._parts else sum(self._parts.values())
            self._parts, self._emitted = {}, False
            return pending
        if self._emitted:
            return None
        combined = _PM_COMBINED.match(text)
        if combined:
            self._emitted = True
            return _watts(combined.group(1), combined.group(2))
        package = _PM_PACKAGE.search(text)
        if package:
            self._emitted = True
            self.scope = "CPU package (powermetrics on Intel; includes other processes)"
            self.coverage = COVERAGE_CPU_PACKAGE
            return _watts(package.group(1), package.group(2))
        part = _PM_PART.match(text)
        if part:
            self._parts[part.group(1)] = _watts(part.group(2), part.group(3))
        return None


def _exit_code(command: list[str]) -> int:
    """Run ``command`` silently with no stdin and a timeout; return its exit code."""
    return subprocess.run(
        command,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=5,
        check=False,
    ).returncode


def _help_text(command: list[str]) -> str:
    """Run a ``-h`` command (no root, no stdin, 5 s timeout) and return what it printed."""
    done = subprocess.run(
        command,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=5,
        check=False,
    )
    return done.stdout + done.stderr


PM_SAMPLERS = "cpu_power,gpu_power,ane_power"  # research plan E5; ANE is its own sampler
PM_SAMPLERS_NO_ANE = "cpu_power,gpu_power"  # when this powermetrics lists no ane_power


class PowermetricsMeter(StreamingMeter):
    """macOS ``powermetrics`` through ``sudo -n -k`` (never asks for a password).

    ``-n`` makes sudo fail instead of prompting; ``-k`` makes it ignore cached credentials, so
    only a NOPASSWD sudoers rule qualifies (a developer who ran ``sudo`` in the same terminal
    a minute ago does not silently start a root process).
    """

    source = "powermetrics"

    def __init__(
        self,
        path: str = "/usr/bin/powermetrics",
        *,
        sudo: str = "sudo",
        samplers: str = PM_SAMPLERS,
        interval_s: float = SAMPLE_INTERVAL_S,
        popen: PopenFactory = _popen_text,
        clock: Clock = time.monotonic,
    ) -> None:
        """Run ``sudo -n -k powermetrics --samplers <samplers> -i <ms> -b 1``.

        ``-b 1`` asks powermetrics for line-buffered output, so samples arrive as they are
        taken instead of in 4 KB chunks.
        """
        super().__init__(
            [
                sudo,
                "-n",
                "-k",
                path,
                "--samplers",
                samplers,
                "-i",
                str(max(100, int(interval_s * 1000))),
                "-b",
                "1",
            ],
            PowermetricsParser,
            popen=popen,
            clock=clock,
        )

    @classmethod
    def detect(
        cls,
        which: Callable[[str], str | None] = shutil.which,
        run: Callable[[list[str]], int] = _exit_code,
        platform: str = sys.platform,
        help_text: Callable[[list[str]], str] = _help_text,
    ) -> tuple[PowermetricsMeter | None, str]:
        """A meter when on macOS with powermetrics and a NOPASSWD sudo rule, else ``(None, why)``.

        Two checks, both with ``-n -k`` (fail instead of prompting; ignore cached
        credentials): ``sudo -n -k true`` (a rule for every command), then ``sudo -n -k -l
        <powermetrics>`` (a rule for powermetrics alone; this second check can still fail
        when other sudoers entries need a password, because listing then asks for one).

        Args:
            which: PATH lookup (tests pass a fake).
            run: Runs a command and returns its exit code. Tests pass a fake.
            platform: ``sys.platform``.
            help_text: Returns ``powermetrics -h`` output (no root needed), to see whether the
                ``ane_power`` sampler exists. Tests pass a fake.
        """
        if platform != "darwin":
            return None, "powermetrics is macOS only"
        path = which("powermetrics")
        if not path:
            return None, "powermetrics not found"
        sudo = which("sudo")
        if not sudo:
            return None, "sudo not found"
        how = None
        for command, label in (
            ([sudo, "-n", "-k", "true"], "NOPASSWD rule for all commands"),
            ([sudo, "-n", "-k", "-l", path], "NOPASSWD rule for powermetrics"),
        ):
            try:
                code = run(command)
            except (OSError, subprocess.SubprocessError) as exc:
                return None, f"`{' '.join(command[1:])}` could not run: {exc}"
            if code == 0:
                how = label
                break
        if how is None:
            return None, (
                "no NOPASSWD sudo rule for powermetrics (`sudo -n -k` failed; cached sudo "
                "credentials are ignored on purpose)"
            )
        try:
            has_ane = "ane_power" in help_text([path, "-h"])
        except (OSError, subprocess.SubprocessError):
            has_ane = False
        samplers = PM_SAMPLERS if has_ane else PM_SAMPLERS_NO_ANE
        return cls(path, sudo=sudo, samplers=samplers), (
            f"powermetrics at {path} via sudo -n -k ({how}; samplers {samplers})"
        )


# --- RAPL (Linux) ------------------------------------------------------------------------

_RAPL_PACKAGE_DIR = re.compile(r"^intel-rapl:\d+$")


class RaplMeter:
    """Linux Intel/AMD RAPL package energy counters under ``/sys/class/powercap``.

    Reads ``intel-rapl:<n>/energy_uj`` of every package domain (``name`` starts with
    ``package``; sub-domains such as ``intel-rapl:0:0`` are inside the package and skipped),
    in a thread every ``interval_s``, so counter wraparound (at ``max_energy_range_uj``) is
    handled however long the run is. Since Linux 5.10 ``energy_uj`` is root-only by default
    (CVE-2020-8694), so this meter is often unavailable without a udev rule or ``chmod``.
    """

    source = "rapl"

    def __init__(
        self,
        root: Path = RAPL_ROOT,
        *,
        interval_s: float = SAMPLE_INTERVAL_S,
        clock: Clock = time.monotonic,
        stop_timeout_s: float = STOP_TIMEOUT_S,
    ) -> None:
        """Bind to a sysfs root (tests pass a temporary directory)."""
        self.root = Path(root)
        self._interval_s = interval_s
        self._clock = clock
        self._stop_timeout_s = stop_timeout_s
        self._domains: list[tuple[Path, int]] = []
        self._last: list[int] = []
        self._total_uj = 0
        self._samples: list[EnergySample] = []
        self._t0 = self._t_last = 0.0
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._error: str | None = None

    @property
    def thread(self) -> threading.Thread | None:
        """The sampling thread of the current or last run."""
        return self._thread

    @staticmethod
    def package_domains(root: Path) -> list[Path]:
        """Top-level package domains under ``root`` (sorted)."""
        if not root.is_dir():
            return []
        domains = []
        for path in sorted(root.iterdir()):
            if not _RAPL_PACKAGE_DIR.match(path.name):
                continue
            try:
                name = (path / "name").read_text(encoding="utf-8").strip()
            except OSError:
                continue
            if name.startswith("package"):
                domains.append(path)
        return domains

    @classmethod
    def detect(cls, root: Path = RAPL_ROOT) -> tuple[RaplMeter | None, str]:
        """A meter when package domains exist and are readable, else ``(None, reason)``."""
        domains = cls.package_domains(Path(root))
        if not domains:
            return None, f"no RAPL package domains under {root}"
        for domain in domains:
            try:
                int((domain / "energy_uj").read_text(encoding="utf-8"))
                int((domain / "max_energy_range_uj").read_text(encoding="utf-8"))
            except PermissionError:
                return None, f"{domain / 'energy_uj'} is not readable (root-only since Linux 5.10)"
            except (OSError, ValueError) as exc:
                return None, f"{domain} unreadable: {exc}"
        return cls(Path(root)), f"{len(domains)} RAPL package domain(s)"

    def _read(self) -> list[int]:
        return [
            int((d / "energy_uj").read_text(encoding="utf-8").strip()) for d, _ in self._domains
        ]

    def start(self) -> None:
        """Read the counters once and start the sampling thread.

        Raises:
            MeterError: No readable package domain.
        """
        if self._thread is not None and self._thread.is_alive():
            raise MeterError("rapl is already running")
        try:
            self._domains = [
                (d, int((d / "max_energy_range_uj").read_text(encoding="utf-8").strip()))
                for d in self.package_domains(self.root)
            ]
            if not self._domains:
                raise MeterError(f"no RAPL package domains under {self.root}")
            self._last = self._read()
        except (OSError, ValueError) as exc:
            raise MeterError(f"rapl could not read counters: {exc}") from exc
        self._total_uj = 0
        self._samples = []
        self._error = None
        self._t0 = self._t_last = self._clock()
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="energy-rapl")
        self._thread.daemon = True
        self._thread.start()

    def sample(self) -> None:
        """Take one reading now: add the counter deltas (wraparound-corrected) to the total.

        The sampling thread calls this every interval; ``stop`` calls it once more at the end.
        """
        with self._lock:
            now = self._clock()
            values = self._read()
            delta_uj = 0
            for i, ((_, max_range), value) in enumerate(zip(self._domains, values, strict=True)):
                step = value - self._last[i]
                if step < 0:  # the counter wrapped past max_energy_range_uj
                    step += max_range
                delta_uj += step
            self._last = values
            self._total_uj += delta_uj
            elapsed = now - self._t_last
            if elapsed > 0:
                self._samples.append(
                    EnergySample(round(now - self._t0, 3), delta_uj / 1e6 / elapsed)
                )
                self._t_last = now

    def _loop(self) -> None:
        while not self._stop.wait(self._interval_s):
            try:
                self.sample()
            except (OSError, ValueError) as exc:
                self._error = str(exc)
                return

    def stop(self) -> EnergyReading:
        """Stop the thread, take a final reading, and return the energy.

        Raises:
            MeterError: Not started, or the counters became unreadable.
        """
        thread = self._thread
        if thread is None:
            raise MeterError("rapl was not started")
        self._stop.set()
        thread.join(self._stop_timeout_s)
        try:
            self.sample()
        except (OSError, ValueError) as exc:
            raise MeterError(f"rapl final read failed: {exc}") from exc
        if self._error:
            raise MeterError(f"rapl sampling failed: {self._error}")
        duration = self._t_last - self._t0
        energy_j = self._total_uj / 1e6
        return EnergyReading(
            energy_j=energy_j,
            avg_watts=energy_j / duration if duration > 0 else 0.0,
            duration_s=duration,
            source=self.source,
            estimated=False,
            samples=tuple(self._samples),
            scope=(
                f"CPU package ({len(self._domains)} RAPL package domain(s); includes other "
                "processes; excludes a discrete GPU, the display and the rest of the machine)"
            ),
            coverage=COVERAGE_CPU_PACKAGE,
        )


# --- nvidia-smi (CUDA) -------------------------------------------------------------------

NVIDIA_QUERY = ["--query-gpu=power.draw", "--format=csv,noheader,nounits"]


def parse_nvidia_smi_power(stdout: str) -> float | None:
    """Total board power from ``nvidia-smi --query-gpu=power.draw --format=csv,noheader,nounits``.

    One line per GPU, in watts; lines such as ``[N/A]`` or ``[Not Supported]`` are skipped.
    Returns the sum over GPUs, or ``None`` when no line had a number.
    """
    total, seen = 0.0, False
    for line in stdout.splitlines():
        text = line.strip()
        try:
            value = float(text)
        except ValueError:
            continue
        total += value
        seen = True
    return total if seen else None


def _nvidia_smi_stdout(command: list[str]) -> str:
    """Run one nvidia-smi query (no stdin, 5 s timeout) and return its output."""
    return subprocess.run(
        command,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=5,
        check=True,
    ).stdout


class NvidiaSmiMeter:
    """GPU board power from repeated ``nvidia-smi`` queries in a thread, summed over GPUs.

    On recent drivers ``power.draw`` is a one-second average, so very short runs are smoothed.
    Every GPU counts, including idle ones (the baseline removes their idle draw).
    """

    source = "nvidia-smi"

    def __init__(
        self,
        path: str = "nvidia-smi",
        *,
        run: Callable[[list[str]], str] = _nvidia_smi_stdout,
        interval_s: float = SAMPLE_INTERVAL_S,
        clock: Clock = time.monotonic,
        stop_timeout_s: float = STOP_TIMEOUT_S,
    ) -> None:
        """Bind the binary and the command runner (tests pass a fake runner)."""
        self.command = [path, *NVIDIA_QUERY]
        self._run = run
        self._interval_s = interval_s
        self._clock = clock
        self._stop_timeout_s = stop_timeout_s
        self._samples: list[EnergySample] = []
        self._errors: deque[str] = deque(maxlen=3)
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._t0 = 0.0

    @property
    def thread(self) -> threading.Thread | None:
        """The sampling thread of the current or last run."""
        return self._thread

    @classmethod
    def detect(
        cls,
        which: Callable[[str], str | None] = shutil.which,
        run: Callable[[list[str]], str] = _nvidia_smi_stdout,
    ) -> tuple[NvidiaSmiMeter | None, str]:
        """A meter when ``nvidia-smi`` is on PATH and reports a power number."""
        path = which("nvidia-smi")
        if not path:
            return None, "nvidia-smi not on PATH"
        try:
            watts = parse_nvidia_smi_power(run([path, *NVIDIA_QUERY]))
        except (OSError, subprocess.SubprocessError) as exc:
            return None, f"nvidia-smi query failed: {exc}"
        if watts is None:
            return None, "nvidia-smi reports no power.draw (unsupported GPU or driver)"
        return cls(path, run=run), f"nvidia-smi at {path}"

    def start(self) -> None:
        """Start the sampling thread (it samples at once, then every interval).

        Raises:
            MeterError: Already running.
        """
        if self._thread is not None and self._thread.is_alive():
            raise MeterError("nvidia-smi is already running")
        # Fresh buffers and stop flag per run, so a query that outlived an earlier run (a hung
        # nvidia-smi during the idle baseline) can never write into this one.
        self._samples = []
        self._errors = deque(maxlen=3)
        self._stop = threading.Event()
        self._t0 = self._clock()
        self._thread = threading.Thread(
            target=self._loop,
            args=(self._samples, self._errors, self._stop, self._t0),
            name="energy-nvidia-smi",
        )
        self._thread.daemon = True
        self._thread.start()

    def _loop(
        self,
        samples: list[EnergySample],
        errors: deque[str],
        stop: threading.Event,
        t0: float,
    ) -> None:
        while True:
            try:
                watts = parse_nvidia_smi_power(self._run(self.command))
            except (OSError, subprocess.SubprocessError) as exc:
                errors.append(str(exc)[:200])
                watts = None
            if watts is not None:
                with self._lock:
                    samples.append(EnergySample(round(self._clock() - t0, 3), watts))
            if stop.wait(self._interval_s):
                return

    def stop(self) -> EnergyReading:
        """Stop the thread and summarise the samples.

        Raises:
            MeterError: Not started, or no sample arrived.
        """
        thread = self._thread
        if thread is None:
            raise MeterError("nvidia-smi was not started")
        duration = self._clock() - self._t0
        self._stop.set()
        thread.join(self._stop_timeout_s)
        with self._lock:
            samples = _in_window(list(self._samples), duration)  # a query in flight at stop
        if not samples:
            raise MeterError(
                "nvidia-smi produced no power samples within the run: "
                + (" | ".join(self._errors) or "none")
            )
        return _from_samples(
            samples,
            duration,
            self.source,
            "GPU board power, all GPUs summed (nvidia-smi; excludes the CPU and the rest of "
            "the machine)",
            COVERAGE_GPU_BOARD,
        )


# --- the estimate and the guard ----------------------------------------------------------


class EstimateMeter:
    """No measurement: ``local_power_watts`` x wall time, always ``estimated=True``."""

    source = "estimate"

    def __init__(self, watts: float = DEFAULT_ESTIMATE_WATTS, *, clock: Clock = time.monotonic):
        """Use ``watts`` as the assumed draw."""
        self.watts = float(watts)
        self._clock = clock
        self._t0: float | None = None

    @classmethod
    def from_settings(cls, settings: Mapping[str, Any]) -> EstimateMeter:
        """Build from the settings dict (``local_power_watts``)."""
        return cls(float(settings.get("local_power_watts", DEFAULT_ESTIMATE_WATTS)))

    def start(self) -> None:
        """Remember the start time."""
        self._t0 = self._clock()

    def stop(self) -> EnergyReading:
        """Watts x seconds since ``start`` (0 s if never started)."""
        duration = self._clock() - self._t0 if self._t0 is not None else 0.0
        self._t0 = None
        return EnergyReading(
            energy_j=self.watts * duration,
            avg_watts=self.watts,
            duration_s=duration,
            source=self.source,
            estimated=True,
            scope=f"estimate: local_power_watts setting ({self.watts:g} W) x wall time",
            coverage=COVERAGE_ESTIMATE,
        )


class GuardedMeter:
    """Wraps a real meter (or none) so that energy measurement never fails an evaluation.

    ``start`` first samples a short idle baseline with the real meter (``baseline_s``), then
    starts it for the run; the estimate always runs alongside. ``stop`` returns the real
    reading with the baseline attached, or, when the real meter failed at start or stop (or
    there is none), the estimate with the reason in ``note``. Neither method raises.
    """

    def __init__(
        self,
        inner: EnergyMeter | None,
        estimate: EstimateMeter,
        *,
        note: str | None = None,
        baseline_s: float = BASELINE_SECONDS,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        """Bind the real meter, the fallback estimate, and the selection note."""
        self.inner = inner
        self.estimate = estimate
        self.note = note
        self.baseline_s = baseline_s
        self._sleep = sleep
        self._running = False
        self._failure: str | None = None
        self._baseline: EnergyReading | None = None
        self._baseline_note: str | None = None

    @property
    def source(self) -> str:
        """The real meter's name, or ``estimate``."""
        return self.inner.source if self.inner is not None else self.estimate.source

    def start(self) -> None:
        """Measure the idle baseline, then start measuring the run. Never raises."""
        self._running, self._failure = False, None
        self._baseline, self._baseline_note = None, None
        inner = self.inner
        if inner is not None:
            if self.baseline_s > 0:
                self._measure_baseline(inner)
            try:
                inner.start()
                self._running = True
            except Exception as exc:  # any meter failure must leave the evaluation running
                self._failure = f"{inner.source} failed at start: {exc}"
        self.estimate.start()

    def _measure_baseline(self, inner: EnergyMeter) -> None:
        try:
            inner.start()
        except Exception as exc:
            self._baseline_note = f"idle baseline unavailable: {exc}"
            return
        self._sleep(self.baseline_s)
        try:
            self._baseline = inner.stop()
        except Exception as exc:
            self._baseline_note = f"idle baseline unavailable: {exc}"

    def stop(self) -> EnergyReading:
        """The real reading (with baseline) or the estimate (with the reason). Never raises."""
        estimate = self.estimate.stop()
        inner = self.inner
        if inner is not None and self._running:
            self._running = False
            try:
                reading = inner.stop()
            except Exception as exc:
                self._failure = f"{inner.source} failed at stop: {exc}"
            else:
                baseline = self._baseline
                baseline_note = self._baseline_note
                if baseline is not None and (
                    baseline.coverage != reading.coverage or baseline.scope != reading.scope
                ):
                    # A net figure from two different scopes would be meaningless.
                    baseline_note = (
                        f"idle baseline dropped: it measured {baseline.scope!r}, "
                        f"the run {reading.scope!r}"
                    )
                    baseline = None
                notes = [self.note, reading.note, baseline_note]
                return replace(
                    reading,
                    baseline_watts=baseline.avg_watts if baseline is not None else None,
                    baseline_samples=baseline.samples if baseline is not None else (),
                    note="; ".join(n for n in notes if n) or None,
                )
        notes = [self._failure, self.note]
        return replace(estimate, note="; ".join(n for n in notes if n) or None)


Detector = Callable[[], tuple[EnergyMeter | None, str]]


def default_detectors() -> dict[str, Detector]:
    """The real availability checks, by meter name."""
    return {
        "macmon": MacmonMeter.detect,
        "powermetrics": PowermetricsMeter.detect,
        "rapl": RaplMeter.detect,
        "nvidia": NvidiaSmiMeter.detect,
    }


class _EnergyEnv(BaseSettings):
    """``NEXUS_ENERGY_METER`` read exactly like ``nexus.config.Settings`` reads every ``NEXUS_*``.

    Same prefix and ``.env`` files (the repository root's, then ``backend/``'s), so the
    variable works from the shell or from ``.env`` like the others. ``config.py`` has no
    ``energy_meter`` field yet; this keeps M8 self-contained until it does.
    """

    model_config = SettingsConfigDict(
        env_prefix="NEXUS_",
        env_file=Settings.model_config.get("env_file"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    energy_meter: str | None = None


def _env_value(env: Mapping[str, str] | None) -> tuple[str | None, str]:
    """``(value, origin)`` of ``NEXUS_ENERGY_METER``: the given mapping, else environ + ``.env``."""
    if env is not None:
        return env.get(ENV_VAR) or None, f"env {ENV_VAR}"
    if os.environ.get(ENV_VAR):
        return os.environ[ENV_VAR], f"env {ENV_VAR}"
    try:
        value = _EnergyEnv().energy_meter
    except Exception:  # an unreadable or malformed .env must not stop an evaluation
        return None, f"env {ENV_VAR}"
    return value or None, f".env {ENV_VAR}"


def meter_preference(
    settings: Mapping[str, Any] | None = None,
    env: Mapping[str, str] | None = None,
    *,
    read_env: bool = True,
) -> tuple[str, str]:
    """Which meter is requested: ``NEXUS_ENERGY_METER`` > setting ``energy_meter`` > auto.

    Args:
        settings: The settings dict (``energy_meter``).
        env: The environment to read; ``None`` reads ``os.environ`` and then ``.env`` (as
            ``nexus.config.Settings`` does).
        read_env: False ignores ``NEXUS_ENERGY_METER`` (the app runs with ``env=test``).

    Returns:
        ``(choice, origin)``; an unknown value becomes ``auto`` and the origin says so.
    """
    raw, origin = _env_value(env) if read_env else (None, "")
    if not raw:
        if (settings or {}).get("energy_meter"):
            raw, origin = str((settings or {})["energy_meter"]), "setting energy_meter"
        else:
            return "auto", "default"
    choice = raw.strip().lower()
    if choice not in METER_CHOICES:
        return "auto", f"unknown meter {raw!r} from {origin}, using auto"
    return choice, origin


def _detect(detector: Detector | None, name: str) -> tuple[EnergyMeter | None, str]:
    if detector is None:
        return None, f"no detector for {name}"
    try:
        return detector()
    except Exception as exc:  # a broken probe must not stop the evaluation
        return None, f"detection failed: {exc}"


def _macos_major(mac_version: str) -> int | None:
    """``27`` from ``platform.mac_ver()[0]`` (``"27.2.1"``); ``None`` off macOS."""
    head = mac_version.split(".", 1)[0]
    return int(head) if head.isdigit() else None


def auto_order(device: str | None = None, mac_version: str = "") -> tuple[list[str], list[str]]:
    """The meters ``auto`` tries, in order, and the ones it skips (with why).

    The roadmap's order is macmon -> powermetrics -> rapl -> nvidia. Two changes: with the
    backend on CUDA, nvidia goes first (the work is on the GPU, which RAPL does not see); and
    on macOS 27 or later macmon is left out, because the research plan (E5) reports its power
    readings as broken there and measures with powermetrics instead. ``NEXUS_ENERGY_METER=
    macmon`` still selects it explicitly.

    Args:
        device: The torch device, when known.
        mac_version: ``platform.mac_ver()[0]`` (empty off macOS).

    Returns:
        ``(order, skipped)`` where ``skipped`` holds ``"name: reason"`` strings.
    """
    order: list[str] = list(AUTO_ORDER)
    skipped: list[str] = []
    major = _macos_major(mac_version)
    if major is not None and major >= MACMON_UNTRUSTED_FROM_MACOS:
        order.remove("macmon")
        skipped.append(
            f"macmon: skipped on macOS {major} (power readings reported broken from macOS "
            f"{MACMON_UNTRUSTED_FROM_MACOS}, research plan E5; NEXUS_ENERGY_METER=macmon "
            "forces it)"
        )
    if device and device.startswith("cuda"):
        order.remove("nvidia")
        order.insert(0, "nvidia")
    return order, skipped


def select_meter(
    settings: Mapping[str, Any] | None = None,
    *,
    preference: str | None = None,
    backend_name: str | None = None,
    device: str | None = None,
    env: Mapping[str, str] | None = None,
    detectors: Mapping[str, Detector] | None = None,
    baseline_s: float = BASELINE_SECONDS,
    app_env: str | None = None,
    mac_version: str | None = None,
) -> GuardedMeter:
    """Pick the energy meter for one evaluation (the service reuses it for every candidate).

    ``auto`` tries the meters of ``auto_order`` and falls back to the estimate. On the
    ``mock`` backend ``auto`` goes straight to the estimate (there is no real model work to
    measure, and tests must never probe sudo). An explicit choice (``preference``,
    ``NEXUS_ENERGY_METER`` or the setting) is honoured on any backend and falls back to the
    estimate, with the reason, when that meter is unavailable. When the app runs with
    ``env=test``, ``NEXUS_ENERGY_METER`` is ignored, so a developer's shell or ``.env`` cannot
    make the test suite run sudo or a real meter.

    Args:
        settings: The settings dict (``energy_meter``, ``local_power_watts``).
        preference: Overrides env and setting (one of ``METER_CHOICES``).
        backend_name: mlx / torch / mock.
        device: The torch device (``cuda`` / ``cpu``), when known.
        env: Environment (defaults to ``os.environ`` plus ``.env``).
        detectors: Availability checks by meter name (tests pass fakes).
        baseline_s: Idle baseline before the run, for real meters.
        app_env: ``nexus.config.Settings.env`` (``dev`` / ``test`` / ``prod``) when known.
        mac_version: ``platform.mac_ver()[0]``; read from this machine when ``None``.

    Returns:
        A ``GuardedMeter`` whose ``note`` records how it was chosen.
    """
    settings = settings or {}
    estimate = EstimateMeter.from_settings(settings)
    test_mode = app_env == "test"
    ignored_env = ""
    if test_mode:
        value, _ = _env_value(env) if env is not None else (os.environ.get(ENV_VAR), "")
        if value:
            ignored_env = f"; {ENV_VAR}={value} ignored because the app runs with env=test"
    if preference:
        choice = preference.strip().lower()
        origin = "argument"
        if choice not in METER_CHOICES:
            choice, origin = "auto", f"unknown meter {preference!r}, using auto"
    else:
        choice, origin = meter_preference(settings, env, read_env=not test_mode)

    def found() -> Mapping[str, Detector]:  # built only when a meter is actually probed
        return default_detectors() if detectors is None else detectors

    if choice == "estimate":
        return GuardedMeter(None, estimate, note=f"estimate requested ({origin}){ignored_env}")
    if choice != "auto":
        meter, why = _detect(found().get(choice), choice)
        if meter is None:
            return GuardedMeter(
                None,
                estimate,
                note=f"{choice} requested ({origin}) but unavailable: {why}{ignored_env}",
            )
        return GuardedMeter(
            meter,
            estimate,
            note=f"{choice} requested ({origin}): {why}{ignored_env}",
            baseline_s=baseline_s,
        )

    if backend_name == "mock":
        return GuardedMeter(
            None,
            estimate,
            note="auto on the mock backend: no real model work to measure, using the estimate"
            + ignored_env,
        )
    order, tried = auto_order(device, platform.mac_ver()[0] if mac_version is None else mac_version)
    available = found()
    for name in order:
        meter, why = _detect(available.get(name), name)
        if meter is not None:
            tried_text = f" (after {'; '.join(tried)})" if tried else ""
            return GuardedMeter(
                meter,
                estimate,
                note=f"auto picked {name}: {why}{tried_text}{ignored_env}",
                baseline_s=baseline_s,
            )
        tried.append(f"{name}: {why}")
    return GuardedMeter(
        None, estimate, note="auto found no real meter (" + "; ".join(tried) + ")" + ignored_env
    )
