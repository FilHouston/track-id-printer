# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Tests for the ONC RPC helpers and the read-only NFS client."""

from __future__ import annotations

import random
import threading
import time
from collections.abc import Iterator

import pytest

from nfs_fake_server import MOUNT, NFS, PORTMAP, FakeNfsServer, Tree
from track_id_printer.library import nfs, onc_rpc
from track_id_printer.library.nfs import (
    MAX_FILE_SIZE,
    FileTooLargeError,
    MountRefusedError,
    NfsError,
    NfsFileNotFoundError,
    RatePacer,
    ResumeState,
    StaleHandleError,
    UnsupportedSlotError,
    fetch_export_pdb,
)
from track_id_printer.library.onc_rpc import (
    AUTH_UNIX_CREDENTIALS,
    RpcOptions,
    RpcTimeoutError,
    XdrError,
    XdrReader,
    build_call,
    pack_fixed_opaque,
    pack_opaque,
    pack_u32,
    parse_reply,
)
from track_id_printer.prodj.packets import TrackSlot

FAST = RpcOptions(timeout=0.2, attempts=3)


def make_data(size: int) -> bytes:
    return random.Random(size).randbytes(size)  # noqa: S311 - test data


def make_tree(data: bytes) -> Tree:
    return {"PIONEER": {"rekordbox": {"export.pdb": data}}}


class CountingPacer:
    paused = False

    def __init__(self) -> None:
        self.calls = 0

    def before_request(self) -> None:
        self.calls += 1


@pytest.fixture
def server() -> Iterator[FakeNfsServer]:
    with FakeNfsServer(exports={"/C/": make_tree(make_data(20000))}) as fake:
        yield fake


def fetch(server: FakeNfsServer, **kwargs: object) -> bytes:
    options = kwargs.pop("rpc_options", FAST)
    pacer = kwargs.pop("pacer", CountingPacer())
    return fetch_export_pdb(
        "127.0.0.1",
        TrackSlot.USB,
        pacer=pacer,  # type: ignore[arg-type]
        rpc_options=options,  # type: ignore[arg-type]
        portmapper_port=server.portmap_port,
    )


# --- XDR ----------------------------------------------------------------------


def test_xdr_encoding() -> None:
    assert pack_u32(1) == b"\x00\x00\x00\x01"
    assert pack_opaque(b"abcde") == b"\x00\x00\x00\x05abcde\x00\x00\x00"
    assert pack_opaque(b"") == b"\x00\x00\x00\x00"
    assert pack_fixed_opaque(b"ab", 2) == b"ab\x00\x00"


@pytest.mark.parametrize("value", [-1, 2**32])
def test_pack_u32_rejects_out_of_range(value: int) -> None:
    with pytest.raises(XdrError):
        pack_u32(value)


def test_pack_fixed_opaque_rejects_wrong_size() -> None:
    with pytest.raises(XdrError):
        pack_fixed_opaque(b"abc", 4)


def test_xdr_reader_roundtrip() -> None:
    reader = XdrReader(pack_u32(7) + pack_opaque(b"xyz") + pack_fixed_opaque(b"12345", 5))
    assert reader.u32() == 7
    assert reader.opaque(10) == b"xyz"
    assert reader.fixed_opaque(5) == b"12345"
    assert reader.remaining == 0


@pytest.mark.parametrize(
    "data",
    [b"\x00\x00", pack_u32(100) + b"abc", pack_u32(0xFFFFFFFF), pack_u32(4) + b"abcd"[:3]],
)
def test_xdr_reader_rejects_truncated_or_oversized(data: bytes) -> None:
    reader = XdrReader(data)
    with pytest.raises(XdrError):
        if len(data) < 4:
            reader.u32()
        else:
            reader.opaque(50)


def test_auth_unix_credentials_layout() -> None:
    assert AUTH_UNIX_CREDENTIALS.flavor == 1
    reader = XdrReader(AUTH_UNIX_CREDENTIALS.body)
    assert reader.u32() == 0  # stamp
    assert reader.opaque(255) == b"track-id-printer"
    assert [reader.u32() for _ in range(3)] == [0, 0, 0]  # uid, gid, no groups
    assert reader.remaining == 0
    assert len(AUTH_UNIX_CREDENTIALS.body) % 4 == 0


