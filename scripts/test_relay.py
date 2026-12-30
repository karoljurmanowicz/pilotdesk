"""Test serwera pośredniczącego i WebSocketu (Linux i Windows, bez okna i bez internetu).

    python scripts/test_relay.py
Sprawdza: TCP z kluczem, WebSocket (ws:// i wss://) bez klucza, pełny handshake + duże dane w obie strony naraz,
pingi, zamykanie z innego wątku, limity i zwykłą stronę HTTP.
"""
import asyncio
import datetime
import ipaddress
import os
import socket
import ssl
import sys
import tempfile
import threading
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
TMP = tempfile.mkdtemp()
os.environ["PILOTDESK_CONFIG"] = os.path.join(TMP, "cfg.json")

import pd_common as C  # noqa: E402
import pd_net  # noqa: E402
import pd_relay  # noqa: E402
import pd_wsock  # noqa: E402
from pd_diag import check_relay  # noqa: E402

pd_relay.WS_PING = 0.2
KEY = "klucz-testowy"


def make_cert():
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID
    k = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    now = datetime.datetime(2020, 1, 1)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(k.public_key())
            .serial_number(1).not_valid_before(now).not_valid_after(now + datetime.timedelta(days=9000))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost"),
                                                        x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), False)
            .sign(k, hashes.SHA256()))
    p = os.path.join(TMP, "cert.pem")
    with open(p, "wb") as f:
        f.write(cert.public_bytes(serialization.Encoding.PEM))
        f.write(k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                serialization.NoEncryption()))
    return p


def start_relay(pem):
    ports, ready = {}, threading.Event()
    relay = pd_relay.Relay(KEY, os.path.join(TMP, "ids.json"), public=True)

    async def run():
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(pem)
        a = await asyncio.start_server(relay.handle, "127.0.0.1", 0)
        b = await asyncio.start_server(relay.handle, "127.0.0.1", 0, ssl=ctx)
        ports["tcp"], ports["tls"] = (s.sockets[0].getsockname()[1] for s in (a, b))
        ready.set()
        await asyncio.Event().wait()

    threading.Thread(target=lambda: asyncio.run(run()), daemon=True).start()
    assert ready.wait(10)
    return relay, ports


def session(relay, addr, key, hid):
    """Prawdziwy HostService zarejestrowany na serwerze + przeglądarka: handshake i dane w obie strony."""
    from pd_host import HostService
    cfg = {"host_id": hid, "id_secret": "s" * 32, "relay": addr, "relay_key": key, "direct_enabled": False}
    C.set_host_password(cfg, "haslo1234")
    logs = []
    svc = HostService(cfg, log=logs.append) if "log" in HostService.__init__.__code__.co_varnames else HostService(cfg)
    got = {}
    done = threading.Event()

    def handle(sock, peer):  # zamiast nagrywania ekranu: echo ramek + równoczesna wysyłka
        ch, _c, _m = C.host_handshake(sock, cfg, {"name": "test"})[:3]
        ch.send_json({"type": "ok"})

        def pump():
            for i in range(60):
                ch.send(C.M_VIDEO, bytes([i]) * 200_000)
        t = threading.Thread(target=pump)
        t.start()
        try:
            n = 0
            while n < 60:
                _t, p = ch.recv()
                assert p == bytes([n]) * 150_000
                n += 1
            got["host"] = n
            t.join()
            ch.recv()  # czeka na rozłączenie
        except ConnectionError:
            got["closed"] = True
        finally:
            done.set()
    svc.handle_conn = handle
    svc.start()
    for _ in range(100):
        if hid in relay.hosts:
            break
        time.sleep(0.1)
    assert hid in relay.hosts, svc.relay_status
    time.sleep(0.6)  # kilka pingów w trakcie bezczynności
    assert svc.relay_status.startswith("połączony"), svc.relay_status

    s = C.relay_connect_viewer(addr, key, hid)
    ch = C.viewer_handshake(s, lambda salt: C.derive_password_key("haslo1234", salt), {"client": "t"})[0]
    s.settimeout(20)

    def pump():
        for i in range(60):
            ch.send(C.M_FILE, bytes([i]) * 150_000)
    t = threading.Thread(target=pump)
    t0 = time.time()
    t.start()
    n = 0
    while n < 60:
        mt, p = ch.recv()
        if mt == C.M_VIDEO:
            assert p == bytes([n]) * 200_000
            n += 1
    t.join()
    print(f"   21 MB w obie strony: {time.time() - t0:.2f} s")
    # zamknięcie z innego wątku musi przerwać czekający odczyt
    threading.Timer(0.5, ch.close).start()
    t0 = time.time()
    try:
        s.settimeout(None)
        ch.recv()
        raise AssertionError("odczyt powinien się przerwać")
    except (OSError, C.ProtocolError):
        assert time.time() - t0 < 5
    assert done.wait(10) and got == {"host": 60, "closed": True}, got
    svc.stop()
    return addr


