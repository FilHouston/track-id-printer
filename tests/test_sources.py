# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Tests for the track source that joins deck state and export.pdb metadata."""

from __future__ import annotations

import queue
import time
from collections.abc import Iterator
from typing import Any

import pytest

from nfs_fake_server import MOUNT, FakeNfsServer, Tree
from packet_builders import build_keep_alive, build_mixer_status, build_player_status
from pdb_builder import SynthArtist, SynthTrack, build_export
from track_id_printer.library.nfs import RatePacer
from track_id_printer.library.onc_rpc import RpcOptions
from track_id_printer.library.pdb import ExportDatabase, parse_export
from track_id_printer.prodj.packets import (
    KEEP_ALIVE_PORT,
    STATUS_PORT,
    KeepAlive,
    MediumState,
    Packet,
    PlayState,
    TrackSlot,
    TrackType,
    parse_packet,
)
from track_id_printer.prodj.state import DECK_STALE_S
from track_id_printer.selection import SelectionInput
from track_id_printer.sources import (
    ExportPdbFetcher,
    ProDjLinkPdbSource,
    SourceSnapshot,
    to_selection_inputs,
)
from track_id_printer.sources.prodj_pdb import (
    FETCH_RETRY_INITIAL_S,
    FETCH_RETRY_MAX_S,
    HOST_EXPIRY_S,
    MISS_REFETCH_INTERVAL_S,
    DeliverFunction,
    FetchCancelledError,
    FetchJob,
    FetchResult,
    MediumKey,
    retry_delay_s,
)
from track_id_printer.status import MediaReadState, MediaStatus

FAST = RpcOptions(timeout=0.2, attempts=3)
WAIT_S = 5.0

IP_1 = "169.254.10.1"
IP_2 = "169.254.10.2"


class FakeFetcher:
    """Records requests; the test delivers results by hand."""

    def __init__(self) -> None:
        self.jobs: list[FetchJob] = []
        self.loading_calls: list[bool] = []
        self.events: list[str] = []
        self.deliver: DeliverFunction | None = None

    @property
    def requests(self) -> list[tuple[str, int, MediumKey]]:
        return [(job.host, job.slot, job.key) for job in self.jobs]

    def bind(self, deliver: DeliverFunction) -> None:
        self.deliver = deliver

    def request(self, job: FetchJob) -> None:
        self.jobs.append(job)
        self.events.append("request")

    def set_loading(self, loading: bool) -> None:
        self.loading_calls.append(loading)
        self.events.append(f"loading={loading}")

    def answer(self, key: MediumKey, result: FetchResult, now: float) -> None:
        """Deliver ``result`` for the latest job of ``key``."""
        job = next(job for job in reversed(self.jobs) if job.key == key)
        self.answer_job(job, result, now)

    def answer_job(self, job: FetchJob, result: FetchResult, now: float) -> None:
        assert self.deliver is not None
        self.deliver(job, result, now)


def parsed(port: int, data: bytes) -> Packet:
    packet = parse_packet(port, data)
    assert packet is not None
    return packet


def keep_alive(device_number: int, ip: str, mac: str | None = None) -> Packet:
    mac = mac or f"02:00:00:00:00:{device_number:02x}"
    return parsed(KEEP_ALIVE_PORT, build_keep_alive(device_number=device_number, ip=ip, mac=mac))


def status(**kwargs: int | bool) -> Packet:
    return parsed(STATUS_PORT, build_player_status(**kwargs))  # type: ignore[arg-type]


def database(*track_ids: int, prefix: str = "Title") -> ExportDatabase:
    built = build_export(
        [SynthTrack(i, f"{prefix} {i}", artist_id=1, duration_s=300) for i in track_ids],
        [SynthArtist(1, "Artist")],
    )
    return parse_export(built.data)


@pytest.fixture
def fetcher() -> FakeFetcher:
    return FakeFetcher()


@pytest.fixture
def source(fetcher: FakeFetcher) -> ProDjLinkPdbSource:
    return ProDjLinkPdbSource(fetcher)


KEEP_ALIVE_INTERVAL_S = 1.5


def tick(
    source: ProDjLinkPdbSource,
    now: float,
    *,
    ips: dict[int, str] | None = None,
    since: float | None = None,
    **kw: Any,
) -> None:
    """Announce players and send one status packet, as a running set would.

    With ``since`` the players also announced themselves every 1.5 s from
    then on (but no status packet arrived meanwhile).
    """
    players = ips if ips is not None else {1: IP_1, 2: IP_2}
    if since is not None:
        at = since + KEEP_ALIVE_INTERVAL_S
        while at < now:
            for number, ip in players.items():
                source.handle_packet(keep_alive(number, ip), at)
            at += KEEP_ALIVE_INTERVAL_S
    for number, ip in players.items():
        source.handle_packet(keep_alive(number, ip), now)
    source.handle_packet(status(**kw), now)