def test_build_call_layout() -> None:
    call = build_call(0x11223344, 100003, 2, 6, b"ARGS", AUTH_UNIX_CREDENTIALS)
    reader = XdrReader(call)
    assert [reader.u32() for _ in range(6)] == [0x11223344, 0, 2, 100003, 2, 6]
    assert reader.u32() == 1
    assert reader.opaque(400) == AUTH_UNIX_CREDENTIALS.body
    assert reader.u32() == 0
    assert reader.opaque(400) == b""
    assert call.endswith(b"ARGS")


def _reply(xid: int, *words: int, tail: bytes = b"") -> bytes:
    return b"".join(pack_u32(w) for w in (xid, 1, *words)) + tail


def test_parse_reply_success() -> None:
    reply = parse_reply(_reply(5, 0, 0, 0, 0, tail=b"DATA"))
    assert (reply.xid, reply.results) == (5, b"DATA")


@pytest.mark.parametrize(
    ("data", "error"),
    [
        (_reply(1, 0, 0, 0, 1), onc_rpc.RpcAcceptError),
        (_reply(1, 0, 0, 0, 3), onc_rpc.RpcAcceptError),
        (_reply(1, 1, 0, 2, 2), onc_rpc.RpcDeniedError),
        (_reply(1, 1, 1, 1), onc_rpc.RpcDeniedError),
        (_reply(1, 7), onc_rpc.RpcProtocolError),
        (_reply(1, 0, 0, 999), onc_rpc.RpcProtocolError),
        (b"\x00\x00\x00\x01", onc_rpc.RpcProtocolError),
        (pack_u32(1) + pack_u32(0), onc_rpc.RpcProtocolError),
    ],
)
def test_parse_reply_failures(data: bytes, error: type[Exception]) -> None:
    with pytest.raises(error):
        parse_reply(data)


def test_rpc_options_validation() -> None:
    with pytest.raises(ValueError, match="timeout"):
        RpcOptions(timeout=0)
    with pytest.raises(ValueError, match="attempts"):
        RpcOptions(attempts=0)


def test_defaults() -> None:
    options = RpcOptions()
    assert (options.timeout, options.attempts) == (2.0, 3)


# --- injectable transport ------------------------------------------------------


class ScriptedConnection:
    """Answers each sent call with datagrams computed from the call's XID."""

    def __init__(self, script: list[list[bytes] | None]) -> None:
        self.script = script
        self.sent_xids: list[int] = []
        self.inbox: list[bytes] = []
        self.closed = False

    def send(self, data: bytes) -> None:
        xid = int.from_bytes(data[:4], "big")
        self.sent_xids.append(xid)
        step = self.script.pop(0)
        if step is not None:
            self.inbox = [reply.replace(b"XIDX", pack_u32(xid)) for reply in step]

    def receive(self, timeout: float) -> bytes | None:
        return self.inbox.pop(0) if self.inbox else None

    def close(self) -> None:
        self.closed = True


def test_client_uses_fresh_xid_per_attempt_and_ignores_foreign_replies() -> None:
    xids = iter([10, 10, 11, 12])  # the repeated 10 must be skipped
    good = _reply(0, 0, 0, 0, 0, tail=b"OK").replace(pack_u32(0), b"XIDX", 1)
    foreign = pack_u32(999) + good[4:]
    connection = ScriptedConnection([None, [foreign, good]])
    ticks = iter(range(1000))
    options = RpcOptions(
        timeout=5,
        attempts=3,
        transport=lambda host, port: connection,
        xid_source=lambda: next(xids),
        clock=lambda: float(next(ticks)) / 100,
    )
    assert onc_rpc.RpcClient("h", 1, options).call(1, 1, 1) == b"OK"
    assert connection.sent_xids == [10, 11]
    assert connection.closed


def test_client_times_out_after_all_attempts() -> None:
    connection = ScriptedConnection([None, None])
    options = RpcOptions(timeout=0.1, attempts=2, transport=lambda host, port: connection)
    with pytest.raises(RpcTimeoutError):
        onc_rpc.RpcClient("h", 1, options).call(1, 1, 1)
    assert len(connection.sent_xids) == 2


# --- full download ---------------------------------------------------------------


