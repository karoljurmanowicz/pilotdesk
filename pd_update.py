"""PilotDesk – automatyczne aktualizacje.

Źródło aktualizacji (Ustawienia):
  * „właściciel/repozytorium” na GitHubie – brana jest ostatnia wersja z zakładki Releases
    (plik PilotDesk.exe + opcjonalnie PilotDesk.exe.sha256 – tworzy je dołączony workflow),
  * albo adres URL pliku JSON: {"version": "3.1", "url": "https://.../PilotDesk.exe", "sha256": "..."}.
"""
import hashlib
import json
import os
import re
import tempfile

UA = {"User-Agent": "PilotDesk-updater", "Accept": "application/vnd.github+json"}


def parse_version(v):
    nums = re.findall(r"\d+", str(v))
    return tuple(int(n) for n in nums[:4]) or (0,)


def newer(a, b):
    return parse_version(a) > parse_version(b)


def _get(url, timeout=20):
    import pd_net
    return pd_net.get_bytes(url, timeout)


def check(source):
    """Zwraca {"version", "url", "sha256"} albo None."""
    source = (source or "").strip()
    if not source:
        return None
    local = _local_path(source)
    if local:  # plik JSON na dysku / udziale sieciowym / pendrivie
        with open(local, "r", encoding="utf-8") as f:
            d = json.load(f)
        url = str(d["url"])
        if not _local_path(url) and "://" not in url:  # ścieżka względna – obok pliku JSON
            url = os.path.join(os.path.dirname(local), url)
        return {"version": str(d["version"]), "url": url, "sha256": d.get("sha256", ""),
                "notes": d.get("notes", ""), "size": int(d.get("size", 0))}
    if "://" in source:
        d = json.loads(_get(source))
        return {"version": str(d["version"]), "url": d["url"], "sha256": d.get("sha256", ""),
                "notes": d.get("notes", ""), "size": int(d.get("size", 0))}
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", source):
        raise ValueError("Źródło aktualizacji: wpisz „właściciel/repozytorium” albo adres URL.")
    rel = json.loads(_get(f"https://api.github.com/repos/{source}/releases/latest"))
    assets = {a["name"]: a["browser_download_url"] for a in rel.get("assets", [])}
    sizes = {a["name"]: a.get("size", 0) for a in rel.get("assets", [])}
    if "PilotDesk.exe" not in assets:
        return None
    sha = ""
    if "PilotDesk.exe.sha256" in assets:
        try:
            sha = _get(assets["PilotDesk.exe.sha256"]).decode().split()[0].strip().lower()
        except Exception:
            sha = ""
    return {"version": rel.get("tag_name", "0").lstrip("vV"), "url": assets["PilotDesk.exe"], "sha256": sha,
            "notes": clean_notes(rel.get("body") or ""), "size": sizes.get("PilotDesk.exe", 0),
            "date": (rel.get("published_at") or "")[:10]}


def clean_notes(text):
    """Opis wydania bez technicznych dopisków."""
    out = [ln for ln in text.replace("\r", "").splitlines()
           if not ln.startswith(("Co-Authored-By", "Claude-Session"))]
    return "\n".join(out).strip()


def _local_path(s):
    """Ścieżka lokalna (C:\\…, \\\\serwer\\…, file:///…) albo None."""
    s = str(s or "").strip()
    if s.lower().startswith("file:"):
        from urllib.parse import unquote, urlparse
        p = unquote(urlparse(s).path)
        if re.match(r"^/[A-Za-z]:", p):
            p = p[1:]
        return p
    if re.match(r"^[A-Za-z]:[\\/]", s) or s.startswith("\\\\") or (s.startswith("/") and os.path.exists(s)):
        return s
    return None


class _LocalResp:
    def __init__(self, path):
        self.f = open(path, "rb")
        self.size = os.path.getsize(path)
        self._pd_conn = self

    def getheader(self, name):
        return str(self.size) if name.lower() == "content-length" else None

    def read(self, n=-1):
        return self.f.read(n)

    def close(self):
        self.f.close()


def download(info, dest=None, progress=None):
    dest = dest or os.path.join(tempfile.gettempdir(), f"PilotDesk-{parse_version(info['version'])}.exe")
    h = hashlib.sha256()
    tmp = dest + ".part"
    import pd_net
    local = _local_path(info["url"])
    r = _LocalResp(local) if local else pd_net.open_url(info["url"], timeout=60)
    try:
        with open(tmp, "wb") as f:
            total = int(r.getheader("Content-Length") or 0)
            got = 0
            while True:
                chunk = r.read(256 * 1024)
                if not chunk:
                    break
                f.write(chunk)
                h.update(chunk)
                got += len(chunk)
                if progress:
                    progress(got, total)
    finally:
        r._pd_conn.close()
    if info.get("sha256") and h.hexdigest().lower() != info["sha256"].lower():
        os.remove(tmp)
        raise ValueError("Suma kontrolna pobranego pliku się nie zgadza – aktualizacja przerwana.")
    if os.path.exists(dest):
        os.remove(dest)
    os.replace(tmp, dest)
    return dest