# --- Fetch requests ---------------------------------------------------------------


def test_fetch_requested_once_per_medium(source: ProDjLinkPdbSource, fetcher: FakeFetcher) -> None:
    for step in range(5):
        tick(source, step * 0.2)
    assert fetcher.requests == [(IP_2, TrackSlot.USB, (2, TrackSlot.USB))]


def test_two_media_are_fetched_separately(source: ProDjLinkPdbSource, fetcher: FakeFetcher) -> None:
    tick(source, 0.0, device_number=1, source_player=1, slot=TrackSlot.USB)
    tick(source, 0.1, device_number=2, source_player=2, slot=TrackSlot.SD)
    assert [request[2] for request in fetcher.requests] == [(1, TrackSlot.USB), (2, TrackSlot.SD)]


def test_link_load_uses_database_of_source_player(
    source: ProDjLinkPdbSource, fetcher: FakeFetcher
) -> None:
    # Deck 2 plays a track from the stick in player 1.
    tick(source, 0.0, device_number=2, source_player=1, slot=TrackSlot.USB, rekordbox_id=7)
    assert fetcher.requests == [(IP_1, TrackSlot.USB, (1, TrackSlot.USB))]
    fetcher.answer((1, TrackSlot.USB), database(7), 0.5)
    tick(source, 0.6, device_number=2, source_player=1, slot=TrackSlot.USB, rekordbox_id=7)
    (deck,) = source.snapshot(0.6).decks
    assert deck.deck.device_number == 2
    assert deck.track is not None
    assert deck.track.title == "Title 7"
    assert len(fetcher.requests) == 1


@pytest.mark.parametrize(
    "kwargs",
    [
        {"slot": TrackSlot.CD, "track_type": TrackType.CD_DIGITAL_AUDIO},
        {"track_type": TrackType.UNANALYZED},
        {"slot": TrackSlot.EMPTY, "track_type": TrackType.NONE, "rekordbox_id": 0},
        {"track_type": TrackType.NONE, "rekordbox_id": 0},
    ],
    ids=["cd", "unanalysed", "empty-slot", "no-track"],
)
def test_no_fetch_without_rekordbox_track(
    source: ProDjLinkPdbSource, fetcher: FakeFetcher, kwargs: dict[str, Any]
) -> None:
    tick(source, 0.0, **kwargs)
    assert fetcher.requests == []
    (deck,) = source.snapshot(0.0).decks
    assert deck.track is None


def test_no_fetch_while_source_player_ip_is_unknown(
    source: ProDjLinkPdbSource, fetcher: FakeFetcher
) -> None:
    tick(source, 0.0, ips={}, source_player=1)
    tick(source, 0.2, ips={2: IP_2}, source_player=1)  # only the playing deck is known
    assert fetcher.requests == []
    source.handle_packet(keep_alive(1, IP_1), 0.4)
    assert fetcher.requests == [(IP_1, TrackSlot.USB, (1, TrackSlot.USB))]


def test_track_is_none_until_database_arrives(
    source: ProDjLinkPdbSource, fetcher: FakeFetcher
) -> None:
    tick(source, 0.0, rekordbox_id=5)
    assert source.snapshot(0.0).decks[0].track is None
    fetcher.answer((2, TrackSlot.USB), database(5), 0.1)
    assert source.snapshot(0.1).decks[0].track is not None


def test_snapshot_reports_mixer(source: ProDjLinkPdbSource) -> None:
    assert not source.snapshot(0.0).mixer_present
    source.handle_packet(parsed(STATUS_PORT, build_mixer_status()), 0.0)
    assert source.snapshot(0.0).mixer_present


# --- Retry ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("failures", "expected"),
    [(1, 30.0), (2, 60.0), (3, 120.0), (4, 240.0), (5, 480.0), (6, 600.0), (20, 600.0)],
)
def test_retry_delay(failures: int, expected: float) -> None:
    assert FETCH_RETRY_INITIAL_S == 30.0
    assert FETCH_RETRY_MAX_S == 600.0
    assert retry_delay_s(failures) == expected


