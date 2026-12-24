#!/usr/bin/env python3
"""Pi5 Touch Home – kis WebSocket-kliens a Home Assistanthoz (RFC 6455, csak a Python
alapkönyvtára, GTK nélkül).

Egyetlen feladata van: szöveges JSON üzenetek küldése és fogadása asyncio alatt. A címet és a
kulcsot soha nem írja naplóba, és kivétel szövegébe sem teszi bele.
"""
import asyncio
import base64
import hashlib
import json
import os
import socket
import ssl
import struct
import threading
from urllib.parse import urlsplit

from ha_store import DEFAULT_PORT, normalize_address

GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
MAX_MESSAGE = 32 * 1024 * 1024      # ennél nagyobb üzenet nem jöhet egy háztartásból
CONNECT_TIMEOUT = 10

OP_CONT, OP_TEXT, OP_BIN, OP_CLOSE, OP_PING, OP_PONG = 0x0, 0x1, 0x2, 0x8, 0x9, 0xA


class WsError(Exception):
    """Kapcsolati hiba. `reason`: address | name | unreachable | tls | not_ha | refused | closed."""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def ws_target(address):
    """(gép, port, tls) a normalizált címből; hibás címnél WsError("address")."""
    addr = normalize_address(address)
    if addr is None:
        raise WsError("address")
    p = urlsplit(addr)
    tls = p.scheme == "https"
    return p.hostname, p.port or (443 if tls else DEFAULT_PORT), tls


