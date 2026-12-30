#!/usr/bin/env python3
"""PilotDesk – serwer pośredniczący (relay).

Uruchom go na dowolnym serwerze z publicznym IP (VPS za kilka zł/mies., Raspberry Pi z
przekierowanym portem itp.). Komputery rejestrują się na nim swoim ID, a przeglądarka łączy się
po ID – bez przekierowywania portów u Ciebie w domu/pracy i bez żadnych limitów.

Serwer tylko przekazuje bajty: cała sesja jest szyfrowana end-to-end hasłem komputera,
więc serwer nie widzi ekranu, plików ani schowka.

Wymaga wyłącznie Pythona 3.8+ (bez dodatkowych bibliotek):
    python3 pd_relay.py --port 47900 --key MOJ_TAJNY_KLUCZ

Ten sam port przyjmuje zwykłe połączenia TCP oraz WebSocket (wss://), np. z tunelu Cloudflare – wtedy serwer
może stać w domu bez przekierowywania portów. Z opcją --public połączenia WebSocket nie wymagają klucza
(serwer wbudowany w program, dla wszystkich); zwykłe TCP nadal wymaga klucza. Obowiązują limity na adres IP.
"""
import argparse
import asyncio
import base64
import hashlib
import hmac
import ipaddress
import json
import os
import secrets
import struct
import time

ID_DB_DEFAULT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "relay_ids.json")


def log(msg):
    print(time.strftime("%Y-%m-%d %H:%M:%S"), msg, flush=True)


WS_GUID = b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
WS_PING = 30            # s – Cloudflare zamyka połączenia bez ruchu po 100 s
MAX_FRAME = 1024 * 1024
MAX_SESSIONS = 40       # jednoczesne sesje na całym serwerze
MAX_SESSIONS_IP = 8     # …i z jednego adresu
MAX_HOSTS = 5000        # komputery online
MAX_HOSTS_IP = 50
MAX_NEW_IDS_IP = 20     # nowe ID z jednego adresu na godzinę