def test_failed_fetch_is_retried_with_backoff(
    source: ProDjLinkPdbSource, fetcher: FakeFetcher
) -> None:
    key = (2, TrackSlot.USB)
    tick(source, 0.0)
    fetcher.answer(key, OSError("unreachable"), 1.0)
    # (time, requests expected so far): quiet until 30 s after the failure.
    last = 0.0
    for now, count in [(5.0, 1), (30.9, 1), (31.0, 2)]:
        tick(source, now, since=last)
        last = now
        assert len(fetcher.requests) == count
    fetcher.answer(key, OSError("unreachable"), 31.0)  # second failure waits 60 s
    for now, count in [(60.0, 2), (90.9, 2), (91.0, 3)]:
        tick(source, now, since=last)
        last = now
        assert len(fetcher.requests) == count


def test_fetch_is_not_repeated_while_running(
    source: ProDjLinkPdbSource, fetcher: FakeFetcher
) -> None:
    for step in range(100):
        tick(source, step * 1.0)
    assert len(fetcher.requests) == 1


def test_success_clears_backoff(source: ProDjLinkPdbSource, fetcher: FakeFetcher) -> None:
    key = (2, TrackSlot.USB)
    tick(source, 0.0)
    fetcher.answer(key, OSError("x"), 0.0)
    tick(source, 30.0, since=0.0)
    fetcher.answer(key, database(1), 30.0)  # does not contain the track on deck
    tick(source, 90.0, since=30.0)  # miss refetch; the failure left no backoff behind
    assert len(fetcher.requests) == 3


# --- Lookup miss ------------------------------------------------------------------


def test_lookup_miss_refetches_rate_limited(
    source: ProDjLinkPdbSource, fetcher: FakeFetcher
) -> None:
    key = (2, TrackSlot.USB)
    tick(source, 0.0, rekordbox_id=99)
    fetcher.answer(key, database(1, 2), 1.0)  # stick content unknown to us
    last = 0.0
    for now, count in [(10.0, 1), (MISS_REFETCH_INTERVAL_S - 0.1, 1), (MISS_REFETCH_INTERVAL_S, 2)]:
        tick(source, now, since=last, rekordbox_id=99)
        last = now
        assert len(fetcher.requests) == count
    # While the refetch runs nothing else is requested, the old database stays.
    tick(source, 200.0, since=last, rekordbox_id=99)
    assert len(fetcher.requests) == 2
    fetcher.answer(key, database(99), 201.0)
    tick(source, 202.0, since=200.0, rekordbox_id=99)
    assert source.snapshot(202.0).decks[0].track is not None
    last = 202.0
    for now in (230.0, 260.0, 290.0, 320.0):  # a long time, but the player keeps announcing
        tick(source, now, since=last, rekordbox_id=99)
        last = now
    assert len(fetcher.requests) == 2


def test_failed_refetch_keeps_old_database(
    source: ProDjLinkPdbSource, fetcher: FakeFetcher
) -> None:
    key = (2, TrackSlot.USB)
    tick(source, 0.0, rekordbox_id=1)
    fetcher.answer(key, database(1), 0.5)
    tick(source, 10.0, since=0.0, rekordbox_id=2)  # miss, but rate limit not over
    tick(source, 61.0, since=10.0, rekordbox_id=2)
    fetcher.answer(key, OSError("x"), 62.0)
    tick(source, 63.0, since=61.0, rekordbox_id=1)
    assert source.snapshot(63.0).decks[0].track is not None
    tick(source, 125.0, since=63.0, rekordbox_id=2)  # backoff and rate limit are over
    assert len(fetcher.requests) == 3


def test_known_track_never_refetches(source: ProDjLinkPdbSource, fetcher: FakeFetcher) -> None:
    tick(source, 0.0, rekordbox_id=1)
    fetcher.answer((2, TrackSlot.USB), database(1), 0.5)
    for step in range(1, 50):
        tick(source, step * 10.0, since=(step - 1) * 10.0, rekordbox_id=1)
    assert len(fetcher.requests) == 1


# --- Eviction ---------------------------------------------------------------------


def test_media_of_vanished_player_are_dropped(
    source: ProDjLinkPdbSource, fetcher: FakeFetcher
) -> None:
    key = (2, TrackSlot.USB)
    tick(source, 0.0)
    fetcher.answer(key, database(1234), 0.5)
    source.snapshot(HOST_EXPIRY_S - 1)  # silent, but not long enough
    tick(source, HOST_EXPIRY_S - 0.5)
    assert len(fetcher.requests) == 1
    source.snapshot(HOST_EXPIRY_S - 0.5 + HOST_EXPIRY_S + 1)  # now it is gone
    assert source.media() == ()
    tick(source, 300.0)
    assert len(fetcher.requests) == 2
    assert source.snapshot(300.0).decks[0].track is None


