# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Tests for gesture recognition, with timestamps passed in (no real clock)."""

from __future__ import annotations

import pytest

from track_id_printer.hardware.button import Gesture, GestureRecogniser
from track_id_printer.hardware.fake import FakeButton


def run(
    recogniser: GestureRecogniser, edges: list[tuple[bool, float]], until: float
) -> list[tuple[float, Gesture]]:
    """Feed edges and tick every 10 ms until ``until``; return gestures with their time."""
    out: list[tuple[float, Gesture]] = []
    pending = sorted(edges, key=lambda e: e[1])
    steps = int(until * 100) + 1
    for step in range(steps):
        now = step / 100
        while pending and pending[0][1] <= now + 1e-9:
            pressed, t = pending.pop(0)
            out.extend((t, g) for g in recogniser.edge(pressed, t))
        out.extend((now, g) for g in recogniser.tick(now))
    return out


def test_single_press_is_emitted_after_the_window() -> None:
    result = run(GestureRecogniser(), [(True, 1.0), (False, 1.1)], until=3)
    assert [g for _, g in result] == [Gesture.SINGLE]
    assert result[0][0] == pytest.approx(1.5)


def test_single_not_emitted_inside_the_window() -> None:
    recogniser = GestureRecogniser()
    recogniser.edge(True, 1.0)
    recogniser.edge(False, 1.1)
    assert recogniser.tick(1.49) == ()
    assert recogniser.tick(1.5) == (Gesture.SINGLE,)
    assert recogniser.tick(2.0) == ()


def test_double_press_emits_only_double() -> None:
    edges = [(True, 1.0), (False, 1.1), (True, 1.3), (False, 1.4)]
    result = run(GestureRecogniser(), edges, until=3)
    assert [g for _, g in result] == [Gesture.DOUBLE]
    assert result[0][0] == pytest.approx(1.3)


def test_second_press_after_the_window_is_a_new_single() -> None:
    edges = [(True, 1.0), (False, 1.1), (True, 1.6), (False, 1.7)]
    result = run(GestureRecogniser(), edges, until=3)
    assert [g for _, g in result] == [Gesture.SINGLE, Gesture.SINGLE]


def test_second_press_exactly_after_expiry_without_tick_flushes_single_first() -> None:
    recogniser = GestureRecogniser()
    recogniser.edge(True, 1.0)
    recogniser.edge(False, 1.1)
    assert recogniser.edge(True, 2.0) == (Gesture.SINGLE,)


def test_triple_press_is_double_then_single() -> None:
    edges = [(True, 1.0), (False, 1.1), (True, 1.2), (False, 1.3), (True, 1.4), (False, 1.5)]
    result = run(GestureRecogniser(), edges, until=3)
    assert [g for _, g in result] == [Gesture.DOUBLE, Gesture.SINGLE]


def test_long_press_is_emitted_once_while_held() -> None:
    recogniser = GestureRecogniser()
    recogniser.edge(True, 1.0)
    assert recogniser.tick(5.99) == ()
    assert recogniser.tick(6.0) == (Gesture.LONG,)
    assert recogniser.tick(9.0) == ()


def test_long_press_does_not_also_emit_single() -> None:
    result = run(GestureRecogniser(), [(True, 1.0), (False, 8.0)], until=10)
    assert [g for _, g in result] == [Gesture.LONG]
    assert result[0][0] == pytest.approx(6.0)


def test_long_press_without_tick_is_found_on_release() -> None:
    recogniser = GestureRecogniser()
    recogniser.edge(True, 1.0)
    assert recogniser.edge(False, 7.0) == (Gesture.LONG,)
    assert recogniser.tick(9.0) == ()


def test_just_below_long_press_is_a_single() -> None:
    result = run(GestureRecogniser(), [(True, 1.0), (False, 5.9)], until=8)
    assert [g for _, g in result] == [Gesture.SINGLE]


def test_long_press_after_a_single_does_not_become_double() -> None:
    edges = [(True, 1.0), (False, 1.1), (True, 2.0), (False, 8.0)]
    result = run(GestureRecogniser(), edges, until=10)
    assert [g for _, g in result] == [Gesture.SINGLE, Gesture.LONG]


