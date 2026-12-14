# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Tests for LED patterns, the hwclock wrapper and the fakes."""

from __future__ import annotations

import subprocess
import time
from collections.abc import Callable, Sequence
from datetime import datetime

import pytest

from track_id_printer.hardware import gpio
from track_id_printer.hardware.fake import FakeLed, FakeRtc
from track_id_printer.hardware.led import (
    BreathingSpeed,
    LedPattern,
    LedRing,
    brightness_at,
    choose_pattern,
)
from track_id_printer.hardware.rtc import CommandResult, HwClock, RtcError


def test_off_is_dark() -> None:
    assert brightness_at(LedPattern.OFF, 1.23) == 0.0


@pytest.mark.parametrize(
    ("speed", "period"),
    [(BreathingSpeed.SLOW, 6.0), (BreathingSpeed.NORMAL, 4.0), (BreathingSpeed.FAST, 2.0)],
)
def test_breathing_peaks_at_half_period_and_is_dark_at_start(
    speed: BreathingSpeed, period: float
) -> None:
    assert brightness_at(LedPattern.BREATHING, 0.0, brightness=0.8, speed=speed) == 0.0
    peak = brightness_at(LedPattern.BREATHING, period / 2, brightness=0.8, speed=speed)
    assert peak == pytest.approx(0.8)
    assert brightness_at(LedPattern.BREATHING, period, brightness=0.8, speed=speed) == (
        pytest.approx(0.0, abs=1e-12)
    )


def test_breathing_stays_in_range_and_scales_with_brightness() -> None:
    for step in range(400):
        t = step * 0.03
        low = brightness_at(LedPattern.BREATHING, t, brightness=0.1)
        high = brightness_at(LedPattern.BREATHING, t, brightness=1.0)
        assert 0.0 <= low <= 0.1
        assert 0.0 <= high <= 1.0
        assert low == pytest.approx(high * 0.1)


def test_faster_breathing_reaches_the_peak_sooner() -> None:
    slow = brightness_at(LedPattern.BREATHING, 1.0, speed=BreathingSpeed.SLOW)
    fast = brightness_at(LedPattern.BREATHING, 1.0, speed=BreathingSpeed.FAST)
    assert fast > slow


def test_blink_is_short_and_repeats_every_two_seconds() -> None:
    assert brightness_at(LedPattern.BLINK, 0.05, brightness=0.5) == 0.5
    assert brightness_at(LedPattern.BLINK, 0.5, brightness=0.5) == 0.0
    assert brightness_at(LedPattern.BLINK, 1.9, brightness=0.5) == 0.0
    assert brightness_at(LedPattern.BLINK, 2.05, brightness=0.5) == 0.5
    assert brightness_at(LedPattern.BLINK, 10.05, brightness=0.5) == 0.5


def test_paper_out_toggles() -> None:
    assert brightness_at(LedPattern.PAPER_OUT, 0.1, brightness=1.0) == 1.0
    assert brightness_at(LedPattern.PAPER_OUT, 0.4, brightness=1.0) == 0.0


@pytest.mark.parametrize("value", [0.0, 0.05, 1.01])
def test_brightness_out_of_range_is_rejected(value: float) -> None:
    with pytest.raises(ValueError, match="brightness"):
        brightness_at(LedPattern.BREATHING, 0.0, brightness=value)
    with pytest.raises(ValueError, match="brightness"):
        LedRing(FakeLed(), brightness=value)


def test_priority_rules() -> None:
    assert choose_pattern(printable=False) is LedPattern.OFF
    assert choose_pattern(printable=True) is LedPattern.BREATHING
    assert choose_pattern(printable=True, cooldown=True) is LedPattern.OFF
    assert choose_pattern(printable=True, access_point_open=True) is LedPattern.BLINK
    assert choose_pattern(printable=False, access_point_open=True) is LedPattern.BLINK
    assert choose_pattern(printable=True, cooldown=True, access_point_open=True) is (
        LedPattern.BLINK
    )
    assert choose_pattern(printable=True, paper_out=True) is LedPattern.PAPER_OUT
    assert choose_pattern(printable=False, paper_out=True, cooldown=True) is LedPattern.PAPER_OUT
    assert choose_pattern(printable=True, paper_out=True, access_point_open=True) is (
        LedPattern.BLINK
    )


def test_led_ring_writes_the_pattern_to_the_output() -> None:
    led = FakeLed()
    ring = LedRing(led, brightness=0.5, speed=BreathingSpeed.FAST)
    assert ring.update(0.0) == 0.0
    ring.pattern = LedPattern.BREATHING
    assert ring.update(1.0) == pytest.approx(0.5)
    ring.pattern = LedPattern.BLINK
    assert ring.update(2.05) == 0.5
    ring.pattern = LedPattern.OFF
    ring.update(3.0)
    assert led.values == [0.0, pytest.approx(0.5), 0.5, 0.0]
    assert led.brightness == 0.0


def test_fake_led_starts_dark() -> None:
    assert FakeLed().brightness == 0.0


