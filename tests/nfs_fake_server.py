# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""In-process fake portmapper, MOUNT and NFSv2 server on localhost UDP.

Serves a file tree given as nested dicts (``bytes`` values are files). Paths
and names must arrive as UTF-16LE; anything that looks like ASCII is recorded
as a violation and answered with NFS error 70, like players do. Faults can be
injected through the public attributes and :meth:`FakeNfsServer.drop_next`.
"""

from __future__ import annotations

import selectors
import socket
import struct
import threading
from dataclasses import dataclass, field
from types import TracebackType

from track_id_printer.library.onc_rpc import (
    AUTH_UNIX,
    MSG_CALL,
    MSG_REPLY,
    XdrReader,
    pack_fixed_opaque,
    pack_opaque,
    pack_u32,
)

Tree = dict[str, "Tree | bytes"]

PORTMAP, MOUNT, NFS = 100000, 100005, 100003
NFSERR_NOENT, NFSERR_STALE, MOUNT_EACCES = 2, 70, 13


@dataclass(slots=True)
class _Node:
    content: Tree | bytes


@dataclass
class FakeNfsServer:
    """Fake server; use as a context manager."""

    exports: dict[str, Tree]
    refuse_mount: bool = False
    stale_every: int = 0
    """Answer every K-th READ with error 70 (0 disables)."""
    mtime: int = 0
    """Modification time (seconds) reported for files."""
    drop_reads_after: int | None = None
    """Do not answer READs once this many have been served (``None`` disables)."""
    drop_reads: int = 0
    """Do not answer the next N READs (they still appear in ``calls``)."""
    extra_wrong_xid: int = 0
    """For the next N requests send a reply with a wrong XID before the real one."""
    only_wrong_xid: int = 0
    """For the next N requests send only a reply with a wrong XID."""

    calls: list[tuple[int, int]] = field(default_factory=list)
    """(program, procedure) of every call received, in order."""
    mounts: list[str] = field(default_factory=list)
    umounts: list[str] = field(default_factory=list)
    read_offsets: list[int] = field(default_factory=list)
    violations: list[str] = field(default_factory=list)
    credentials: list[tuple[int, bytes]] = field(default_factory=list)

    def __post_init__(self) -> None:
        self._nodes: dict[int, _Node] = {}
        self._drop: list[tuple[int | None, int]] = []
        self._read_count = 0
        self._sockets: dict[int, socket.socket] = {}
        self._stop = threading.Event()
        self._lock = threading.Lock()
        for program in (PORTMAP, MOUNT, NFS):
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.bind(("127.0.0.1", 0))
            self._sockets[program] = sock
        self._thread = threading.Thread(target=self._serve, daemon=True)

    # -- control

    @property
    def portmap_port(self) -> int:
        return int(self._sockets[PORTMAP].getsockname()[1])

    def drop_next(self, count: int, program: int | None = None) -> None:
        """Process but do not answer the next ``count`` calls (of ``program``)."""
        self._drop.append((program, count))

    def __enter__(self) -> FakeNfsServer:
        self._thread.start()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self._stop.set()
        self._thread.join(timeout=2)
        for sock in self._sockets.values():
            sock.close()

    # -- serving

    def _serve(self) -> None:
        selector = selectors.DefaultSelector()
        for program, sock in self._sockets.items():
            sock.setblocking(False)
            selector.register(sock, selectors.EVENT_READ, program)
        while not self._stop.is_set():
            for key, _ in selector.select(timeout=0.05):
                try:
                    data, peer = key.fileobj.recvfrom(65535)  # type: ignore[union-attr]
                except OSError:
                    continue
                self._handle(key.data, key.fileobj, data, peer)  # type: ignore[arg-type]
        selector.close()

    def _handle(
        self, listener: int, sock: socket.socket, data: bytes, peer: tuple[str, int]
    ) -> None:
        reader = XdrReader(data)
        xid = reader.u32()
        assert reader.u32() == MSG_CALL
        assert reader.u32() == 2
        program, _version, procedure = reader.u32(), reader.u32(), reader.u32()
        flavor = reader.u32()
        body = reader.opaque(400)
        reader.u32()
        reader.opaque(400)
        self.credentials.append((flavor, body))
        if program != listener:
            self.violations.append(f"program {program} sent to port of {listener}")
        self.calls.append((program, procedure))
        results = self._dispatch(program, procedure, reader)
        if results is None:
            accepted = pack_u32(3)  # PROC_UNAVAIL
            results = b""
        else:
            accepted = pack_u32(0)
        reply = (
            pack_u32(xid)
            + pack_u32(MSG_REPLY)
            + pack_u32(0)
            + pack_u32(0)
            + pack_opaque(b"")
            + accepted
            + results
        )
        if self._should_drop(program):
            return
        wrong = pack_u32((xid + 1) & 0xFFFFFFFF) + reply[4:]
        if self.only_wrong_xid > 0:
            self.only_wrong_xid -= 1
            sock.sendto(wrong, peer)
            return
        if self.extra_wrong_xid > 0:
            self.extra_wrong_xid -= 1
            sock.sendto(wrong, peer)
        sock.sendto(reply, peer)

    def _should_drop(self, program: int) -> bool:
        for index, (target, count) in enumerate(self._drop):
            if count > 0 and target in (None, program):
                self._drop[index] = (target, count - 1)
                return True
        return False

    def _dispatch(self, program: int, procedure: int, args: XdrReader) -> bytes | None:
        if program == PORTMAP and procedure == 3:
            wanted, _version, protocol, _port = (args.u32() for _ in range(4))
            assert protocol == 17
            sock = self._sockets.get(wanted)
            port = sock.getsockname()[1] if sock and wanted != PORTMAP else 0
            return pack_u32(port)
        if program == MOUNT:
            return self._mount(procedure, args)
        if program == NFS:
            return self._nfs(procedure, args)
        return None

    # -- tree

    @staticmethod
    def _utf16_name(raw: bytes) -> str | None:
        if raw.isascii() and b"\x00" not in raw:
            return None
        try:
            return raw.decode("utf-16-le")
        except UnicodeDecodeError:
            return None

    def _node_id(self, content: Tree | bytes) -> int:
        for node_id, node in self._nodes.items():
            if node.content is content:
                return node_id
        node_id = len(self._nodes) + 1
        self._nodes[node_id] = _Node(content)
        return node_id

    @staticmethod
    def _handle_for(node_id: int) -> bytes:
        return pack_fixed_opaque(struct.pack(">I", node_id) + bytes(28), 32)

    def _attributes(self, content: Tree | bytes) -> bytes:
        is_file = isinstance(content, bytes)
        size = len(content) if isinstance(content, bytes) else 4096
        fields = [1 if is_file else 2, 0o444, 1, 0, 0, size, 512, 0, (size + 511) // 512, 0, 0]
        return b"".join(pack_u32(v) for v in fields) + bytes(8) + pack_u32(self.mtime) + bytes(12)

    def _mount(self, procedure: int, args: XdrReader) -> bytes | None:
        if procedure == 1:
            raw = args.opaque(1024)
            path = self._utf16_name(raw)
            if path is None:
                self.violations.append(f"mount path not UTF-16LE: {raw!r}")
                return pack_u32(NFSERR_STALE)
            self.mounts.append(path)
            if self.refuse_mount or path not in self.exports:
                return pack_u32(MOUNT_EACCES)
            return pack_u32(0) + self._handle_for(self._node_id(self.exports[path]))
        if procedure == 3:
            path = self._utf16_name(args.opaque(1024))
            self.umounts.append(path or "<invalid>")
            return b""
        return None

    def _node_for(self, args: XdrReader) -> tuple[int, Tree | bytes] | None:
        handle = args.fixed_opaque(32)
        node_id = struct.unpack(">I", handle[:4])[0]
        node = self._nodes.get(node_id)
        return (node_id, node.content) if node else None

    def _nfs(self, procedure: int, args: XdrReader) -> bytes | None:
        if procedure not in (1, 4, 6):
            return None
        found = self._node_for(args)
        if found is None:
            return pack_u32(NFSERR_STALE)
        _, content = found
        if procedure == 1:
            return pack_u32(0) + self._attributes(content)
        if procedure == 4:
            raw = args.opaque(1024)
            name = self._utf16_name(raw)
            if name is None:
                self.violations.append(f"name not UTF-16LE: {raw!r}")
                return pack_u32(NFSERR_STALE)
            if isinstance(content, bytes) or name not in content:
                return pack_u32(NFSERR_NOENT)
            child = content[name]
            return pack_u32(0) + self._handle_for(self._node_id(child)) + self._attributes(child)
        offset, count, _total = args.u32(), args.u32(), args.u32()
        if self.drop_reads > 0:
            self.drop_reads -= 1
            self._drop.append((NFS, 1))  # Not answered and not counted.
            return pack_u32(NFSERR_STALE)
        if self.drop_reads_after is not None and self._read_count >= self.drop_reads_after:
            self._drop.append((NFS, 1))  # Not answered and not counted.
            return pack_u32(NFSERR_STALE)
        self.read_offsets.append(offset)
        self._read_count += 1
        if self.stale_every and self._read_count % self.stale_every == 0:
            return pack_u32(NFSERR_STALE)
        if not isinstance(content, bytes):
            return pack_u32(21)  # NFSERR_ISDIR
        data = content[offset : offset + count]
        return pack_u32(0) + self._attributes(content) + pack_opaque(data)


__all__ = ["AUTH_UNIX", "FakeNfsServer", "Tree"]