def _mask(payload, key):
    """A maszkolás XOR-ja egész számként: nagy üzenetnél is gyors, bájtonkénti ciklus nélkül."""
    n = len(payload)
    if not n:
        return b""
    pad = (key * (n // 4 + 1))[:n]
    return (int.from_bytes(payload, "little") ^ int.from_bytes(pad, "little")).to_bytes(n, "little")


def encode_frame(opcode, payload, mask_key=None):
    """Egy teljes (FIN) keret; kliensnél maszkkal, kiszolgálónál (mask_key=None) anélkül."""
    n = len(payload)
    bit = 0x80 if mask_key is not None else 0
    if n < 126:
        head = struct.pack("!BB", 0x80 | opcode, bit | n)
    elif n < 65536:
        head = struct.pack("!BBH", 0x80 | opcode, bit | 126, n)
    else:
        head = struct.pack("!BBQ", 0x80 | opcode, bit | 127, n)
    if mask_key is None:
        return head + payload
    return head + mask_key + _mask(payload, mask_key)


async def read_frame(reader, limit=MAX_MESSAGE):
    """(utolsó-e, műveleti kód, tartalom) a következő keretből."""
    b0, b1 = await reader.readexactly(2)
    n = b1 & 0x7F
    if n == 126:
        n = struct.unpack("!H", await reader.readexactly(2))[0]
    elif n == 127:
        n = struct.unpack("!Q", await reader.readexactly(8))[0]
    if n > limit or b0 & 0x70:
        raise WsError("closed")
    key = await reader.readexactly(4) if b1 & 0x80 else None
    data = await reader.readexactly(n) if n else b""
    return bool(b0 & 0x80), b0 & 0x0F, _mask(data, key) if key else data


async def _resolve(host, port):
    """Névfeloldás saját háttérszálon: egy beragadt DNS-kérés sem a kapcsolatot, sem a
    program kilépését nem tartja fel (az asyncio saját szálait a kilépés megvárná)."""
    loop = asyncio.get_running_loop()
    fut = loop.create_future()

    def put(res, err):
        if not fut.done():
            if err is not None:
                fut.set_exception(err)
            else:
                fut.set_result(res)

    def run():
        res = err = None
        try:
            res = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except (OSError, UnicodeError):
            err = WsError("name")
        try:
            loop.call_soon_threadsafe(put, res, err)
        except RuntimeError:        # a kapcsolat közben lezárult
            pass
    threading.Thread(target=run, name="ha-dns", daemon=True).start()
    return await fut


async def _tcp(host, port):
    loop = asyncio.get_running_loop()
    for family, kind, proto, _name, addr in await _resolve(host, port):
        s = socket.socket(family, kind, proto)
        s.setblocking(False)
        try:
            await asyncio.wait_for(loop.sock_connect(s, addr), CONNECT_TIMEOUT / 2)
            s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            return s
        except OSError:
            s.close()
        except BaseException:
            s.close()
            raise
    raise WsError("unreachable")


class WebSocket:
    def __init__(self, reader, writer):
        self._r, self._w = reader, writer

    @classmethod
    async def connect(cls, address, timeout=CONNECT_TIMEOUT):
        """Kapcsolódás a /api/websocket címre; minden hiba WsError érthető okkal."""
        host, port, tls = ws_target(address)
        try:
            return await asyncio.wait_for(cls._connect(host, port, tls), timeout)
        except TimeoutError:
            raise WsError("unreachable") from None

    @classmethod
    async def _connect(cls, host, port, tls):
        sock = await _tcp(host, port)
        writer = None
        try:
            ctx = ssl.create_default_context() if tls else None
            reader, writer = await asyncio.open_connection(
                sock=sock, ssl=ctx, server_hostname=host if tls else None, limit=1024 * 1024)
            ws = cls(reader, writer)
            await ws._handshake(host, port)
            return ws
        except BaseException as e:
            if writer is not None:
                writer.transport.abort()
            else:
                sock.close()
            if isinstance(e, ssl.SSLError):
                raise WsError("tls") from None
            if isinstance(e, (OSError, asyncio.IncompleteReadError)):
                raise WsError("not_ha") from None
            raise

    async def _handshake(self, host, port):
        key = base64.b64encode(os.urandom(16)).decode()
        name = f"[{host}]" if ":" in host else host
        self._w.write((f"GET /api/websocket HTTP/1.1\r\nHost: {name}:{port}\r\n"
                       "Upgrade: websocket\r\nConnection: Upgrade\r\n"
                       f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
        await self._w.drain()
        try:
            head = await self._r.readuntil(b"\r\n\r\n")
        except asyncio.LimitOverrunError:
            raise WsError("not_ha") from None
        lines = head.decode("latin-1").split("\r\n")
        status = lines[0].split(" ")
        hdr = {k.strip().lower(): v.strip() for k, _s, v in (ln.partition(":") for ln in lines[1:])}
        code = status[1] if len(status) > 1 else ""
        if code == "403":               # a Home Assistant kitiltotta ezt a gépet
            raise WsError("refused")
        if code != "101" or hdr.get("sec-websocket-accept") != accept_key(key):
            raise WsError("not_ha")

    async def send_json(self, obj):
        data = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode()
        await self._send(OP_TEXT, data)

    async def _send(self, opcode, data):
        try:
            self._w.write(encode_frame(opcode, data, os.urandom(4)))
            await self._w.drain()
        except (OSError, RuntimeError):
            raise WsError("closed") from None

    async def recv_json(self):
        """A következő JSON üzenet; a WebSocket saját pingjeire közben válaszol."""
        parts, size = [], 0
        while True:
            try:
                fin, op, data = await read_frame(self._r)
            except (asyncio.IncompleteReadError, OSError):
                raise WsError("closed") from None
            if op == OP_PING:
                await self._send(OP_PONG, data)
            elif op == OP_CLOSE:
                raise WsError("closed")
            elif op in (OP_TEXT, OP_BIN, OP_CONT):
                parts.append(data)
                size += len(data)
                if size > MAX_MESSAGE:
                    raise WsError("closed")
                if fin:
                    try:
                        return json.loads(b"".join(parts))
                    except ValueError:
                        raise WsError("not_ha") from None

    def close(self):
        """Azonnali zárás: a túloldal a kapcsolat megszűnéséből tudja meg."""
        self._w.transport.abort()


def accept_key(key):
    """A kézfogás ellenőrző értéke (a szabvány SHA-1-et ír elő, nem titkosításra)."""
    digest = hashlib.sha1((key + GUID).encode(), usedforsecurity=False).digest()
    return base64.b64encode(digest).decode()
