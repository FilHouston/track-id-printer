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
    MISS_REFETCH_INTERVAL_S,
    PLAYER_GONE_S,
    DeliverFunction,
    FetchResult,
    MediumKey,
    retry_delay_s,
)

FAST = RpcOptions(timeout=0.2, attempts=3)
WAIT_S = 5.0

IP_1 = "169.254.10.1"
IP_2 = "169.254.10.2"


class FakeFetcher:
    """Records requests; the test delivers results by hand."""

    def __init__(self) -> None:
        self.requests: list[tuple[str, int, MediumKey]] = []
        self.loading_calls: list[bool] = []
        self.deliver: DeliverFunction | None = None

    def bind(self, deliver: DeliverFunction) -> None:
        self.deliver = deliver

    def request(self, host: str, slot: int, key: MediumKey) -> None:
        self.requests.append((host, slot, key))

    def set_loading(self, loading: bool) -> None:
        self.loading_calls.append(loading)

    def answer(self, key: MediumKey, result: FetchResult, now: float) -> None:
        assert self.deliver is not None
        self.deliver(key, result, now)


def parsed(port: int, data: bytes) -> Packet:
    packet = parse_packet(port, data)
    assert packet is not None
    return packet


def keep_alive(device_number: int, ip: str) -> Packet:
    return parsed(KEEP_ALIVE_PORT, build_keep_alive(device_number=device_number, ip=ip))


def status(**kwargs: int | bool) -> Packet:
    return parsed(STATUS_PORT, build_player_status(**kwargs))  # type: ignore[arg-type]


def database(*track_ids: int) -> ExportDatabase:
    built = build_export(
        [SynthTrack(i, f"Title {i}", artist_id=1, duration_s=300) for i in track_ids],
        [SynthArtist(1, "Artist")],
    )
    return parse_export(built.data)


@pytest.fixture
def fetcher() -> FakeFetcher:
    return FakeFetcher()


@pytest.fixture
def source(fetcher: FakeFetcher) -> ProDjLinkPdbSource:
    return ProDjLinkPdbSource(fetcher)


def tick(
    source: ProDjLinkPdbSource, now: float, *, ips: dict[int, str] | None = None, **kw: Any
) -> None:
    """Announce players and send one status packet, as a running set would."""
    for number, ip in (ips if ips is not None else {1: IP_1, 2: IP_2}).items():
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
    for now, count in [(5.0, 1), (30.9, 1), (31.0, 2)]:
        tick(source, now)
        assert len(fetcher.requests) == count
    fetcher.answer(key, OSError("unreachable"), 31.0)  # second failure waits 60 s
    for now, count in [(60.0, 2), (90.9, 2), (91.0, 3)]:
        tick(source, now)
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
    tick(source, 30.0)
    fetcher.answer(key, database(1), 30.0)  # does not contain the track on deck
    tick(source, 90.0)  # miss refetch; the failure left no backoff behind
    assert len(fetcher.requests) == 3


# --- Lookup miss ------------------------------------------------------------------


def test_lookup_miss_refetches_rate_limited(
    source: ProDjLinkPdbSource, fetcher: FakeFetcher
) -> None:
    key = (2, TrackSlot.USB)
    tick(source, 0.0, rekordbox_id=99)
    fetcher.answer(key, database(1, 2), 1.0)  # stick content unknown to us
    for now, count in [(10.0, 1), (MISS_REFETCH_INTERVAL_S - 0.1, 1), (MISS_REFETCH_INTERVAL_S, 2)]:
        tick(source, now, rekordbox_id=99)
        assert len(fetcher.requests) == count
    # While the refetch runs nothing else is requested, the old database stays.
    tick(source, 200.0, rekordbox_id=99)
    assert len(fetcher.requests) == 2
    fetcher.answer(key, database(99), 201.0)
    tick(source, 202.0, rekordbox_id=99)
    assert source.snapshot(202.0).decks[0].track is not None
    for now in (230.0, 260.0, 290.0, 320.0):  # a long time, but the player keeps announcing
        tick(source, now, rekordbox_id=99)
    assert len(fetcher.requests) == 2