def test_second_press_of_a_double_held_long_is_not_long() -> None:
    edges = [(True, 1.0), (False, 1.1), (True, 1.3), (False, 9.0)]
    result = run(GestureRecogniser(), edges, until=10)
    assert [g for _, g in result] == [Gesture.DOUBLE]


def test_bounce_is_ignored() -> None:
    edges = [(True, 1.0), (False, 1.01), (True, 1.02), (False, 1.1), (True, 1.11), (False, 1.12)]
    result = run(GestureRecogniser(), edges, until=3)
    assert [g for _, g in result] == [Gesture.SINGLE]
    assert result[0][0] == pytest.approx(1.5)


def test_bounce_on_release_does_not_end_the_press_early() -> None:
    recogniser = GestureRecogniser()
    recogniser.edge(True, 1.0)
    recogniser.edge(False, 1.01)  # bounce right after the press
    assert recogniser.pressed
    assert recogniser.tick(6.0) == (Gesture.LONG,)


def test_edges_that_change_nothing_are_ignored() -> None:
    recogniser = GestureRecogniser(double_press_enabled=False)
    assert recogniser.edge(False, 1.0) == ()
    recogniser.edge(True, 2.0)
    assert recogniser.edge(True, 2.5) == ()
    assert recogniser.edge(False, 2.6) == (Gesture.SINGLE,)


def test_double_disabled_emits_single_immediately_on_release() -> None:
    recogniser = GestureRecogniser(double_press_enabled=False)
    recogniser.edge(True, 1.0)
    assert recogniser.edge(False, 1.1) == (Gesture.SINGLE,)
    assert recogniser.tick(2.0) == ()


def test_double_disabled_two_quick_presses_are_two_singles() -> None:
    edges = [(True, 1.0), (False, 1.1), (True, 1.3), (False, 1.4)]
    result = run(GestureRecogniser(double_press_enabled=False), edges, until=3)
    assert [g for _, g in result] == [Gesture.SINGLE, Gesture.SINGLE]
    assert result[0][0] == pytest.approx(1.1)


def test_double_disabled_long_press_still_works() -> None:
    result = run(GestureRecogniser(double_press_enabled=False), [(True, 1.0), (False, 8)], 10)
    assert [g for _, g in result] == [Gesture.LONG]


def test_custom_timeouts() -> None:
    recogniser = GestureRecogniser(double_press_window_s=1.0, long_press_s=2.0, debounce_s=0.0)
    recogniser.edge(True, 0.0)
    recogniser.edge(False, 0.001)
    assert recogniser.tick(0.9) == ()
    assert recogniser.tick(1.001) == (Gesture.SINGLE,)
    recogniser.edge(True, 3.0)
    assert recogniser.tick(5.0) == (Gesture.LONG,)


def test_next_deadline() -> None:
    recogniser = GestureRecogniser()
    assert recogniser.next_deadline() is None
    recogniser.edge(True, 1.0)
    assert recogniser.next_deadline() == pytest.approx(6.0)
    recogniser.edge(False, 1.1)
    assert recogniser.next_deadline() == pytest.approx(1.5)
    recogniser.tick(1.5)
    assert recogniser.next_deadline() is None


def test_invalid_timeouts_are_rejected() -> None:
    with pytest.raises(ValueError, match="timeouts"):
        GestureRecogniser(long_press_s=0)
    with pytest.raises(ValueError, match="timeouts"):
        GestureRecogniser(debounce_s=-1)


def test_fake_button_script_and_poll() -> None:
    button = FakeButton()
    button.click(1.0)
    assert button.poll() == ()
    assert button.poll(1.6) == (Gesture.SINGLE,)
    assert button.poll(2.0) == ()
    button.play([(True, 3.0), (False, 3.1), (True, 3.2), (False, 3.3)])
    assert button.poll() == (Gesture.DOUBLE,)
    button.press(10.0)
    assert button.poll(15.0) == (Gesture.LONG,)
    button.release(16.0)
    assert button.poll(20.0) == ()
