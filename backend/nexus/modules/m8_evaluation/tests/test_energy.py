"""M8 energy meters: parsers, math, fallbacks and selection, all with fixtures and fakes.

Nothing here runs sudo, macmon, powermetrics or nvidia-smi: every process and probe is faked.
"""

import os
import subprocess
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from nexus.modules.m8_evaluation.energy import (
    AUTO_ORDER,
    ENV_VAR,
    PM_SAMPLERS,
    PM_SAMPLERS_NO_ANE,
    Detector,
    EnergyMeter,
    EnergyReading,
    EnergySample,
    EstimateMeter,
    GuardedMeter,
    MacmonMeter,
    MacmonParser,
    MeterError,
    NvidiaSmiMeter,
    PowermetricsMeter,
    PowermetricsParser,
    RaplMeter,
    _in_window,
    auto_order,
    meter_preference,
    parse_nvidia_smi_power,
    select_meter,
)

FIXTURES = Path(__file__).parent / "fixtures"


class FakeClock:
    """A clock the test moves by hand."""

    def __init__(self, now: float = 0.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


class FakeProcess:
    """A Popen stand-in: yields the given lines, then (if ``block``) waits for terminate().

    ``late_lines`` are printed after terminate() (a process that is slow to exit), and
    ``on_terminate`` runs first (the tests move the fake clock there).
    """

    def __init__(
        self,
        lines: list[str],
        *,
        block: bool = True,
        exit_code: int = 0,
        late_lines: list[str] | None = None,
        on_terminate: Callable[[], None] | None = None,
    ) -> None:
        self._lines = lines
        self._block = block
        self._late = late_lines or []
        self._on_terminate = on_terminate
        self._done = threading.Event()
        self.exit_code = exit_code
        self.terminated = False
        self.read = 0

    @property
    def stdout(self) -> Iterator[str]:
        return self._iterate()

    def _iterate(self) -> Iterator[str]:
        for line in self._lines:
            yield line
            self.read += 1
        if self._block:
            self._done.wait(5)
        yield from self._late

    def poll(self) -> int | None:
        return self.exit_code if self._done.is_set() or not self._block else None

    def terminate(self) -> None:
        self.terminated = True
        if self._on_terminate is not None:
            self._on_terminate()
        self._done.set()

    def kill(self) -> None:
        self._done.set()

    def wait(self, timeout: float | None = None) -> int:
        self._done.wait(timeout)
        return self.exit_code


def _lines(name: str) -> list[str]:
    return (FIXTURES / name).read_text(encoding="utf-8").splitlines(keepends=True)


# --- macmon --------------------------------------------------------------------------------


def test_macmon_parser_fixes_one_field_for_the_whole_reading() -> None:
    parser = MacmonParser()
    watts = [parser.feed(line) for line in _lines("macmon_pipe.jsonl")]
    # The first sample fixes sys_power (whole machine). The last fixture line lacks it: it is
    # skipped and counted, never averaged in as SoC watts (one scope per reading).
    assert watts == [18.4, 21.6, None, None]
    assert parser.field == "sys_power" and parser.skipped == 1
    assert parser.coverage == "whole_machine" and parser.scope.startswith("whole machine")
    assert parser.feed('{"sys_power": 0, "all_power": 4.5}') is None  # 0 W system: skipped
    assert parser.skipped == 2
    assert parser.feed('{"timestamp": "x"}') is None and parser.feed("[1, 2]") is None

    old = MacmonParser()  # a release without sys_power: all_power is fixed, then kept
    assert old.feed(_lines("macmon_pipe.jsonl")[3]) == 5.0
    assert old.field == "all_power" and old.coverage == "soc"
    assert old.feed(_lines("macmon_pipe.jsonl")[0]) == 5.72  # its all_power, not sys_power
    parts = MacmonParser()
    assert parts.feed('{"cpu_power": 1.0, "gpu_power": 2.0}') == 3.0
    assert parts.field == "parts" and parts.scope.startswith("SoC")
    fixed = MacmonParser("all_power")
    assert fixed.feed(_lines("macmon_pipe.jsonl")[0]) == 5.72
    with pytest.raises(ValueError, match="unknown macmon field"):
        MacmonParser("watts")


def test_macmon_meter_keeps_the_baseline_field_for_the_run() -> None:
    no_sys = '{"cpu_power": 1.0, "gpu_power": 2.0, "all_power": 3.0}\n'
    both = '{"all_power": 6.0, "sys_power": 20.0}\n'
    batches = [[no_sys, no_sys], [both, both]]  # the idle baseline, then the run

    def popen(_command: list[str]) -> FakeProcess:
        return FakeProcess(batches.pop(0))

    clock = FakeClock(0.0)
    meter = MacmonMeter(popen=popen, clock=clock)
    guarded = GuardedMeter(meter, EstimateMeter(30.0), sleep=lambda _s: None)
    guarded.start()
    clock.now = 10.0
    reading = guarded.stop()
    assert meter.field == "all_power"
    assert reading.avg_watts == 6.0  # all_power, as in the baseline; sys_power is not mixed in
    assert reading.baseline_watts == 3.0 and reading.coverage == "soc"


def test_macmon_meter_streams_samples_and_stops_its_thread() -> None:
    started: list[list[str]] = []
    processes: list[FakeProcess] = []

    def popen(command: list[str]) -> FakeProcess:
        started.append(command)
        processes.append(FakeProcess(_lines("macmon_pipe.jsonl")[:2]))
        return processes[-1]

    clock = FakeClock(100.0)
    meter = MacmonMeter("/opt/homebrew/bin/macmon", popen=popen, clock=clock)
    meter.start()
    clock.now = 104.0
    reading = meter.stop()
    assert started == [["/opt/homebrew/bin/macmon", "pipe", "-i", "500"]]
    assert processes[0].terminated
    assert meter.thread is not None and not meter.thread.is_alive()
    assert [s.watts for s in reading.samples] == [18.4, 21.6]
    assert reading.avg_watts == pytest.approx(20.0)
    assert reading.duration_s == 4.0 and reading.energy_j == pytest.approx(80.0)
    assert reading.source == "macmon" and reading.estimated is False
    assert reading.scope.startswith("whole machine") and reading.coverage == "whole_machine"
    assert meter.field == "sys_power"  # kept for the next run of this meter


def test_streaming_meter_drops_samples_that_arrive_while_stopping() -> None:
    clock = FakeClock(0.0)
    line = _lines("macmon_pipe.jsonl")[0]
    late = '{"sys_power": 99.0}\n'

    def after_the_run() -> None:
        clock.now = 7.0  # the process takes 3 s to exit after the 4 s run

    process = FakeProcess([line, line], late_lines=[late, late], on_terminate=after_the_run)
    meter = MacmonMeter(popen=lambda _cmd: process, clock=clock)
    meter.start()
    deadline = time.monotonic() + 5
    while process.read < 2 and time.monotonic() < deadline:
        time.sleep(0.005)
    clock.now = 4.0
    reading = meter.stop()
    assert [s.watts for s in reading.samples] == [18.4, 18.4]  # the 99 W lines came at 7 s
    assert reading.duration_s == 4.0 and reading.avg_watts == pytest.approx(18.4)
    assert _in_window([EnergySample(4.0, 1.0), EnergySample(4.2, 2.0)], 4.0) == [
        EnergySample(4.0, 1.0)
    ]


def test_streaming_meter_without_samples_raises_with_the_output() -> None:
    meter = MacmonMeter(
        popen=lambda _cmd: FakeProcess(
            ["error: unexpected argument '-i' found\n"], block=False, exit_code=2
        )
    )
    meter.start()
    with pytest.raises(
        MeterError, match=r"no power samples within the run \(exit code 2\).*unexpected argument"
    ):
        meter.stop()

    def refuse(_command: list[str]) -> FakeProcess:
        raise FileNotFoundError("macmon")

    with pytest.raises(MeterError, match="could not run"):
        MacmonMeter(popen=refuse).start()
    with pytest.raises(MeterError, match="not started"):
        MacmonMeter().stop()


def test_macmon_detect_needs_the_binary() -> None:
    assert MacmonMeter.detect(which=lambda _name: None) == (None, "macmon not on PATH")
    meter, why = MacmonMeter.detect(which=lambda name: f"/opt/homebrew/bin/{name}")
    assert isinstance(meter, MacmonMeter) and meter.command[0] == "/opt/homebrew/bin/macmon"
    assert "macmon at" in why


# --- powermetrics --------------------------------------------------------------------------


def test_powermetrics_parser_apple_silicon_fixture() -> None:
    parser = PowermetricsParser()
    watts = [w for line in _lines("powermetrics_apple_silicon.txt") if (w := parser.feed(line))]
    # One sample per block from "Combined Power"; the GPU section's repeat is not added.
    assert watts == [pytest.approx(5.72), pytest.approx(6.28)]
    assert parser.coverage == "soc" and parser.skipped == 0


def test_powermetrics_parser_fallbacks() -> None:
    parser = PowermetricsParser()
    lines = [
        "*** Sampled system activity (x) (500.00ms elapsed) ***",
        "CPU Power: 1000 mW",
        "GPU Power: 2 W",
        "GPU Power: 2 W",  # repeated in the GPU section: counted once
        "ANE Power: 500 mW",
        "*** Sampled system activity (x) (500.00ms elapsed) ***",
    ]
    assert [parser.feed(line) for line in lines][-1] == pytest.approx(3.5)
    intel = PowermetricsParser()
    assert intel.feed("Intel energy model derived package power (CPUs+GT+SA): 3.21W") == 3.21
    assert intel.scope.startswith("CPU package") and intel.coverage == "cpu_package"


def test_powermetrics_meter_runs_sudo_non_interactively() -> None:
    commands: list[list[str]] = []

    def popen(command: list[str]) -> FakeProcess:
        commands.append(command)
        return FakeProcess(_lines("powermetrics_apple_silicon.txt"))

    clock = FakeClock(0.0)
    meter = PowermetricsMeter(
        "/usr/bin/powermetrics", sudo="/usr/bin/sudo", popen=popen, clock=clock
    )
    meter.start()
    clock.now = 2.0
    reading = meter.stop()
    assert commands == [
        [
            "/usr/bin/sudo",
            "-n",  # never prompt
            "-k",  # ignore cached sudo credentials: only a NOPASSWD rule works
            "/usr/bin/powermetrics",
            "--samplers",
            "cpu_power,gpu_power,ane_power",  # the research plan's samplers (E5)
            "-i",
            "500",
            "-b",
            "1",
        ]
    ]
    assert reading.avg_watts == pytest.approx(6.0) and reading.energy_j == pytest.approx(12.0)
    assert reading.source == "powermetrics" and reading.coverage == "soc"


def test_powermetrics_detect_only_with_a_nopasswd_rule() -> None:
    def which(name: str) -> str:
        return f"/usr/bin/{name}"

    def help_with_ane(_command: list[str]) -> str:
        return "    cpu_power  cpu power\n    ane_power  dedicated rail ane power\n"

    calls: list[list[str]] = []

    def refused(command: list[str]) -> int:
        calls.append(command)
        return 1  # what `sudo -n -k ...` returns when a password would be needed

    meter, why = PowermetricsMeter.detect(
        which=which, run=refused, platform="darwin", help_text=help_with_ane
    )
    assert meter is None and "no NOPASSWD sudo rule" in why
    # -n: never prompts; -k: a sudo typed in this terminal minutes ago does not count.
    assert calls == [
        ["/usr/bin/sudo", "-n", "-k", "true"],
        ["/usr/bin/sudo", "-n", "-k", "-l", "/usr/bin/powermetrics"],
    ]

    meter, why = PowermetricsMeter.detect(
        which=which, run=lambda _cmd: 0, platform="darwin", help_text=help_with_ane
    )
    assert isinstance(meter, PowermetricsMeter)
    assert meter.command[:4] == ["/usr/bin/sudo", "-n", "-k", "/usr/bin/powermetrics"]
    assert meter.command[5] == PM_SAMPLERS and "NOPASSWD rule for all commands" in why

    def powermetrics_only(command: list[str]) -> int:
        return 0 if command[3] == "-l" else 1  # sudoers allows powermetrics alone

    meter, why = PowermetricsMeter.detect(
        which=which, run=powermetrics_only, platform="darwin", help_text=lambda _c: "cpu_power"
    )
    assert isinstance(meter, PowermetricsMeter) and "NOPASSWD rule for powermetrics" in why
    assert meter.command[5] == PM_SAMPLERS_NO_ANE  # this powermetrics lists no ane_power

    def must_not_run(_command: list[str]) -> int:
        raise AssertionError("sudo must not be probed off macOS")

    assert PowermetricsMeter.detect(which=which, run=must_not_run, platform="linux")[0] is None
    assert PowermetricsMeter.detect(which=lambda _n: None, run=must_not_run, platform="darwin") == (
        None,
        "powermetrics not found",
    )

    def times_out(command: list[str]) -> int:
        raise subprocess.TimeoutExpired(command, 5)

    meter, why = PowermetricsMeter.detect(which=which, run=times_out, platform="darwin")
    assert meter is None and "could not run" in why


# --- RAPL ----------------------------------------------------------------------------------

MAX_RANGE = 262_143_328_850


def _rapl_domain(root: Path, name: str, label: str, energy_uj: int) -> Path:
    domain = root / name
    domain.mkdir()
    (domain / "name").write_text(f"{label}\n", encoding="utf-8")
    (domain / "energy_uj").write_text(f"{energy_uj}\n", encoding="utf-8")
    (domain / "max_energy_range_uj").write_text(f"{MAX_RANGE}\n", encoding="utf-8")
    return domain


def _set_energy(domain: Path, energy_uj: int) -> None:
    (domain / "energy_uj").write_text(f"{energy_uj}\n", encoding="utf-8")


def test_rapl_meter_sums_packages_and_handles_wraparound(tmp_path: Path) -> None:
    (tmp_path / "intel-rapl").mkdir()  # the control-type directory, not a zone
    pkg0 = _rapl_domain(tmp_path, "intel-rapl:0", "package-0", 1_000_000)
    _rapl_domain(tmp_path, "intel-rapl:0:0", "core", 500)  # inside package-0: skipped
    pkg1 = _rapl_domain(tmp_path, "intel-rapl:1", "package-1", MAX_RANGE - 1_000_000)
    _rapl_domain(tmp_path, "intel-rapl-mmio:0", "package-0", 7)  # MMIO twin: skipped
    assert [d.name for d in RaplMeter.package_domains(tmp_path)] == [
        "intel-rapl:0",
        "intel-rapl:1",
    ]

    clock = FakeClock(10.0)
    meter = RaplMeter(tmp_path, interval_s=3600, clock=clock)  # the thread never ticks here
    meter.start()
    clock.now = 11.0
    _set_energy(pkg0, 3_000_000)  # +2 J
    _set_energy(pkg1, 2_000_000)  # wrapped past the max: +1 J to the top, +2 J after = 3 J
    meter.sample()
    clock.now = 13.0
    _set_energy(pkg0, 7_000_000)  # +4 J
    _set_energy(pkg1, 4_000_000)  # +2 J
    reading = meter.stop()  # takes the final reading
    assert meter.thread is not None and not meter.thread.is_alive()
    assert reading.energy_j == pytest.approx(11.0)
    assert reading.duration_s == 3.0 and reading.avg_watts == pytest.approx(11 / 3)
    assert [(s.t_s, s.watts) for s in reading.samples] == [(1.0, 5.0), (3.0, 3.0)]
    assert reading.source == "rapl" and not reading.estimated
    assert "2 RAPL package domain(s)" in reading.scope and reading.coverage == "cpu_package"


def test_rapl_detect(tmp_path: Path) -> None:
    assert RaplMeter.detect(tmp_path / "missing")[0] is None
    assert "no RAPL package domains" in RaplMeter.detect(tmp_path)[1]
    domain = _rapl_domain(tmp_path, "intel-rapl:0", "package-0", 5)
    meter, why = RaplMeter.detect(tmp_path)
    assert isinstance(meter, RaplMeter) and why == "1 RAPL package domain(s)"
    if os.geteuid() != 0:  # root can read anything, so the permission check needs a user
        (domain / "energy_uj").chmod(0)
        try:
            meter, why = RaplMeter.detect(tmp_path)
            assert meter is None and "not readable" in why
        finally:
            (domain / "energy_uj").chmod(0o644)


# --- nvidia-smi ----------------------------------------------------------------------------


def test_parse_nvidia_smi_power() -> None:
    assert parse_nvidia_smi_power("45.12\n61.30\n") == pytest.approx(106.42)  # two GPUs summed
    assert parse_nvidia_smi_power("[N/A]\n") is None
    assert parse_nvidia_smi_power("[Not Supported]\n70.5\n") == 70.5
    assert parse_nvidia_smi_power("") is None


def test_nvidia_meter_samples_in_a_thread_and_stops() -> None:
    calls: list[list[str]] = []

    def run(command: list[str]) -> str:
        calls.append(command)
        return "50.0\n70.0\n"

    meter = NvidiaSmiMeter("/usr/bin/nvidia-smi", run=run, interval_s=0.01)
    meter.start()
    deadline = time.monotonic() + 5
    while len(calls) < 3 and time.monotonic() < deadline:
        time.sleep(0.005)
    reading = meter.stop()
    assert calls[0] == [
        "/usr/bin/nvidia-smi",
        "--query-gpu=power.draw",
        "--format=csv,noheader,nounits",
    ]
    assert meter.thread is not None and not meter.thread.is_alive()
    assert len(reading.samples) >= 3 and reading.avg_watts == pytest.approx(120.0)
    assert reading.energy_j == pytest.approx(120.0 * reading.duration_s)
    assert reading.source == "nvidia-smi" and reading.coverage == "gpu_board"


def test_nvidia_meter_failures() -> None:
    def broken(command: list[str]) -> str:
        raise subprocess.CalledProcessError(9, command)

    meter = NvidiaSmiMeter(run=broken, interval_s=0.01)
    meter.start()
    with pytest.raises(MeterError, match="no power samples"):
        meter.stop()
    assert NvidiaSmiMeter.detect(which=lambda _n: None) == (None, "nvidia-smi not on PATH")
    meter_or_none, why = NvidiaSmiMeter.detect(
        which=lambda n: f"/usr/bin/{n}", run=lambda _cmd: "[N/A]\n"
    )
    assert meter_or_none is None and "no power.draw" in why
    found, _ = NvidiaSmiMeter.detect(which=lambda n: f"/usr/bin/{n}", run=lambda _cmd: "42\n")
    assert isinstance(found, NvidiaSmiMeter)


# --- estimate, reading, guard --------------------------------------------------------------


def test_estimate_meter_is_watts_times_seconds() -> None:
    clock = FakeClock(0.0)
    meter = EstimateMeter(36.0, clock=clock)
    meter.start()
    clock.now = 10.0
    reading = meter.stop()
    assert reading.energy_j == 360.0 and reading.energy_wh == pytest.approx(0.1)
    assert reading.estimated is True and reading.samples == () and reading.avg_watts == 36.0
    assert reading.coverage == "estimate"
    assert reading.energy_wh_net is None  # no baseline for an estimate
    assert EstimateMeter.from_settings({"local_power_watts": 12}).watts == 12.0
    assert EstimateMeter(5.0).stop().duration_s == 0.0  # never started: nothing claimed


def test_reading_net_energy_and_json() -> None:
    reading = EnergyReading(
        energy_j=100.0,
        avg_watts=25.0,
        duration_s=4.0,
        source="rapl",
        estimated=False,
        samples=(EnergySample(0.5, 25.0),),
        baseline_watts=30.0,  # background load fell during the run
    )
    assert reading.energy_j_net == -20.0  # not clamped: the noise stays visible
    data = reading.to_json()
    assert data["energy_wh"] == pytest.approx(100 / 3600, abs=1e-6)
    assert data["energy_j_net"] == -20.0 and data["samples"] == [{"t_s": 0.5, "watts": 25.0}]


class FakeMeter:
    """A scripted inner meter: each stop() returns (or raises) the next item."""

    source = "fake"

    def __init__(
        self, readings: list[EnergyReading | Exception], start_error: Exception | None = None
    ) -> None:
        self.readings = list(readings)
        self.start_error = start_error
        self.starts = 0

    def start(self) -> None:
        self.starts += 1
        if self.start_error is not None:
            raise self.start_error

    def stop(self) -> EnergyReading:
        item = self.readings.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def _reading(watts: float, seconds: float) -> EnergyReading:
    samples = tuple(EnergySample(float(i), watts) for i in range(3))
    return EnergyReading(watts * seconds, watts, seconds, "fake", False, samples, scope="fake")


def test_guarded_meter_measures_a_baseline_then_the_run() -> None:
    inner = FakeMeter([_reading(10.0, 2.0), _reading(25.0, 4.0)])
    slept: list[float] = []
    meter = GuardedMeter(inner, EstimateMeter(30.0), note="picked fake", sleep=slept.append)
    meter.start()
    reading = meter.stop()
    assert slept == [2.0] and inner.starts == 2  # baseline window, then the run
    assert reading.energy_j == 100.0 and reading.baseline_watts == 10.0
    assert reading.energy_j_net == 60.0 and reading.energy_wh_net == pytest.approx(60 / 3600)
    assert len(reading.baseline_samples) == 3 and reading.note == "picked fake"
    assert reading.estimated is False


def test_guarded_meter_falls_back_to_the_estimate() -> None:
    at_start = GuardedMeter(
        FakeMeter([], start_error=RuntimeError("boom")), EstimateMeter(30.0), sleep=lambda _s: None
    )
    at_start.start()  # must not raise
    reading = at_start.stop()
    assert reading.estimated is True and reading.source == "estimate"
    assert reading.note is not None and "fake failed at start: boom" in reading.note

    at_stop = GuardedMeter(
        FakeMeter([_reading(10.0, 2.0), MeterError("no power samples")]),
        EstimateMeter(30.0),
        note="picked fake",
        sleep=lambda _s: None,
    )
    at_stop.start()
    reading = at_stop.stop()
    assert reading.estimated is True
    assert reading.note == "fake failed at stop: no power samples; picked fake"

    no_baseline = GuardedMeter(
        FakeMeter([MeterError("too short"), _reading(25.0, 4.0)]),
        EstimateMeter(30.0),
        sleep=lambda _s: None,
    )
    no_baseline.start()
    reading = no_baseline.stop()
    assert reading.estimated is False and reading.baseline_watts is None
    assert reading.energy_wh_net is None
    assert reading.note == "idle baseline unavailable: too short"

    nothing = GuardedMeter(None, EstimateMeter(30.0), note="estimate requested")
    nothing.start()
    assert nothing.stop().note == "estimate requested" and nothing.source == "estimate"


def test_guarded_meter_drops_a_baseline_of_another_scope() -> None:
    baseline = EnergyReading(20.0, 10.0, 2.0, "fake", False, scope="SoC", coverage="soc")
    run = EnergyReading(100.0, 25.0, 4.0, "fake", False, scope="machine", coverage="whole_machine")
    meter = GuardedMeter(FakeMeter([baseline, run]), EstimateMeter(30.0), sleep=lambda _s: None)
    meter.start()
    reading = meter.stop()
    assert reading.baseline_watts is None and reading.energy_wh_net is None  # no mixed net
    assert reading.note is not None and reading.note.startswith("idle baseline dropped")


# --- selection -----------------------------------------------------------------------------


def _detectors(available: dict[str, EnergyMeter], calls: list[str]) -> dict[str, Detector]:
    def make(name: str) -> Detector:
        def detect() -> tuple[EnergyMeter | None, str]:
            calls.append(name)
            meter = available.get(name)
            return (meter, f"{name} ok") if meter is not None else (None, f"{name} missing")

        return detect

    return {name: make(name) for name in AUTO_ORDER}


def test_select_meter_auto_order_and_fallback() -> None:
    calls: list[str] = []
    rapl = FakeMeter([])
    meter = select_meter({}, env={}, mac_version="", detectors=_detectors({"rapl": rapl}, calls))
    assert meter.inner is rapl and calls == ["macmon", "powermetrics", "rapl"]
    assert meter.note == (
        "auto picked rapl: rapl ok "
        "(after macmon: macmon missing; powermetrics: powermetrics missing)"
    )

    calls.clear()
    none = select_meter(
        {}, env={}, backend_name="mlx", mac_version="14.6", detectors=_detectors({}, calls)
    )
    assert none.inner is None and calls == list(AUTO_ORDER)
    assert none.note is not None and none.note.startswith("auto found no real meter")

    calls.clear()
    gpu = FakeMeter([])
    cuda = select_meter(
        {},
        env={},
        backend_name="torch",
        device="cuda",
        mac_version="",
        detectors=_detectors({"nvidia": gpu, "rapl": FakeMeter([])}, calls),
    )
    assert cuda.inner is gpu and calls == ["nvidia"]  # GPU work: RAPL would not see it


def test_auto_leaves_macmon_out_on_macos_27() -> None:
    order, skipped = auto_order(None, "27.2.1")
    assert order == ["powermetrics", "rapl", "nvidia"]
    assert len(skipped) == 1 and skipped[0].startswith("macmon: skipped on macOS 27")
    assert auto_order(None, "15.3")[0] == list(AUTO_ORDER)
    assert auto_order(None, "")[0] == list(AUTO_ORDER)  # Linux: the roadmap's order

    calls: list[str] = []
    macmon = FakeMeter([])
    meter = select_meter(
        {},
        env={},
        backend_name="mlx",
        mac_version="27.2.1",
        detectors=_detectors({"macmon": macmon}, calls),
    )
    assert meter.inner is None and "macmon" not in calls  # never picked silently
    assert meter.note is not None and "macmon: skipped on macOS 27" in meter.note
    forced = select_meter(
        {},
        env={ENV_VAR: "macmon"},
        mac_version="27.2.1",
        detectors=_detectors({"macmon": macmon}, []),
    )
    assert forced.inner is macmon  # an explicit choice still works


def test_select_meter_mock_backend_never_probes() -> None:
    calls: list[str] = []
    meter = select_meter(
        {"local_power_watts": 12},
        env={},
        backend_name="mock",
        detectors=_detectors({"macmon": FakeMeter([])}, calls),
    )
    assert meter.inner is None and calls == [] and meter.estimate.watts == 12.0
    assert meter.note is not None and "mock backend" in meter.note


def test_select_meter_env_and_setting_overrides() -> None:
    calls: list[str] = []
    available: dict[str, EnergyMeter] = {"rapl": FakeMeter([]), "macmon": FakeMeter([])}
    detectors = _detectors(available, calls)

    assert select_meter({}, env={ENV_VAR: "estimate"}, detectors=detectors).inner is None
    assert calls == []
    by_setting = select_meter({"energy_meter": "rapl"}, env={}, detectors=detectors)
    assert by_setting.inner is available["rapl"]
    env_wins = select_meter({"energy_meter": "rapl"}, env={ENV_VAR: "MACMON"}, detectors=detectors)
    assert env_wins.inner is available["macmon"]
    assert env_wins.note == f"macmon requested (env {ENV_VAR}): macmon ok"

    # An explicit request is honoured on mock too, and falls back with the reason.
    missing = select_meter({}, env={ENV_VAR: "nvidia"}, backend_name="mock", detectors=detectors)
    assert missing.inner is None
    assert missing.note == f"nvidia requested (env {ENV_VAR}) but unavailable: nvidia missing"

    argument = select_meter({}, preference="rapl", env={ENV_VAR: "macmon"}, detectors=detectors)
    assert argument.inner is available["rapl"]

    assert meter_preference({}, {ENV_VAR: "turbo"}) == (
        "auto",
        f"unknown meter 'turbo' from env {ENV_VAR}, using auto",
    )
    assert meter_preference({"energy_meter": "auto"}, {}) == ("auto", "setting energy_meter")
    assert meter_preference(None, {}) == ("auto", "default")


def test_select_meter_survives_a_broken_probe() -> None:
    def explode() -> tuple[EnergyMeter | None, str]:
        raise RuntimeError("probe crashed")

    meter = select_meter(
        {}, env={}, backend_name="mlx", mac_version="", detectors={"macmon": explode}
    )
    assert meter.inner is None
    assert meter.note is not None and "macmon: detection failed: probe crashed" in meter.note


def test_env_file_choice_is_honoured_like_every_other_nexus_variable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / ".env").write_text(f"{ENV_VAR}=estimate\nNEXUS_LOG_LEVEL=debug\n", "utf-8")
    monkeypatch.chdir(tmp_path)  # Settings reads ./.env after the repository root's .env
    monkeypatch.delenv(ENV_VAR, raising=False)
    assert meter_preference({}) == ("estimate", f".env {ENV_VAR}")
    monkeypatch.setenv(ENV_VAR, "rapl")  # the environment wins over .env, as in Settings
    assert meter_preference({}) == ("rapl", f"env {ENV_VAR}")


def test_test_mode_ignores_the_env_choice_but_not_the_setting() -> None:
    calls: list[str] = []
    rapl = FakeMeter([])
    detectors = _detectors({"rapl": rapl, "nvidia": FakeMeter([])}, calls)
    meter = select_meter(
        {}, env={ENV_VAR: "nvidia"}, backend_name="mock", app_env="test", detectors=detectors
    )
    assert meter.inner is None and calls == []
    assert meter.note is not None
    assert f"{ENV_VAR}=nvidia ignored because the app runs with env=test" in meter.note
    by_setting = select_meter(
        {"energy_meter": "rapl"},
        env={ENV_VAR: "nvidia"},
        backend_name="mock",
        app_env="test",
        detectors=detectors,
    )
    assert by_setting.inner is rapl  # a test that sets the setting on purpose still can
    assert meter_preference({}, {ENV_VAR: "rapl"}, read_env=False) == ("auto", "default")