def test_failed_refetch_keeps_old_database(
    source: ProDjLinkPdbSource, fetcher: FakeFetcher
) -> None:
    key = (2, TrackSlot.USB)
    tick(source, 0.0, rekordbox_id=1)
    fetcher.answer(key, database(1), 0.5)
    tick(source, 10.0, rekordbox_id=2)  # miss, but rate limit not over
    tick(source, 61.0, rekordbox_id=2)
    fetcher.answer(key, OSError("x"), 62.0)
    tick(source, 63.0, rekordbox_id=1)
    assert source.snapshot(63.0).decks[0].track is not None
    tick(source, 125.0, rekordbox_id=2)  # backoff and rate limit are over
    assert len(fetcher.requests) == 3


def test_known_track_never_refetches(source: ProDjLinkPdbSource, fetcher: FakeFetcher) -> None:
    tick(source, 0.0, rekordbox_id=1)
    fetcher.answer((2, TrackSlot.USB), database(1), 0.5)
    for step in range(1, 50):
        tick(source, step * 10.0, rekordbox_id=1)
    assert len(fetcher.requests) == 1


# --- Eviction ---------------------------------------------------------------------


def test_media_of_vanished_player_are_dropped(
    source: ProDjLinkPdbSource, fetcher: FakeFetcher
) -> None:
    key = (2, TrackSlot.USB)
    tick(source, 0.0)
    fetcher.answer(key, database(1234), 0.5)
    source.snapshot(PLAYER_GONE_S - 1)  # silent, but not long enough
    tick(source, PLAYER_GONE_S - 0.5)
    assert len(fetcher.requests) == 1
    source.snapshot(PLAYER_GONE_S - 0.5 + PLAYER_GONE_S + 1)  # now it is gone
    tick(source, 300.0)
    assert len(fetcher.requests) == 2
    assert source.snapshot(300.0).decks[0].track is None


def test_result_for_dropped_medium_is_ignored(
    source: ProDjLinkPdbSource, fetcher: FakeFetcher
) -> None:
    fetcher.answer((9, TrackSlot.USB), database(1234), 0.0)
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
    real.bind(lambda key, result, now: results.put((key, result, now)))
    return results


def test_real_fetcher_downloads_database(real_fetcher: ExportPdbFetcher) -> None:
    results = collect(real_fetcher)
    real_fetcher.request("127.0.0.1", TrackSlot.USB, (3, TrackSlot.USB))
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
    real_fetcher.request("127.0.0.1", TrackSlot.USB, (3, TrackSlot.USB))
    _, result, _ = results.get(timeout=WAIT_S)
    assert isinstance(result, Exception)


def test_real_fetcher_rejects_unsupported_slot(real_fetcher: ExportPdbFetcher) -> None:
    results = collect(real_fetcher)
    real_fetcher.request("127.0.0.1", TrackSlot.CD, (3, TrackSlot.CD))
    assert isinstance(results.get(timeout=WAIT_S)[1], Exception)


def test_real_fetcher_pauses_while_deck_loads(
    server: FakeNfsServer, real_fetcher: ExportPdbFetcher
) -> None:
    results = collect(real_fetcher)
    real_fetcher.set_loading(True)
    real_fetcher.request("127.0.0.1", TrackSlot.USB, (3, TrackSlot.USB))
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
        real_fetcher.request("127.0.0.1", TrackSlot.USB, (player, TrackSlot.USB))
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
    real_fetcher.request("127.0.0.1", TrackSlot.USB, (3, TrackSlot.USB))
    _, failed, _ = results.get(timeout=WAIT_S)
    assert isinstance(failed, Exception)
    assert "reading track data failed" in caplog.text
    server.drop_reads_after = None
    server.read_offsets.clear()
    real_fetcher.request("127.0.0.1", TrackSlot.USB, (3, TrackSlot.USB))
    _, result, _ = results.get(timeout=WAIT_S)
    assert isinstance(result, ExportDatabase)
    assert server.read_offsets[0] > 0  # Continued, did not start at zero.
    assert "continuing track data download at byte" in caplog.text
    assert "track data read, " in caplog.text


def test_resume_states_are_bounded(real_fetcher: ExportPdbFetcher) -> None:
    for player in range(5):
        real_fetcher._resume_state("127.0.0.1", (player, TrackSlot.USB))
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
    fetcher.requests.clear()
    source.deliver((1, TrackSlot.USB), RuntimeError("x"), 100.0)
    tick(source, 200.0, ips={}, source_player=1)
    assert fetcher.requests == []