def test_result_for_dropped_medium_is_ignored(
    source: ProDjLinkPdbSource, fetcher: FakeFetcher
) -> None:
    fetcher.answer_job(FetchJob((9, TrackSlot.USB), IP_1, 99), database(1234), 0.0)
    tick(source, 0.0)
    assert source.snapshot(0.0).decks[0].track is None


# --- Loading ----------------------------------------------------------------------


def test_loading_deck_is_reported_to_fetcher(
    source: ProDjLinkPdbSource, fetcher: FakeFetcher
) -> None:
    tick(source, 0.0, play_state=PlayState.LOADING, play_flag=False)
    while_loading = source.any_loading
    tick(source, 0.1, play_state=PlayState.LOADING, play_flag=False)
    tick(source, 0.2)
    assert (while_loading, source.any_loading) == (True, False)
    assert fetcher.loading_calls == [True, False]


def test_stale_loading_deck_resumes(source: ProDjLinkPdbSource, fetcher: FakeFetcher) -> None:
    tick(source, 0.0, play_state=PlayState.LOADING, play_flag=False)
    source.snapshot(DECK_STALE_S + 1)
    assert fetcher.loading_calls == [True, False]


# --- Selection inputs -------------------------------------------------------------


def test_to_selection_inputs_maps_fields(source: ProDjLinkPdbSource, fetcher: FakeFetcher) -> None:
    kwargs: dict[str, Any] = {
        "device_number": 2,
        "source_player": 1,
        "rekordbox_id": 7,
        "on_air": True,
        "tempo_master": True,
        "bpm_raw": 12000,
        "beat_number_raw": 5,
    }
    tick(source, 0.0, **kwargs)
    fetcher.answer((1, TrackSlot.USB), database(7), 0.1)
    tick(source, 1.0, **kwargs)
    (item,) = to_selection_inputs(source.snapshot(1.0))
    assert item == SelectionInput(
        device_number=2,
        is_playing=True,
        on_air=True,
        tempo_master=True,
        track_key=(1, TrackSlot.USB, 7),
        title="Title 7",
        artist="Artist",
        duration_s=300.0,
        position_s=2.0,
        playing_time_s=1.0,
    )


def test_to_selection_inputs_without_track(source: ProDjLinkPdbSource) -> None:
    tick(source, 0.0)
    (item,) = to_selection_inputs(source.snapshot(0.0))
    assert (item.title, item.artist, item.duration_s) == (None, None, None)
    assert not item.has_title_and_artist
    assert item.track_key == (2, TrackSlot.USB, 1234)


def test_to_selection_inputs_empty() -> None:
    assert to_selection_inputs(SourceSnapshot(decks=(), mixer_present=True)) == ()


# --- Real fetcher -----------------------------------------------------------------


def export_tree(data: bytes) -> Tree:
    return {"PIONEER": {"rekordbox": {"export.pdb": data}}}


@pytest.fixture
def server() -> Iterator[FakeNfsServer]:
    data = build_export(
        [SynthTrack(1234, "Real Title", artist_id=1, duration_s=240)],
        [SynthArtist(1, "Real Artist")],
    ).data
    with FakeNfsServer(exports={"/C/": export_tree(data)}) as fake:
        yield fake


@pytest.fixture
def real_fetcher(server: FakeNfsServer) -> Iterator[ExportPdbFetcher]:
    real = ExportPdbFetcher(
        pacer=RatePacer(1000.0),
        rpc_options=FAST,
        portmapper_port=server.portmap_port,
    )
    yield real
    real.pacer.resume()
    real.close()


def collect(real: ExportPdbFetcher) -> queue.Queue[tuple[MediumKey, FetchResult, float]]:
    results: queue.Queue[tuple[MediumKey, FetchResult, float]] = queue.Queue()
    real.bind(lambda job, result, now: results.put((job.key, result, now)))
    return results


def job(player: int = 3, slot: int = TrackSlot.USB, generation: int = 1) -> FetchJob:
    return FetchJob((player, slot), "127.0.0.1", generation)


def test_real_fetcher_downloads_database(real_fetcher: ExportPdbFetcher) -> None:
    results = collect(real_fetcher)
    real_fetcher.request(job())
    key, result, _ = results.get(timeout=WAIT_S)
    assert key == (3, TrackSlot.USB)
    assert isinstance(result, ExportDatabase)
    track = result.track(1234)
    assert track is not None
    assert (track.title, track.artist) == ("Real Title", "Real Artist")