def main():
    pem = make_cert()
    relay, ports = start_relay(pem)
    ctx = ssl.create_default_context(cafile=pem)
    pd_net._ctx = ctx
    pd_net._proxy_for = lambda host: None

    print("1. TCP z kluczem")
    session(relay, f"127.0.0.1:{ports['tcp']}", KEY, "111111111")
    print("2. WebSocket bez klucza")
    session(relay, f"ws://127.0.0.1:{ports['tcp']}", "", "222222222")
    print("3. WebSocket + TLS bez klucza")
    session(relay, f"wss://localhost:{ports['tls']}", "", "333333333")

    print("4. TCP bez klucza – odmowa")
    try:
        C.relay_connect_viewer(f"127.0.0.1:{ports['tcp']}", "", "111111111")
        raise AssertionError("powinna być odmowa")
    except ConnectionError as e:
        assert "klucz" in str(e), e

    print("5. Strona HTTP i diagnoza")
    body = urllib.request.build_opener(urllib.request.ProxyHandler({})).open(
        f"http://127.0.0.1:{ports['tcp']}/", timeout=5).read().decode()
    assert "PilotDesk" in body
    assert "offline" in check_relay(f"ws://127.0.0.1:{ports['tcp']}", "", "999999999")[0][1]

    print("6. Zły certyfikat i brak serwera")
    pd_net._ctx = ssl.create_default_context()
    try:
        pd_wsock.connect(f"wss://localhost:{ports['tls']}", 5)
        raise AssertionError("powinien odrzucić certyfikat")
    except ConnectionError as e:
        assert "Certyfikat" in str(e), e
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    free = s.getsockname()[1]
    s.close()
    assert "nie odpowiada" in check_relay(f"ws://127.0.0.1:{free}", "", "999999999")[0][1]

    print("7. Limity i adres klienta zza tunelu")
    r = pd_relay.Relay(KEY, os.path.join(TMP, "x.json"), public=True)
    assert [r.new_id_ok("1.1.1.1") for _ in range(21)] == [True] * 20 + [False]
    assert r.new_id_ok("2.2.2.2")
    h = {"cf-connecting-ip": "5.6.7.8"}
    assert pd_relay.client_ip("172.18.0.3", h) == "5.6.7.8"
    assert pd_relay.client_ip("8.8.8.8", h) == "8.8.8.8"  # z internetu nagłówek może być podrobiony
    assert pd_relay.client_ip("172.18.0.3", {}) == "172.18.0.3"
    assert not relay.sessions, relay.sessions

    print("8. Ustawienia: wbudowany / własny / wyłączony")
    C.DEFAULT_RELAY = "wss://wbudowany"
    assert C.relay_settings({"relay": "", "relay_key": "x"}) == ("wss://wbudowany", "")
    assert C.relay_settings({"relay": "a:1", "relay_key": "x"}) == ("a:1", "x")
    assert C.relay_settings({"relay": "wyłączony"}) == ("", "")
    print("WSZYSTKO OK")


if __name__ == "__main__":
    main()