class RecordingRunner:
    def __init__(self, result: CommandResult | Exception) -> None:
        self.result = result
        self.calls: list[tuple[str, ...]] = []

    def __call__(self, args: Sequence[str]) -> CommandResult:
        self.calls.append(tuple(args))
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def test_rtc_commands() -> None:
    runner = RecordingRunner(CommandResult(0))
    clock = HwClock(runner)
    clock.store_system_time()
    clock.load_system_time()
    assert runner.calls == [("hwclock", "--systohc"), ("hwclock", "--hctosys")]


def test_rtc_custom_command_path() -> None:
    runner = RecordingRunner(CommandResult(0))
    HwClock(runner, command="/usr/sbin/hwclock").store_system_time()
    assert runner.calls == [("/usr/sbin/hwclock", "--systohc")]


def test_rtc_missing_hwclock_gives_a_clear_error() -> None:
    clock = HwClock(RecordingRunner(FileNotFoundError("hwclock")))
    with pytest.raises(RtcError, match="'hwclock' not found"):
        clock.load_system_time()


def test_rtc_failure_includes_exit_code_and_stderr() -> None:
    clock = HwClock(RecordingRunner(CommandResult(1, stderr="Cannot access the Hardware Clock\n")))
    with pytest.raises(RtcError, match=r"--systohc.*exit code 1.*Cannot access"):
        clock.store_system_time()


def test_rtc_failure_without_output() -> None:
    clock = HwClock(RecordingRunner(CommandResult(2)))
    with pytest.raises(RtcError, match="no error output"):
        clock.load_system_time()


def test_rtc_runner_timeout_and_os_errors_are_wrapped() -> None:
    timeout = subprocess.TimeoutExpired("hwclock", 30)
    with pytest.raises(RtcError, match="could not be run"):
        HwClock(RecordingRunner(timeout)).load_system_time()
    with pytest.raises(RtcError, match="could not be run"):
        HwClock(RecordingRunner(PermissionError("denied"))).load_system_time()


def test_default_runner_reports_a_missing_program() -> None:
    clock = HwClock(command="hwclock-does-not-exist")
    with pytest.raises(RtcError, match="not found"):
        clock.load_system_time()


def test_fake_rtc_moves_time_in_both_directions() -> None:
    rtc_time = datetime(2026, 12, 4, 20, 0)
    system_time = datetime(2026, 12, 4, 21, 0)
    rtc = FakeRtc(rtc_time, system_time)
    rtc.load_system_time()
    assert rtc.system_time == rtc_time
    rtc.system_time = system_time
    rtc.store_system_time()
    assert rtc.rtc_time == system_time
    assert rtc.calls == ["load_system_time", "store_system_time"]


def _wait_until(condition: Callable[[], bool], timeout: float = 2.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "condition not reached"
        time.sleep(0.001)


def test_level_filter_ignores_needles() -> None:
    level_filter = gpio.LevelFilter(3)
    assert [level_filter.sample(v) for v in (True, False, True, True, False)] == [None] * 5
    assert not level_filter.level


def test_level_filter_accepts_press_and_release_after_stable_samples() -> None:
    level_filter = gpio.LevelFilter(3)
    assert [level_filter.sample(v) for v in (True, True, True, True)] == [None, None, True, None]
    assert level_filter.level
    assert [level_filter.sample(v) for v in (False, False, True, False, False, False)] == [
        None,
        None,
        None,
        None,
        None,
        False,
    ]


def test_level_filter_rejects_invalid_count() -> None:
    with pytest.raises(ValueError, match="stable_samples"):
        gpio.LevelFilter(0)


def test_gpio_devices_need_the_pi_extra(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(__import__("sys").modules, "gpiozero", None)
    with pytest.raises(gpio.GpioUnavailableError, match=r"track-id-printer\[pi\]"):
        gpio.GpioLed()


class FakeGpiozero:
    """Stands in for the gpiozero module; records the devices created."""

    class InputDevice:
        def __init__(self, pin: int, *, pull_up: bool) -> None:
            self.args = (pin, pull_up)
            self.value = False
            self.closed = False

        def close(self) -> None:
            self.closed = True

    class PWMLED:
        def __init__(self, pin: int) -> None:
            self.pin = pin
            self.value = 0.0


def test_gpio_back_ends_translate_pin_levels(monkeypatch: pytest.MonkeyPatch) -> None:
    import sys

    from track_id_printer.hardware.button import Gesture, GestureRecogniser

    monkeypatch.setitem(sys.modules, "gpiozero", FakeGpiozero)
    now = [10.0]
    button = gpio.GpioButton(
        GestureRecogniser(double_press_enabled=False),
        clock=lambda: now[0],
        poll_s=0.001,
    )
    raw = button._button
    assert raw.args == (17, True)
    raw.value = True
    _wait_until(lambda: button._recogniser.pressed)
    now[0] = 10.1
    raw.value = False
    _wait_until(lambda: not button._recogniser.pressed)
    assert button.poll() == (Gesture.SINGLE,)
    assert button.poll() == ()
    now[0] = 11.0
    raw.value = True
    _wait_until(lambda: button._recogniser.pressed)
    now[0] = 16.0
    assert button.poll() == (Gesture.LONG,)
    thread = button._thread
    assert thread.is_alive()
    button.close()
    assert raw.closed
    assert not thread.is_alive()

    led = gpio.GpioLed()
    led.set_brightness(1.5)
    assert led._led.value == 1.0
    led.set_brightness(-1)
    assert led._led.pin == 18
    assert led._led.value == 0.0