def test_real_fetcher_reports_failure(
    server: FakeNfsServer, real_fetcher: ExportPdbFetcher
) -> None:
    server.refuse_mount = True
    results = collect(real_fetcher)
    real_fetcher.request(job())
    _, result, _ = results.get(timeout=WAIT_S)
    assert isinstance(result, Exception)


def test_real_fetcher_rejects_unsupported_slot(real_fetcher: ExportPdbFetcher) -> None:
    results = collect(real_fetcher)
    real_fetcher.request(job(slot=TrackSlot.CD))
    assert isinstance(results.get(timeout=WAIT_S)[1], Exception)


def test_real_fetcher_pauses_while_deck_loads(
    server: FakeNfsServer, real_fetcher: ExportPdbFetcher
) -> None:
    results = collect(real_fetcher)
    real_fetcher.set_loading(True)
    real_fetcher.request(job())
    with pytest.raises(queue.Empty):
        results.get(timeout=0.4)
    assert not any(program == MOUNT for program, _ in server.calls)
    real_fetcher.set_loading(False)
    assert isinstance(results.get(timeout=WAIT_S)[1], ExportDatabase)


def test_real_fetcher_serialises_fetches(
    server: FakeNfsServer, real_fetcher: ExportPdbFetcher
) -> None:
    results = collect(real_fetcher)
    for player in (1, 2, 3):
        real_fetcher.request(job(player))
    keys = [results.get(timeout=WAIT_S)[0] for _ in range(3)]
    assert keys == [(1, TrackSlot.USB), (2, TrackSlot.USB), (3, TrackSlot.USB)]
    # One mount is always unmounted before the next one starts.
    assert len(server.mounts) == len(server.umounts) == 3


def test_source_with_real_fetcher_end_to_end(real_fetcher: ExportPdbFetcher) -> None:
    source = ProDjLinkPdbSource(real_fetcher)
    deadline = time.monotonic() + WAIT_S
    while time.monotonic() < deadline:
        now = time.monotonic()
        source.handle_packet(keep_alive(2, "127.0.0.1"), now)
        source.handle_packet(status(), now)
        (deck,) = source.snapshot(now).decks
        if deck.track is not None:
            assert deck.track.title == "Real Title"
            return
        time.sleep(0.01)
    pytest.fail("track was not resolved in time")