@pytest.mark.parametrize("size", [0, 1, 8191, 8192, 8193, 16384, 50000])
def test_download_sizes(size: int) -> None:
    data = make_data(size)
    pacer = CountingPacer()
    with FakeNfsServer(exports={"/C/": make_tree(data)}) as fake:
        assert fetch(fake, pacer=pacer) == data
        assert fake.violations == []
        expected_reads = -(-size // 8192)
        assert len(fake.read_offsets) == expected_reads
        # Paced: two GETPORTs, MNT, three LOOKUPs and every READ; UMNT is exempt.
        assert pacer.calls == 2 + 1 + 3 + expected_reads
        assert fake.read_offsets == [i * 8192 for i in range(expected_reads)]


def test_sd_slot_uses_b_export() -> None:
    data = make_data(100)
    with FakeNfsServer(exports={"/B/": make_tree(data)}) as fake:
        result = fetch_export_pdb(
            "127.0.0.1", TrackSlot.SD, rpc_options=FAST, portmapper_port=fake.portmap_port
        )
        assert result == data
        assert fake.mounts == ["/B/"]


@pytest.mark.parametrize("slot", [TrackSlot.EMPTY, TrackSlot.CD, TrackSlot.REKORDBOX, 99])
def test_unsupported_slot(slot: int) -> None:
    with pytest.raises(UnsupportedSlotError):
        fetch_export_pdb("127.0.0.1", slot, rpc_options=FAST)


def test_names_are_utf16le_and_credentials_are_auth_unix(server: FakeNfsServer) -> None:
    fetch(server)
    assert server.violations == []
    nfs_credentials = {c for c in server.credentials if c[0] == 1}
    assert nfs_credentials == {(1, AUTH_UNIX_CREDENTIALS.body)}


def test_ports_come_from_portmapper(server: FakeNfsServer) -> None:
    fetch(server)
    assert server.calls[:2] == [(PORTMAP, 3), (PORTMAP, 3)]
    assert server.violations == []


# --- faults ----------------------------------------------------------------------


def test_lost_replies_are_retried(server: FakeNfsServer) -> None:
    server.drop_next(1, PORTMAP)
    server.drop_next(2, NFS)
    assert len(fetch(server)) == 20000


def test_too_many_lost_replies_time_out(server: FakeNfsServer) -> None:
    server.drop_next(3, PORTMAP)
    with pytest.raises(RpcTimeoutError):
        fetch(server)


def test_wrong_xid_replies_are_ignored(server: FakeNfsServer) -> None:
    server.extra_wrong_xid = 1000
    assert len(fetch(server)) == 20000


def test_only_wrong_xid_replies_time_out(server: FakeNfsServer) -> None:
    server.only_wrong_xid = 1000
    with pytest.raises(RpcTimeoutError):
        fetch(server, rpc_options=RpcOptions(timeout=0.1, attempts=2))


def test_stale_handle_recovery_continues_at_same_offset() -> None:
    data = make_data(50000)
    with FakeNfsServer(exports={"/C/": make_tree(data)}) as fake:
        fake.stale_every = 3
        assert fetch(fake) == data
        # Reads 1, 2 succeed, 3 is stale and retried at the same offset after re-mounting.
        assert fake.read_offsets[:4] == [0, 8192, 16384, 16384]
        assert len(fake.mounts) == len(fake.umounts) > 1


def test_frequent_stale_handles_with_progress_do_not_abort() -> None:
    # Every second READ is stale: far more recoveries than the limit in total,
    # but each one makes progress, as players do during long downloads.
    data = make_data(30 * 8192)
    with FakeNfsServer(exports={"/C/": make_tree(data)}) as fake:
        fake.stale_every = 2
        assert fetch(fake) == data
        assert len(fake.mounts) > nfs.MAX_STALE_RECOVERIES + 1
        assert len(fake.umounts) == len(fake.mounts)


def test_stale_recovery_is_bounded() -> None:
    with FakeNfsServer(exports={"/C/": make_tree(make_data(50000))}) as fake:
        fake.stale_every = 1
        with pytest.raises(StaleHandleError):
            fetch(fake)
        assert len(fake.mounts) == nfs.MAX_STALE_RECOVERIES + 1
        assert len(fake.umounts) == len(fake.mounts)


def test_umount_follows_every_mount(server: FakeNfsServer) -> None:
    fetch(server)
    assert server.mounts == server.umounts == ["/C/"]


def test_mount_refused(server: FakeNfsServer) -> None:
    server.refuse_mount = True
    with pytest.raises(MountRefusedError) as excinfo:
        fetch(server)
    assert excinfo.value.status == 13
    assert "refused" in str(excinfo.value)
    assert server.mounts == server.umounts == ["/C/"]


def test_missing_file_reports_not_found_and_unmounts() -> None:
    with FakeNfsServer(exports={"/C/": {"PIONEER": {}}}) as fake:
        with pytest.raises(NfsFileNotFoundError, match="rekordbox"):
            fetch(fake)
        assert fake.umounts == ["/C/"]


def test_oversized_file_refused_without_reading() -> None:
    class Huge(bytes):
        """Pretends to be a huge file without allocating it."""

        def __len__(self) -> int:
            return MAX_FILE_SIZE + 1

    with FakeNfsServer(exports={"/C/": make_tree(Huge())}) as fake:
        with pytest.raises(FileTooLargeError):
            fetch(fake)
        assert fake.read_offsets == []
        assert fake.umounts == ["/C/"]


# --- pacing ---------------------------------------------------------------------


def test_rate_pacer_limits_rate() -> None:
    now = [0.0]
    sleeps: list[float] = []

    def sleep(seconds: float) -> None:
        sleeps.append(seconds)
        now[0] += seconds

    pacer = RatePacer(4, clock=lambda: now[0], sleep=sleep)
    for _ in range(4):
        pacer.before_request()
    assert sleeps == pytest.approx([0.25, 0.25, 0.25])
    now[0] += 10
    sleeps.clear()
    pacer.before_request()
    assert sleeps == []


def test_rate_pacer_pause_blocks_until_resumed() -> None:
    now = [0.0]
    sleeps: list[float] = []
    pacer = RatePacer(4, clock=lambda: now[0], sleep=lambda s: _sleep(s), poll_interval=0.5)

    def _sleep(seconds: float) -> None:
        sleeps.append(seconds)
        now[0] += seconds
        if len(sleeps) == 3:
            pacer.resume()

    pacer.pause()
    assert pacer.paused
    pacer.before_request()
    assert sleeps == [0.5, 0.5, 0.5]
    assert not pacer.paused


def test_rate_pacer_rejects_bad_rate() -> None:
    with pytest.raises(ValueError, match="positive"):
        RatePacer(0)


def test_rate_pacer_holds_back_a_request_paused_during_the_interval_wait() -> None:
    now = [0.0]
    sleeps: list[float] = []
    pacer = RatePacer(4, clock=lambda: now[0], sleep=lambda s: _sleep(s), poll_interval=0.5)

    def _sleep(seconds: float) -> None:
        sleeps.append(seconds)
        now[0] += seconds
        if len(sleeps) == 1:
            pacer.pause()  # A deck starts loading while the pacer waits for the interval.
        elif len(sleeps) == 3:
            pacer.resume()

    pacer.before_request()
    pacer.before_request()
    assert sleeps == [0.25, 0.5, 0.5]  # Released only after the pause ended.
    assert not pacer.paused


def test_client_calls_before_send_before_every_attempt() -> None:
    connection = ScriptedConnection([None, None, None])
    sent_before: list[int] = []
    options = RpcOptions(timeout=0.01, attempts=3, transport=lambda host, port: connection)
    with pytest.raises(RpcTimeoutError):
        onc_rpc.RpcClient("h", 1, options).call(
            1, 1, 1, before_send=lambda: sent_before.append(len(connection.sent_xids))
        )
    assert sent_before == [0, 1, 2]  # Retries are released one by one as well.


def test_client_sends_nothing_once_before_send_raises() -> None:
    connection = ScriptedConnection([None, None])
    released = iter([True, False])

    def before_send() -> None:
        if not next(released):
            raise RuntimeError("stopped")

    options = RpcOptions(timeout=0.01, attempts=2, transport=lambda host, port: connection)
    with pytest.raises(RuntimeError, match="stopped"):
        onc_rpc.RpcClient("h", 1, options).call(1, 1, 1, before_send=before_send)
    assert len(connection.sent_xids) == 1
    assert connection.closed


# --- pausing against a server ------------------------------------------------------
#
# A deck that starts loading must stop every further datagram to the players,
# whenever the pause starts: before the first request, while the pacer waits
# for its interval, or while an RPC call waits for a reply that never comes.

WAIT_S = 5.0
HOLD_S = 0.6
"""How long a pause is held; longer than the RPC timeout and many pacer intervals."""


def _read_in_thread(
    server: FakeNfsServer, pacer: RatePacer, options: RpcOptions = FAST
) -> tuple[threading.Thread, list[object]]:
    outcome: list[object] = []

    def run() -> None:
        try:
            outcome.append(fetch(server, pacer=pacer, rpc_options=options))
        except Exception as error:  # Reported to the test.
            outcome.append(error)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread, outcome


def _reads(server: FakeNfsServer) -> int:
    return sum(1 for call in server.calls if call == (NFS, nfs.NfsProc.READ))


def test_paused_before_the_first_request_nothing_is_sent() -> None:
    data = make_data(16384)
    with FakeNfsServer(exports={"/C/": make_tree(data)}) as fake:
        pacer = RatePacer(1000.0, poll_interval=0.01)
        pacer.pause()
        thread, outcome = _read_in_thread(fake, pacer)
        time.sleep(HOLD_S)
        assert fake.calls == []  # Not even a portmapper lookup.
        pacer.resume()
        thread.join(WAIT_S)
        assert outcome == [data]


def test_pause_during_the_interval_wait_holds_back_the_next_read() -> None:
    data = make_data(16384)
    with FakeNfsServer(exports={"/C/": make_tree(data)}) as fake:
        now = [0.0]
        paused = threading.Event()

        def sleep(seconds: float) -> None:
            # The first wait after the first block: the pause starts during it.
            if not paused.is_set() and fake.read_offsets == [0]:
                pacer.pause()
                paused.set()
            now[0] += seconds
            time.sleep(0.001)

        pacer = RatePacer(4.0, clock=lambda: now[0], sleep=sleep, poll_interval=0.01)
        thread, outcome = _read_in_thread(fake, pacer)
        assert paused.wait(WAIT_S)
        time.sleep(HOLD_S)
        assert fake.read_offsets == [0]  # No READ at byte 8192 while paused.
        pacer.resume()
        thread.join(WAIT_S)
        assert outcome == [data]
        assert fake.read_offsets == [0, 8192]


def test_pause_while_a_read_times_out_holds_back_the_retry() -> None:
    data = make_data(16384)
    with FakeNfsServer(exports={"/C/": make_tree(data)}) as fake:
        fake.drop_reads = 1
        pacer = RatePacer(1000.0, poll_interval=0.01)
        thread, outcome = _read_in_thread(fake, pacer, RpcOptions(timeout=0.3, attempts=3))
        deadline = time.monotonic() + WAIT_S
        while _reads(fake) < 1 and time.monotonic() < deadline:
            time.sleep(0.002)
        pacer.pause()  # Before the unanswered READ times out.
        time.sleep(HOLD_S)
        assert _reads(fake) == 1  # The retry waits for the end of the pause.
        pacer.resume()
        thread.join(WAIT_S)
        assert outcome == [data]
        assert _reads(fake) == 3  # The unanswered READ, its retry and the second block.


def test_no_unmount_while_paused_after_a_failed_read() -> None:
    data = make_data(16384)
    with FakeNfsServer(exports={"/C/": make_tree(data)}) as fake:
        fake.drop_reads = 1
        pacer = RatePacer(1000.0, poll_interval=0.01)
        thread, outcome = _read_in_thread(fake, pacer, RpcOptions(timeout=0.3, attempts=1))
        deadline = time.monotonic() + WAIT_S
        while _reads(fake) < 1 and time.monotonic() < deadline:
            time.sleep(0.002)
        pacer.pause()  # Before the only attempt of the READ times out.
        thread.join(WAIT_S)
        assert len(outcome) == 1
        assert isinstance(outcome[0], RpcTimeoutError)
        assert (MOUNT, 3) not in fake.calls  # No UMNT reaches the player while paused.
        pacer.resume()


# --- read-only by construction ------------------------------------------------------


def test_only_read_procedures_exist() -> None:
    assert {p.value for p in nfs.PortmapProc} == {3}
    assert {p.value for p in nfs.MountProc} == {1, 3}
    assert {p.value for p in nfs.NfsProc} == {1, 4, 6}
    assert {p.name for p in nfs.NfsProc} == {"GETATTR", "LOOKUP", "READ"}
    assert {p.name for p in nfs.MountProc} == {"MNT", "UMNT"}


def test_client_sends_only_allowed_procedures(server: FakeNfsServer) -> None:
    server.stale_every = 2
    fetch(server)
    assert set(server.calls) <= {(PORTMAP, 3), (MOUNT, 1), (MOUNT, 3), (NFS, 4), (NFS, 6)}
    assert (NFS, 6) in server.calls


def test_getattr_matches_lookup_size() -> None:
    with FakeNfsServer(exports={"/C/": make_tree(make_data(123))}) as fake:
        client = nfs.NfsClient("127.0.0.1", rpc_options=FAST, portmapper_port=fake.portmap_port)
        root = client.mount("/C/")
        handle = root
        for name in nfs.EXPORT_PDB_PATH:
            handle, size = client.lookup(handle, name)
        assert size == client.getattr_size(handle) == 123
        client.unmount("/C/")
        assert (MOUNT, 3) in fake.calls
        assert (NFS, 1) in fake.calls


# --- resuming ---------------------------------------------------------------------


def test_file_identity_comes_from_size_and_mtime() -> None:
    with FakeNfsServer(exports={"/C/": make_tree(make_data(123))}) as fake:
        fake.mtime = 1_700_000_000
        client = nfs.NfsClient("127.0.0.1", rpc_options=FAST, portmapper_port=fake.portmap_port)
        handle = client.mount("/C/")
        for name in nfs.EXPORT_PDB_PATH:
            handle, identity = client.lookup_identity(handle, name)
        assert identity == nfs.FileIdentity(123, 1_700_000_000, 0)


def test_failed_download_continues_at_the_offset() -> None:
    data = make_data(10 * 8192)
    state = ResumeState()
    with FakeNfsServer(exports={"/C/": make_tree(data)}) as fake:
        fake.mtime = 5
        fake.drop_reads_after = 4
        with pytest.raises(RpcTimeoutError):
            fetch_with(fake, state)
        assert len(state) == 4 * 8192
        fake.drop_reads_after = None
        fake.read_offsets.clear()
        assert fetch_with(fake, state) == data
        assert fake.read_offsets == [i * 8192 for i in range(4, 10)]


def test_changed_file_restarts_the_download() -> None:
    data = make_data(6 * 8192)
    state = ResumeState()
    with FakeNfsServer(exports={"/C/": make_tree(data)}) as fake:
        fake.mtime = 5
        fake.drop_reads_after = 3
        with pytest.raises(RpcTimeoutError):
            fetch_with(fake, state)
        fake.drop_reads_after = None
        fake.mtime = 6  # The stick was changed.
        fake.read_offsets.clear()
        assert fetch_with(fake, state) == data
        assert fake.read_offsets == [i * 8192 for i in range(6)]


def test_change_during_a_download_fails_and_clears_the_state(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state = ResumeState()
    real_lookup = nfs.NfsClient.lookup_identity
    lookups = 0

    def lookup(self: nfs.NfsClient, directory: bytes, name: str) -> tuple[bytes, nfs.FileIdentity]:
        nonlocal lookups
        handle, identity = real_lookup(self, directory, name)
        lookups += 1
        if lookups > 3:  # After the stale handle: the file looks different.
            identity = nfs.FileIdentity(identity.size, identity.mtime_seconds + 1, 0)
        return handle, identity

    monkeypatch.setattr(nfs.NfsClient, "lookup_identity", lookup)
    with FakeNfsServer(exports={"/C/": make_tree(make_data(4 * 8192))}) as fake:
        fake.stale_every = 3
        with pytest.raises(NfsError, match="changed during"):
            fetch_with(fake, state)
    assert len(state) == 0


def test_progress_is_reported_after_every_read() -> None:
    data = make_data(3 * 8192 + 5)
    seen: list[tuple[int, int]] = []
    with FakeNfsServer(exports={"/C/": make_tree(data)}) as fake:
        fetch_export_pdb(
            "127.0.0.1",
            TrackSlot.USB,
            rpc_options=FAST,
            portmapper_port=fake.portmap_port,
            progress=lambda done, total: seen.append((done, total)),
        )
    assert seen[-1] == (len(data), len(data))
    assert len(seen) == 4


def fetch_with(server: FakeNfsServer, state: ResumeState) -> bytes:
    return fetch_export_pdb(
        "127.0.0.1",
        TrackSlot.USB,
        pacer=CountingPacer(),
        rpc_options=FAST,
        portmapper_port=server.portmap_port,
        resume=state,
    )
