"""PilotDesk – połączenie z serwerem pośredniczącym przez WebSocket (wss://), np. przez tunel Cloudflare.

WebSocket wygląda dla sieci jak zwykła strona HTTPS (port 443): działa z każdej sieci, a serwer może stać w domu
bez przekierowywania portów. `WSocket` udaje zwykłe gniazdo (sendall / recv / recv_into / settimeout / shutdown /
close), więc reszta programu – handshake i SecureChannel – działa na nim bez zmian.

Obiekt SSL nie może być używany jednocześnie przez wątek czytający i piszący, dlatego gniazdo jest
nieblokujące: krótkie wywołania SSL chroni blokada, a czekanie odbywa się poza nią (select).
"""
import base64
import hashlib
import os
import select
import socket
import ssl
import struct
import threading
import time
import urllib.parse

WS_GUID = b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
MAX_CHUNK = 64 * 1024
MAX_FRAME = 4 * 1024 * 1024
OP_CONT, OP_TEXT, OP_BIN, OP_CLOSE, OP_PING, OP_PONG = 0, 1, 2, 8, 9, 10


def is_ws(addr):
    return (addr or "").strip().lower().startswith(("wss://", "ws://"))


def xor_mask(data, mask):
    n = len(data)
    if not n:
        return b""
    m = (mask * (n // 4 + 1))[:n]
    return (int.from_bytes(data, "big") ^ int.from_bytes(m, "big")).to_bytes(n, "big")


def client_frame(op, payload):
    n = len(payload)
    if n < 126:
        head = struct.pack(">BB", 0x80 | op, 0x80 | n)
    elif n < 65536:
        head = struct.pack(">BBH", 0x80 | op, 0x80 | 126, n)
    else:
        head = struct.pack(">BBQ", 0x80 | op, 0x80 | 127, n)
    mask = os.urandom(4)
    return head + mask + xor_mask(payload, mask)


class WSocket:
    def __init__(self, sock, leftover=b"", timeout=None):
        self._s = sock
        self._s.setblocking(False)
        self._io = threading.Lock()     # pojedyncze wywołania na gnieździe / obiekcie SSL
        self._wlock = threading.Lock()  # cała ramka na raz
        self._timeout = timeout
        self._raw = bytearray(leftover)  # odebrane, jeszcze nierozłożone na ramki
        self._data = bytearray()         # dane dla programu
        self._pong = None
        self._closed = False
        self._eof = False

    # ------------------------------------------------ zgodność z gniazdem
    def settimeout(self, t):
        self._timeout = t

    def gettimeout(self):
        return self._timeout

    def setsockopt(self, *a):
        self._s.setsockopt(*a)

    def getpeername(self):
        return self._s.getpeername()

    def fileno(self):
        return self._s.fileno()

    # ------------------------------------------------ czekanie
    def _wait(self, write, deadline):
        while True:
            if self._closed:
                raise ConnectionError("Połączenie zostało zamknięte")
            left = 1.0 if deadline is None else min(1.0, deadline - time.monotonic())
            if left <= 0:
                raise socket.timeout("timed out")
            try:
                r, w, _ = select.select([] if write else [self._s], [self._s] if write else [], [], left)
            except (OSError, ValueError):
                raise ConnectionError("Połączenie zostało zamknięte") from None
            if r or w:
                return

    def _deadline(self):
        return None if self._timeout is None else time.monotonic() + self._timeout

    def _call(self, fn, want_write, deadline):
        while True:
            if self._closed:
                raise ConnectionError("Połączenie zostało zamknięte")
            write = want_write
            try:
                with self._io:
                    return fn()
            except ssl.SSLWantReadError:
                write = False
            except ssl.SSLWantWriteError:
                write = True
            except (BlockingIOError, InterruptedError):
                pass
            except (ssl.SSLEOFError, ssl.SSLZeroReturnError):
                return b"" if not want_write else self._gone()
            self._wait(write, deadline)

    @staticmethod
    def _gone():
        raise ConnectionError("Połączenie zostało zamknięte")

    # ------------------------------------------------ wysyłanie
    def _send_raw(self, data):
        view = memoryview(data)
        while view:
            n = self._call(lambda: self._s.send(view), True, self._deadline())
            view = view[n:]

    def _flush_pong(self):
        p, self._pong = self._pong, None
        if p is not None:
            self._send_raw(client_frame(OP_PONG, p))

    def sendall(self, data):
        view = memoryview(data)
        with self._wlock:
            self._flush_pong()
            for i in range(0, len(view), MAX_CHUNK):
                self._send_raw(client_frame(OP_BIN, bytes(view[i:i + MAX_CHUNK])))

    # ------------------------------------------------ odbieranie
    def _parse(self):
        """Rozkłada odebrane bajty na ramki. Zwraca True, gdy pojawiły się dane albo koniec."""
        raw = self._raw
        while len(raw) >= 2:
            op, n, pos = raw[0] & 0x0F, raw[1] & 0x7F, 2
            if raw[1] & 0x80:
                raise ConnectionError("Nieprawidłowa ramka z serwera")
            if n == 126:
                if len(raw) < 4:
                    break
                n, pos = struct.unpack(">H", raw[2:4])[0], 4
            elif n == 127:
                if len(raw) < 10:
                    break
                n, pos = struct.unpack(">Q", raw[2:10])[0], 10
            if n > MAX_FRAME:
                raise ConnectionError("Za duża ramka z serwera")
            if len(raw) < pos + n:
                break
            payload = bytes(raw[pos:pos + n])
            del raw[:pos + n]
            if op in (OP_CONT, OP_TEXT, OP_BIN):
                self._data += payload
            elif op == OP_CLOSE:
                self._eof = True
                break
            elif op == OP_PING:
                self._pong = payload
                # gdy inny wątek właśnie wysyła, odpowiedź pójdzie przed jego następną wiadomością
                if self._wlock.acquire(blocking=False):
                    try:
                        self._flush_pong()
                    finally:
                        self._wlock.release()
        return bool(self._data) or self._eof

    def _fill(self):
        if self._data or self._eof:
            return
        deadline = self._deadline()
        while not self._parse():
            chunk = self._call(lambda: self._s.recv(256 * 1024), False, deadline)
            if not chunk:
                self._eof = True
                return
            self._raw += chunk

    def recv(self, n):
        self._fill()
        out = bytes(self._data[:n])
        del self._data[:n]
        return out

    def recv_into(self, buf, n=0):
        n = n or len(buf)
        d = self.recv(n)
        buf[:len(d)] = d
        return len(d)

    # ------------------------------------------------ zamykanie
    def shutdown(self, how=socket.SHUT_RDWR):
        self._closed = True
        with self._io:
            try:
                # tylko warstwa TCP: SSLSocket.shutdown() porzuciłby obiekt SSL używany przez drugi wątek
                socket.socket.shutdown(self._s, how)
            except OSError:
                pass

    def close(self):
        if not self._closed:
            if self._wlock.acquire(blocking=False):
                try:
                    with self._io:
                        self._s.send(client_frame(OP_CLOSE, struct.pack(">H", 1000)))
                except (OSError, ValueError):
                    pass
                finally:
                    self._wlock.release()
            self._closed = True
        with self._io:
            try:
                self._s.close()
            except OSError:
                pass


# --------------------------------------------------------------------------- nawiązywanie połączenia

def _read_head(s):
    buf = bytearray()
    while b"\r\n\r\n" not in buf:
        d = s.recv(4096)
        if not d:
            raise ConnectionError("Serwer pośredniczący zamknął połączenie")
        buf += d
        if len(buf) > 65536:
            raise ConnectionError("Nieprawidłowa odpowiedź serwera pośredniczącego")
    head, rest = bytes(buf).split(b"\r\n\r\n", 1)
    return head.decode("latin-1"), rest


def _tcp(host, port, timeout, use_proxy):
    """Gniazdo TCP: przez proxy systemowe (jeśli jest) albo wprost, z zapasowym DNS."""
    import pd_net
    proxy = pd_net._proxy_for(host) if use_proxy else None
    if proxy:
        s = socket.create_connection(proxy, timeout)
        try:
            s.sendall(f"CONNECT {host}:{port} HTTP/1.1\r\nHost: {host}:{port}\r\n\r\n".encode("ascii"))
            head, _ = _read_head(s)
            if head.split(" ", 2)[1:2] != ["200"]:
                raise ConnectionError(f"Proxy odmówiło połączenia ({head.splitlines()[0][:80]})")
            return s
        except Exception:
            s.close()
            raise
    try:
        ips, _src = pd_net.resolve(host)
    except pd_net.NetError as e:
        raise ConnectionError(f"Nie można odnaleźć adresu {host} (DNS nie odpowiada)") from e
    last = None
    for ip in ips[:4]:
        try:
            return socket.create_connection((ip, port), timeout)
        except OSError as e:
            last = e
    raise last


def _status_error(code):
    if code in (502, 503, 504, 521, 522, 523, 530):
        return "Serwer pośredniczący jest wyłączony albo chwilowo niedostępny"
    if code in (403, 429):
        return "Serwer pośredniczący chwilowo ogranicza połączenia – spróbuj za kilka minut"
    return "Serwer pośredniczący odpowiedział nieprawidłowo"


def connect(url, timeout=15):
    """wss://adres[:port][/ścieżka] -> WSocket."""
    import pd_net
    u = urllib.parse.urlsplit(url.strip())
    secure = u.scheme.lower() == "wss"
    host = u.hostname
    if not host:
        raise ConnectionError("Nieprawidłowy adres serwera pośredniczącego")
    port = u.port or (443 if secure else 80)
    contexts = [pd_net.ssl_context(), pd_net._certifi_context()] if secure else [None]
    s = None
    for i, ctx in enumerate(contexts):
        s = _tcp(host, port, timeout, use_proxy=secure)
        s.settimeout(timeout)
        try:
            s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        except OSError:
            pass
        if ctx is None:
            break
        try:
            s = ctx.wrap_socket(s, server_hostname=host)
            break
        except ssl.SSLCertVerificationError:
            s.close()
            if i == len(contexts) - 1:
                raise ConnectionError("Certyfikat serwera pośredniczącego jest nieprawidłowy") from None
        except Exception:
            s.close()
            raise
    try:
        key = base64.b64encode(os.urandom(16))
        hosthdr = host if u.port is None else f"{host}:{port}"
        s.sendall((f"GET {u.path or '/'} HTTP/1.1\r\nHost: {hosthdr}\r\nUser-Agent: PilotDesk\r\n"
                   f"Upgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Version: 13\r\n"
                   f"Sec-WebSocket-Key: {key.decode()}\r\n\r\n").encode("ascii"))
        head, rest = _read_head(s)
        lines = head.split("\r\n")
        try:
            code = int(lines[0].split(" ")[1])
        except (IndexError, ValueError):
            code = 0
        if code != 101:
            raise ConnectionError(f"{_status_error(code)} (HTTP {code})")
        hdr = {k.strip().lower(): v.strip() for k, _, v in (x.partition(":") for x in lines[1:])}
        if hdr.get("sec-websocket-accept") != base64.b64encode(hashlib.sha1(key + WS_GUID).digest()).decode():
            raise ConnectionError("Nieprawidłowa odpowiedź serwera pośredniczącego")
        return WSocket(s, rest, timeout)
    except Exception:
        s.close()
        raise