def test_real_fetcher_continues_after_a_failure(
    server: FakeNfsServer, real_fetcher: ExportPdbFetcher, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("INFO", logger="track_id_printer.sources.prodj_pdb")
    results = collect(real_fetcher)
    server.drop_reads_after = 1
    real_fetcher.request(job())
    _, failed, _ = results.get(timeout=WAIT_S)
    assert isinstance(failed, Exception)
    assert "reading track data failed" in caplog.text
    server.drop_reads_after = None
    server.read_offsets.clear()
    real_fetcher.request(job())
    _, result, _ = results.get(timeout=WAIT_S)
    assert isinstance(result, ExportDatabase)
    assert server.read_offsets[0] > 0  # Continued, did not start at zero.
    assert "continuing track data download at byte" in caplog.text
    assert "track data read, " in caplog.text


def test_resume_states_are_bounded(real_fetcher: ExportPdbFetcher) -> None:
    for player in range(5):
        real_fetcher._resume_state(job(player))
    assert len(real_fetcher._resume) == 2


def test_fetch_request_is_logged(
    source: ProDjLinkPdbSource, fetcher: FakeFetcher, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("INFO", logger="track_id_printer.sources.prodj_pdb")
    for step in range(5):
        tick(source, step * 0.2)
    assert caplog.text.count("reading track data of player 2 slot") == 1


def test_rejected_host_is_not_fetched_from(fetcher: FakeFetcher) -> None:
    rejected: list[int] = []

    def check(packet: KeepAlive) -> bool:
        rejected.append(packet.device_number)
        return packet.device_number != 1

    source = ProDjLinkPdbSource(fetcher, check)
    tick(source, 0.0, ips={1: "198.51.100.7", 2: IP_2}, source_player=1)
    assert rejected == [1, 2]
    assert fetcher.requests == []


def test_host_that_turns_implausible_is_forgotten(fetcher: FakeFetcher) -> None:
    plausible = True
    source = ProDjLinkPdbSource(fetcher, lambda packet: plausible)
    tick(source, 0.0, ips={1: IP_1}, source_player=1)
    assert len(fetcher.requests) == 1
    plausible = False
    source.handle_packet(keep_alive(1, "198.51.100.7"), 0.2)
    fetcher.answer((1, TrackSlot.USB), RuntimeError("x"), 1.0)
    tick(source, 40.0, ips={}, source_player=1)  # backoff over, but no usable address
    assert len(fetcher.requests) == 1


# --- Load pause -------------------------------------------------------------------


def test_loading_state_reaches_the_fetcher_before_the_request(
    source: ProDjLinkPdbSource, fetcher: FakeFetcher
) -> None:
    # A deck reports a track from a medium not read yet while it is still loading.
    source.handle_packet(keep_alive(2, IP_2), 0.0)
    source.handle_packet(
        status(device_number=3, source_player=2, play_state=PlayState.LOADING, play_flag=False),
        0.0,
    )
    assert fetcher.events == ["loading=True", "request"]


# --- Medium versions --------------------------------------------------------------
#
# Two synthetic exports use the same rekordbox ID for different tracks, as two
# sticks of different DJs would. The title of the first must never appear for
# the second.

IP_3 = "169.254.10.3"
EMPTY_DECK: dict[str, Any] = {
    "track_type": TrackType.NONE,
    "slot": TrackSlot.EMPTY,
    "source_player": 0,
    "rekordbox_id": 0,
    "play_state": PlayState.NO_TRACK,
    "play_flag": False,
}


def stick_a() -> ExportDatabase:
    return database(7, prefix="Stick A")


def stick_b() -> ExportDatabase:
    return database(7, prefix="Stick B")


def title_on(source: ProDjLinkPdbSource, now: float, device_number: int = 2) -> str | None:
    for enriched in source.snapshot(now).decks:
        if enriched.deck.device_number == device_number:
            return enriched.track.title if enriched.track else None
    raise AssertionError(f"deck {device_number} is not fresh")


def test_same_id_from_a_new_address_is_not_taken_from_the_old_medium(
    source: ProDjLinkPdbSource, fetcher: FakeFetcher
) -> None:
    key = (2, TrackSlot.USB)
    tick(source, 0.0, rekordbox_id=7)
    fetcher.answer(key, stick_a(), 0.5)
    assert title_on(source, 0.5) == "Stick A 7"
    tick(source, 1.0, **EMPTY_DECK)
    tick(source, 2.0, ips={1: IP_1, 2: IP_3}, rekordbox_id=7)  # same number, other address
    assert title_on(source, 2.0) is None
    assert fetcher.requests == [(IP_2, TrackSlot.USB, key), (IP_3, TrackSlot.USB, key)]
    fetcher.answer(key, stick_b(), 3.0)
    assert title_on(source, 3.0) == "Stick B 7"


def test_same_id_after_a_medium_change_on_the_same_address(
    source: ProDjLinkPdbSource, fetcher: FakeFetcher
) -> None:
    key = (2, TrackSlot.USB)
    tick(source, 0.0, rekordbox_id=7)
    fetcher.answer(key, stick_a(), 0.5)
    tick(source, 1.0, usb_state=MediumState.EMPTY, **EMPTY_DECK)  # stick A pulled
    assert source.media() == ()
    tick(source, 2.0, rekordbox_id=7)  # stick B mounted, a track with the same ID loaded
    assert title_on(source, 2.0) is None
    assert len(fetcher.requests) == 2
    fetcher.answer(key, stick_b(), 3.0)
    assert title_on(source, 3.0) == "Stick B 7"


def test_an_empty_deck_alone_is_no_medium_change(
    source: ProDjLinkPdbSource, fetcher: FakeFetcher
) -> None:
    tick(source, 0.0, rekordbox_id=7)
    fetcher.answer((2, TrackSlot.USB), stick_a(), 0.5)
    tick(source, 1.0, **EMPTY_DECK)  # track unloaded, the stick stays mounted
    tick(source, 2.0, rekordbox_id=7)
    assert title_on(source, 2.0) == "Stick A 7"
    assert len(fetcher.requests) == 1


def test_slot_states_between_mounted_and_empty_are_ignored(
    source: ProDjLinkPdbSource, fetcher: FakeFetcher
) -> None:
    tick(source, 0.0, rekordbox_id=7)
    fetcher.answer((2, TrackSlot.USB), stick_a(), 0.5)
    tick(source, 1.0, usb_state=2, rekordbox_id=7)  # neither mounted nor empty
    tick(source, 2.0, rekordbox_id=7)
    assert title_on(source, 2.0) == "Stick A 7"
    assert len(fetcher.requests) == 1


def test_a_player_that_never_reports_a_mounted_medium_is_still_read(
    source: ProDjLinkPdbSource, fetcher: FakeFetcher
) -> None:
    tick(source, 0.0, usb_state=MediumState.EMPTY, rekordbox_id=7)
    fetcher.answer((2, TrackSlot.USB), stick_a(), 0.5)
    tick(source, 1.0, usb_state=MediumState.EMPTY, rekordbox_id=7)
    assert title_on(source, 1.0) == "Stick A 7"
    assert len(fetcher.requests) == 1


def test_sd_slot_state_only_affects_the_sd_medium(
    source: ProDjLinkPdbSource, fetcher: FakeFetcher
) -> None:
    tick(source, 0.0, rekordbox_id=7)
    fetcher.answer((2, TrackSlot.USB), stick_a(), 0.5)
    tick(source, 1.0, sd_state=MediumState.EMPTY, rekordbox_id=7)
    assert title_on(source, 1.0) == "Stick A 7"


def test_no_request_while_the_source_player_reports_the_slot_empty(
    source: ProDjLinkPdbSource, fetcher: FakeFetcher
) -> None:
    tick(source, 0.0, rekordbox_id=7)
    fetcher.answer((2, TrackSlot.USB), stick_a(), 0.5)
    tick(source, 1.0, usb_state=MediumState.EMPTY, **EMPTY_DECK)
    # Deck 1 still reports a track from the stick that was pulled from player 2.
    tick(source, 1.5, device_number=1, source_player=2, rekordbox_id=7)
    assert title_on(source, 1.5, device_number=1) is None
    assert len(fetcher.requests) == 1


def test_late_result_of_an_ended_version_is_ignored(
    source: ProDjLinkPdbSource, fetcher: FakeFetcher
) -> None:
    tick(source, 0.0, rekordbox_id=7)
    old_job = fetcher.jobs[-1]
    tick(source, 1.0, ips={1: IP_1, 2: IP_3}, rekordbox_id=7)  # new address while reading
    new_job = fetcher.jobs[-1]
    assert old_job.cancelled.is_set()
    assert (new_job.host, new_job.generation > old_job.generation) == (IP_3, True)
    fetcher.answer_job(old_job, stick_a(), 2.0)  # arrives after the change
    assert title_on(source, 2.0) is None
    fetcher.answer_job(old_job, OSError("late"), 2.0)  # a late failure leaves no wait behind
    fetcher.answer_job(new_job, stick_b(), 3.0)
    assert title_on(source, 3.0) == "Stick B 7"


def test_a_new_mac_address_ends_the_version(
    source: ProDjLinkPdbSource, fetcher: FakeFetcher
) -> None:
    tick(source, 0.0, rekordbox_id=7)
    fetcher.answer((2, TrackSlot.USB), stick_a(), 0.5)
    source.handle_packet(keep_alive(2, IP_2, mac="02:00:00:00:00:99"), 1.0)
    assert title_on(source, 1.0) is None
    assert len(fetcher.requests) == 2  # the new version is read again
    assert [m.state for m in source.media()] == [MediaReadState.READING]


# --- Vanished players -------------------------------------------------------------


class FailingFetcher(FakeFetcher):
    """Answers every request at once with a failure, like an unreachable player."""

    def __init__(self) -> None:
        super().__init__()
        self.now = 0.0
        self.times: list[float] = []

    def request(self, job: FetchJob) -> None:
        super().request(job)
        self.times.append(self.now)
        self.answer_job(job, OSError("unreachable"), self.now)


def test_a_vanished_source_player_gets_no_more_requests() -> None:
    fetcher = FailingFetcher()
    source = ProDjLinkPdbSource(fetcher)
    source.handle_packet(keep_alive(2, IP_2), 0.0)
    for second in range(121):
        fetcher.now = float(second)
        # Deck 1 keeps playing a track from player 2, which went silent after 0 s.
        tick(source, float(second), ips={1: IP_1}, device_number=1, source_player=2)
    assert fetcher.times == [0.0]
    fetcher.now = 121.0
    tick(source, 121.0, device_number=1, source_player=2)  # player 2 announces itself again
    assert fetcher.times == [0.0, 121.0]


def test_the_wait_after_failures_survives_a_vanished_player() -> None:
    fetcher = FailingFetcher()
    source = ProDjLinkPdbSource(fetcher)
    tick(source, 0.0, device_number=1, source_player=2)  # fails: next try 30 s later
    for second in range(1, 20):  # player 2 is silent long enough to count as gone
        fetcher.now = float(second)
        tick(source, float(second), ips={1: IP_1}, device_number=1, source_player=2)
    for second in range(20, 31):  # back, but the wait is not over before 30 s
        fetcher.now = float(second)
        tick(source, float(second), device_number=1, source_player=2)
    assert fetcher.times == [0.0, 30.0]


def test_a_running_read_of_a_vanished_player_is_stopped_and_its_result_ignored(
    source: ProDjLinkPdbSource, fetcher: FakeFetcher
) -> None:
    tick(source, 0.0, device_number=1, source_player=2, rekordbox_id=7)
    running = fetcher.jobs[-1]
    for second in range(1, 12):
        tick(source, float(second), ips={1: IP_1}, device_number=1, source_player=2, rekordbox_id=7)
    assert running.cancelled.is_set()
    assert source.media() == ()
    fetcher.answer_job(running, stick_a(), 12.0)
    assert title_on(source, 12.0, device_number=1) is None
    assert len(fetcher.requests) == 1


def test_a_rejected_keep_alive_does_not_confirm_the_player(fetcher: FakeFetcher) -> None:
    plausible = {"value": True}
    source = ProDjLinkPdbSource(fetcher, lambda packet: plausible["value"])
    tick(source, 0.0, rekordbox_id=7)
    fetcher.answer((2, TrackSlot.USB), stick_a(), 0.5)
    plausible["value"] = False
    for second in range(1, 12):  # only implausible keep-alives from now on
        tick(source, float(second), rekordbox_id=7)
    assert source.media() == ()
    assert title_on(source, 12.0) is None


def test_media_status_follows_the_current_version(
    source: ProDjLinkPdbSource, fetcher: FakeFetcher
) -> None:
    key = (2, TrackSlot.USB)
    tick(source, 0.0, rekordbox_id=7)
    running = fetcher.jobs[-1]
    running.bytes_read, running.total_bytes = 8192, 16384
    assert source.media() == (
        MediaStatus(2, TrackSlot.USB, MediaReadState.READING, bytes_read=8192, total_bytes=16384),
    )
    fetcher.answer(key, OSError("unreachable"), 1.0)
    assert source.media() == (
        MediaStatus(2, TrackSlot.USB, MediaReadState.FAILED, "OSError: unreachable"),
    )
    tick(source, 31.0, since=0.0, rekordbox_id=7)
    fetcher.answer(key, stick_a(), 32.0)
    assert source.media() == (MediaStatus(2, TrackSlot.USB, MediaReadState.READY),)
    source.snapshot(31.0 + HOST_EXPIRY_S + 1)
    assert source.media() == ()


# --- Real fetcher and medium versions ---------------------------------------------


def test_real_fetcher_skips_a_job_cancelled_before_it_started(
    server: FakeNfsServer, real_fetcher: ExportPdbFetcher
) -> None:
    results = collect(real_fetcher)
    cancelled = job()
    cancelled.cancelled.set()
    real_fetcher.request(cancelled)
    _, result, _ = results.get(timeout=WAIT_S)
    assert isinstance(result, FetchCancelledError)
    assert server.calls == []


def test_real_fetcher_stops_a_read_whose_medium_version_ended() -> None:
    data = bytes(range(256)) * 160  # 40 KiB, five READs
    with FakeNfsServer(exports={"/C/": export_tree(data)}) as fake:
        real = ExportPdbFetcher(
            pacer=RatePacer(50.0), rpc_options=FAST, portmapper_port=fake.portmap_port
        )
        try:
            results = collect(real)
            running = job()
            real.request(running)
            deadline = time.monotonic() + WAIT_S
            while not fake.read_offsets and time.monotonic() < deadline:
                time.sleep(0.001)
            running.cancelled.set()
            _, result, _ = results.get(timeout=WAIT_S)
            assert isinstance(result, FetchCancelledError)
            assert 1 <= len(fake.read_offsets) < 5
            assert running.bytes_read == 8192 * len(fake.read_offsets)
            assert running.total_bytes == len(data)
            assert fake.umounts == ["/C/"]  # The mount is released all the same.
        finally:
            real.close()


def test_real_fetcher_does_not_continue_a_partial_read_of_another_version(
    server: FakeNfsServer, real_fetcher: ExportPdbFetcher
) -> None:
    results = collect(real_fetcher)
    server.drop_reads_after = 1
    real_fetcher.request(job(generation=1))
    assert isinstance(results.get(timeout=WAIT_S)[1], Exception)
    server.drop_reads_after = None
    server.read_offsets.clear()
    real_fetcher.request(job(generation=2))  # another version of the same medium
    assert isinstance(results.get(timeout=WAIT_S)[1], ExportDatabase)
    assert server.read_offsets[0] == 0