def xor_mask(data, mask):
    n = len(data)
    if not n:
        return b""
    m = (mask * (n // 4 + 1))[:n]
    return (int.from_bytes(data, "big") ^ int.from_bytes(m, "big")).to_bytes(n, "big")


class WSWriter:
    """Zapis ramek WebSocket z interfejsem StreamWriter."""

    def __init__(self, writer):
        self.w = writer
        self.closed = False

    def frame(self, op, data):
        n = len(data)
        if n < 126:
            head = struct.pack(">BB", 0x80 | op, n)
        elif n < 65536:
            head = struct.pack(">BBH", 0x80 | op, 126, n)
        else:
            head = struct.pack(">BBQ", 0x80 | op, 127, n)
        self.w.write(head + data)

    def write(self, data):
        if data:
            self.frame(2, data)

    async def drain(self):
        await self.w.drain()

    def close(self):
        if not self.closed:
            self.closed = True
            try:
                self.frame(8, struct.pack(">H", 1000))
            except Exception:
                pass
        self.w.close()


class WSReader:
    """Odczyt ramek WebSocket z interfejsem StreamReader (readline / read)."""

    def __init__(self, reader, writer):
        self.r = reader
        self.w = writer
        self.buf = bytearray()
        self.eof = False

    async def _fill(self):
        """Dokłada dane z następnej ramki; False = koniec połączenia."""
        while not self.eof:
            try:
                b0, b1 = await self.r.readexactly(2)
                op, n = b0 & 0x0F, b1 & 0x7F
                if n == 126:
                    n = struct.unpack(">H", await self.r.readexactly(2))[0]
                elif n == 127:
                    n = struct.unpack(">Q", await self.r.readexactly(8))[0]
                if n > MAX_FRAME or not b1 & 0x80:
                    break
                mask = await self.r.readexactly(4)
                data = xor_mask(await self.r.readexactly(n), mask)
            except (asyncio.IncompleteReadError, OSError):
                break
            if op == 8:
                break
            if op == 9:
                self.w.frame(10, data)
            elif op in (0, 1, 2) and data:
                self.buf += data
                return True
        self.eof = True
        return False

    async def readline(self, limit=65536):
        while b"\n" not in self.buf:
            if len(self.buf) > limit:
                raise ValueError("za długa linia")
            if not await self._fill():
                break
        n = self.buf.find(b"\n") + 1 or len(self.buf)
        out = bytes(self.buf[:n])
        del self.buf[:n]
        return out

    async def read(self, n):
        if not self.buf:
            await self._fill()
        out = bytes(self.buf[:n])
        del self.buf[:n]
        return out


async def ws_keepalive(ws):
    while not ws.closed:
        await asyncio.sleep(WS_PING)
        try:
            ws.frame(9, b"")
            await ws.drain()
        except Exception:
            return


def client_ip(peer_ip, headers):
    """Prawdziwy adres klienta. Nagłówkowi z tunelu wierzymy tylko, gdy połączenie przyszło z sieci lokalnej."""
    try:
        if ipaddress.ip_address(peer_ip).is_private:
            return str(ipaddress.ip_address(headers.get("cf-connecting-ip", "").strip()))
    except ValueError:
        pass
    return peer_ip


class Relay:
    def __init__(self, key, db_path, public=False):
        self.key = key or ""
        self.public = public
        self.sessions = {}   # ip -> liczba trwających sesji
        self.host_ips = {}   # ip -> liczba komputerów online
        self.new_ids = {}    # ip -> [czasy]
        self.db_path = db_path
        self.hosts = {}      # id -> (writer, lock)
        self.pending = {}    # session -> (host_id, future)
        self.rate = {}       # ip -> [czasy]
        try:
            with open(db_path, "r", encoding="utf-8") as f:
                self.db = json.load(f)
        except Exception:
            self.db = {}

    def save_db(self):
        tmp = self.db_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.db, f)
        os.replace(tmp, self.db_path)

    def rate_ok(self, ip, limit=60):
        now = time.time()
        lst = [t for t in self.rate.get(ip, []) if now - t < 60]
        lst.append(now)
        self.rate[ip] = lst
        if len(self.rate) > 10000:
            self.rate.clear()
        return len(lst) <= limit

    @staticmethod
    async def reply(writer, obj):
        writer.write((json.dumps(obj) + "\n").encode())
        await writer.drain()

    async def handle(self, reader, writer):
        peer = writer.get_extra_info("peername")
        ip = peer[0] if peer else "?"
        try:  # małe pakiety (ruch myszy, klawisze) bez opóźnienia Nagle'a
            import socket
            writer.get_extra_info("socket").setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except Exception:
            pass
        keep_open = False
        pinger = None
        try:
            # tunel łączy się zawsze z tego samego adresu lokalnego – limit liczymy wtedy wg nagłówka (niżej)
            if not self.rate_ok(ip, 60 if not self.public else 6000):
                return
            line = await asyncio.wait_for(reader.readline(), 15)
            ws = False
            if line.startswith(b"GET "):
                up = await asyncio.wait_for(self.upgrade(reader, writer, ip), 15)
                if up is None:
                    return
                reader, writer, ip = up
                ws = True
                pinger = asyncio.create_task(ws_keepalive(writer))
                if not self.rate_ok(ip):
                    return
                line = await asyncio.wait_for(reader.readline(), 15)
            msg = json.loads(line or b"{}")
            if not (ws and self.public) and self.key and not hmac.compare_digest(str(msg.get("key", "")), self.key):
                await self.reply(writer, {"ok": False, "error": "zły klucz serwera (relay_key)"})
                return
            op = msg.get("op")
            if op == "register":
                await self.on_register(msg, reader, writer, ip)
            elif op == "connect":
                await self.on_connect(msg, reader, writer, ip)
            elif op == "accept":
                keep_open = await self.on_accept(msg, reader, writer)
        except Exception:
            pass
        finally:
            if pinger:
                pinger.cancel()
            if not keep_open:
                try:
                    writer.close()
                except Exception:
                    pass

    @staticmethod
    async def upgrade(reader, writer, ip):
        """Uzgadnianie WebSocket. Zwraca (czytnik, zapis, prawdziwy adres) albo None (zwykła przeglądarka)."""
        headers = {}
        for _ in range(100):
            line = (await reader.readline()).decode("latin-1").strip()
            if not line:
                break
            k, _, v = line.partition(":")
            headers[k.strip().lower()] = v.strip()
        key = headers.get("sec-websocket-key", "")
        if headers.get("upgrade", "").lower() != "websocket" or not key:
            body = "PilotDesk – serwer pośredniczący działa.\n".encode()
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: text/plain; charset=utf-8\r\nCache-Control: no-store\r\n"
                         b"Connection: close\r\nContent-Length: " + str(len(body)).encode() + b"\r\n\r\n" + body)
            await writer.drain()
            return None
        accept = base64.b64encode(hashlib.sha1(key.encode() + WS_GUID).digest())
        writer.write(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                     b"Sec-WebSocket-Accept: " + accept + b"\r\n\r\n")
        await writer.drain()
        ws = WSWriter(writer)
        return WSReader(reader, ws), ws, client_ip(ip, headers)

    def new_id_ok(self, ip):
        now = time.time()
        lst = [t for t in self.new_ids.get(ip, []) if now - t < 3600]
        if len(lst) >= MAX_NEW_IDS_IP:
            return False
        if len(self.new_ids) > 10000:
            self.new_ids.clear()
        self.new_ids[ip] = lst + [now]
        return True

    @staticmethod
    def count(table, ip, delta):
        n = table.get(ip, 0) + delta
        if n > 0:
            table[ip] = n
        else:
            table.pop(ip, None)

    def check_secret(self, hid, secret):
        h = hashlib.sha256(secret.encode()).hexdigest()
        stored = self.db.get(hid)
        return stored is not None and hmac.compare_digest(stored, h)

    async def on_register(self, msg, reader, writer, ip):
        hid = str(msg.get("id", ""))
        secret = str(msg.get("secret", ""))
        if not (hid.isdigit() and 6 <= len(hid) <= 12 and len(secret) >= 16):
            await self.reply(writer, {"ok": False, "error": "nieprawidłowe ID"})
            return
        if self.public and (len(self.hosts) >= MAX_HOSTS or self.host_ips.get(ip, 0) >= MAX_HOSTS_IP):
            await self.reply(writer, {"ok": False, "error": "serwer jest przeciążony"})
            return
        if hid not in self.db:
            if self.public and not self.new_id_ok(ip):
                await self.reply(writer, {"ok": False, "error": "za dużo nowych komputerów z tego adresu"})
                return
            self.db[hid] = hashlib.sha256(secret.encode()).hexdigest()
            self.save_db()
        elif not self.check_secret(hid, secret):
            await self.reply(writer, {"ok": False, "error": "to ID należy do innego komputera"})
            return
        old = self.hosts.get(hid)
        if old:
            try:
                old[0].close()
            except Exception:
                pass
        lock = asyncio.Lock()
        self.hosts[hid] = (writer, lock)
        self.count(self.host_ips, ip, 1)
        log(f"Komputer {hid} online ({ip})")
        try:
            await self.reply(writer, {"ok": True})
            while True:
                line = await asyncio.wait_for(reader.readline(), 120)
                if not line:
                    break
                m = json.loads(line)
                if m.get("op") == "ping":
                    async with lock:
                        await self.reply(writer, {"op": "pong"})
        except Exception:
            pass
        finally:
            self.count(self.host_ips, ip, -1)
            if self.hosts.get(hid, (None,))[0] is writer:
                del self.hosts[hid]
                log(f"Komputer {hid} offline")

    async def on_connect(self, msg, reader, writer, ip):
        hid = str(msg.get("id", ""))
        entry = self.hosts.get(hid)
        if not entry:
            await self.reply(writer, {"ok": False, "error": "komputer o tym ID jest offline"})
            return
        if self.public and (sum(self.sessions.values()) >= MAX_SESSIONS or
                            self.sessions.get(ip, 0) >= MAX_SESSIONS_IP):
            await self.reply(writer, {"ok": False, "error": "serwer jest przeciążony – spróbuj za chwilę"})
            return
        self.count(self.sessions, ip, 1)
        try:
            await self.run_session(hid, entry, reader, writer, ip)
        finally:
            self.count(self.sessions, ip, -1)

    async def run_session(self, hid, entry, reader, writer, ip):
        hwriter_ctl, lock = entry
        sid = secrets.token_hex(16)
        fut = asyncio.get_running_loop().create_future()
        self.pending[sid] = (hid, fut)
        try:
            async with lock:
                await self.reply(hwriter_ctl, {"op": "incoming", "session": sid})
            hreader, hwriter, done = await asyncio.wait_for(fut, 20)
        except Exception:
            await self.reply(writer, {"ok": False, "error": "komputer nie odpowiada"})
            return
        finally:
            self.pending.pop(sid, None)
        log(f"Sesja do {hid} od {ip}")
        try:
            await self.reply(writer, {"ok": True})
            await self.pipe(reader, writer, hreader, hwriter)
        finally:
            done.set()
            log(f"Koniec sesji do {hid}")

    async def on_accept(self, msg, reader, writer):
        sid = str(msg.get("session", ""))
        p = self.pending.get(sid)
        if not p or p[1].done() or p[0] != str(msg.get("id")) or \
                not self.check_secret(p[0], str(msg.get("secret", ""))):
            await self.reply(writer, {"ok": False, "error": "nieznana sesja"})
            return False
        await self.reply(writer, {"ok": True})
        done = asyncio.Event()
        p[1].set_result((reader, writer, done))
        await done.wait()
        return True  # połączenie zamyka pipe()

    @staticmethod
    async def pipe(r1, w1, r2, w2):
        async def cp(r, w):
            try:
                while True:
                    d = await r.read(256 * 1024)
                    if not d:
                        break
                    w.write(d)
                    await w.drain()
            except Exception:
                pass
            finally:
                try:
                    w.close()
                except Exception:
                    pass
        await asyncio.gather(cp(r1, w2), cp(r2, w1))


async def main():
    ap = argparse.ArgumentParser(description="PilotDesk – serwer pośredniczący")
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=47900)
    ap.add_argument("--key", default=os.environ.get("PILOTDESK_RELAY_KEY", ""),
                    help="klucz dostępu do serwera (zalecany; ten sam wpisz w programie)")
    ap.add_argument("--db", default=ID_DB_DEFAULT, help="plik z zarejestrowanymi ID")
    ap.add_argument("--public", action="store_true", default=os.environ.get("PILOTDESK_RELAY_PUBLIC") == "1",
                    help="połączenia WebSocket (z tunelu) bez klucza – serwer dla wszystkich użytkowników programu")
    a = ap.parse_args()
    if a.public and not a.key:
        ap.error("--public wymaga też --key (dla zwykłych połączeń TCP)")
    relay = Relay(a.key, a.db, a.public)
    server = await asyncio.start_server(relay.handle, a.host, a.port)
    log(f"Serwer pośredniczący PilotDesk działa na {a.host}:{a.port}"
        + (" (z kluczem)" if a.key else " (BEZ klucza – każdy może go używać)")
        + (", publiczny przez WebSocket" if a.public else ""))
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
