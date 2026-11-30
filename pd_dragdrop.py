"""PilotDesk – upuszczanie plików w konkretnym miejscu ekranu (Windows, OLE drag & drop).

Plik przeciągnięty z komputera A na okno sesji trafia na komputer B do folderu tymczasowego, a potem jest
„upuszczany” w tym samym punkcie ekranu B tak, jakby użytkownik przeciągnął go myszą z Eksploratora:
na pulpit → kopia na pulpicie, na okno folderu → kopia w folderze, na program (Photoshop, przeglądarka…) →
program dostaje plik.

Jak: obiekt danych powłoki Windows (ten sam, którego używa Eksplorator) + DoDragDrop z własnym źródłem
przeciągania, które „puszcza przycisk”, gdy tylko cel pod kursorem zgłosi, że przyjmuje pliki. Musi działać
w procesie zalogowanego użytkownika (w trybie usługi robi to okno PilotDesk, nie agent SYSTEM).
"""
import os
import sys
import threading
import time

DROPEFFECT_NONE, DROPEFFECT_COPY = 0, 1
DRAGDROP_S_DROP, DRAGDROP_S_CANCEL, DRAGDROP_S_USEDEFAULTCURSORS = 0x00040100, 0x00040101, 0x00040102


def _log(msg):
    try:
        import pd_log
        pd_log.info("Upuszczanie: %s", msg)
    except Exception:
        pass


# --------------------------------------------------------------------------- COM przez ctypes
# Własna, minimalna implementacja (bez pywin32): pywin32 nie przekazywał wyniku QueryContinueDrag (DROP/CANCEL),
# więc przeciąganie nigdy się nie kończyło.

def _api():
    import ctypes
    from ctypes import wintypes
    c = {"ctypes": ctypes, "wt": wintypes}
    HRESULT = ctypes.c_long

    class GUID(ctypes.Structure):
        _fields_ = [("Data1", ctypes.c_ulong), ("Data2", ctypes.c_ushort), ("Data3", ctypes.c_ushort),
                    ("Data4", ctypes.c_ubyte * 8)]

    def guid(s):
        import uuid
        g = GUID()
        ctypes.memmove(ctypes.byref(g), uuid.UUID(s).bytes_le, 16)
        return g

    QI = ctypes.WINFUNCTYPE(HRESULT, ctypes.c_void_p, ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p))
    REF = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)
    QCD = ctypes.WINFUNCTYPE(HRESULT, ctypes.c_void_p, wintypes.BOOL, wintypes.DWORD)
    GFB = ctypes.WINFUNCTYPE(HRESULT, ctypes.c_void_p, wintypes.DWORD)

    class VTBL(ctypes.Structure):
        _fields_ = [("QueryInterface", QI), ("AddRef", REF), ("Release", REF), ("QueryContinueDrag", QCD),
                    ("GiveFeedback", GFB)]

    class OBJ(ctypes.Structure):
        _fields_ = [("lpVtbl", ctypes.POINTER(VTBL))]

    ole32 = ctypes.WinDLL("ole32")
    shell32 = ctypes.WinDLL("shell32")
    ole32.OleInitialize.argtypes = [ctypes.c_void_p]
    ole32.DoDragDrop.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    ole32.DoDragDrop.restype = HRESULT
    ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
    shell32.SHParseDisplayName.argtypes = [wintypes.LPCWSTR, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p),
                                           wintypes.ULONG, ctypes.POINTER(wintypes.ULONG)]
    shell32.SHParseDisplayName.restype = HRESULT
    shell32.ILFindLastID.argtypes = [ctypes.c_void_p]
    shell32.ILFindLastID.restype = ctypes.c_void_p
    shell32.SHCreateDataObject.argtypes = [ctypes.c_void_p, wintypes.UINT, ctypes.POINTER(ctypes.c_void_p),
                                           ctypes.c_void_p, ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p)]
    shell32.SHCreateDataObject.restype = HRESULT
    c.update(HRESULT=HRESULT, GUID=GUID, guid=guid, QI=QI, REF=REF, QCD=QCD, GFB=GFB, VTBL=VTBL, OBJ=OBJ,
             ole32=ole32, shell32=shell32)
    return c


def _release(c, ptr):
    """IUnknown::Release na surowym wskaźniku COM."""
    ctypes = c["ctypes"]
    if not ptr:
        return
    vtbl = ctypes.cast(ptr, ctypes.POINTER(ctypes.c_void_p))[0]
    rel = ctypes.cast(ctypes.cast(vtbl, ctypes.POINTER(ctypes.c_void_p))[2], c["REF"])
    rel(ptr)


def _shell_data_object(c, paths):
    """IDataObject powłoki (jak z Eksploratora) dla plików z jednego folderu. Zwraca (wskaźnik, pidl-e do zwolnienia)."""
    ctypes = c["ctypes"]
    sh = c["shell32"]
    pidls = []
    parent = ctypes.c_void_p()
    hr = sh.SHParseDisplayName(os.path.dirname(paths[0]), None, ctypes.byref(parent), 0, None)
    if hr != 0:
        raise OSError(f"SHParseDisplayName(folder) 0x{hr & 0xFFFFFFFF:08X}")
    pidls.append(parent)
    children = []
    for p in paths:
        full = ctypes.c_void_p()
        hr = sh.SHParseDisplayName(p, None, ctypes.byref(full), 0, None)
        if hr != 0:
            raise OSError(f"SHParseDisplayName 0x{hr & 0xFFFFFFFF:08X}")
        pidls.append(full)
        children.append(sh.ILFindLastID(full))
    arr = (ctypes.c_void_p * len(children))(*children)
    pdo = ctypes.c_void_p()
    iid = c["guid"]("0000010e-0000-0000-C000-000000000046")  # IID_IDataObject
    hr = sh.SHCreateDataObject(parent, len(children), arr, None, ctypes.byref(iid), ctypes.byref(pdo))
    if hr != 0 or not pdo:
        raise OSError(f"SHCreateDataObject 0x{hr & 0xFFFFFFFF:08X}")
    return pdo, pidls


class _DropSource:
    """IDropSource sterowany programowo: „puszcza” plik, gdy cel pod kursorem zgłosi, że go przyjmuje."""

    def __init__(self, c, timeout):
        self.c = c
        self.t0 = time.time()
        self.timeout = timeout
        self.accepted = False
        self.feedback = 0
        self.calls = 0
        ctypes = c["ctypes"]
        unk = c["guid"]("00000000-0000-0000-C000-000000000046")
        ids = c["guid"]("00000121-0000-0000-C000-000000000046")  # IID_IDropSource

        def qi(this, riid, ppv):
            r = bytes(ctypes.string_at(ctypes.addressof(riid.contents), 16))
            if r in (bytes(ctypes.string_at(ctypes.addressof(unk), 16)),
                     bytes(ctypes.string_at(ctypes.addressof(ids), 16))):
                ppv[0] = this
                return 0
            ppv[0] = None
            return -2147467262  # E_NOINTERFACE

        def qcd(this, escape, keystate):
            self.calls += 1
            if self.accepted:
                return DRAGDROP_S_DROP
            if escape or time.time() - self.t0 > self.timeout:
                return DRAGDROP_S_CANCEL
            return 0

        def gfb(this, effect):
            self.feedback += 1
            if effect & DROPEFFECT_COPY:
                self.accepted = True
            return DRAGDROP_S_USEDEFAULTCURSORS

        self._cb = (c["QI"](qi), c["REF"](lambda this: 1), c["REF"](lambda this: 1), c["QCD"](qcd), c["GFB"](gfb))
        self.vtbl = c["VTBL"](*self._cb)
        self.obj = c["OBJ"](ctypes.pointer(self.vtbl))

    def ptr(self):
        return self.c["ctypes"].addressof(self.obj)


def _nudge(x, y, stop):
    """OLE szuka celu przy ruchu myszy – ruszamy kursorem o 1 piksel w miejscu upuszczenia, aż przeciąganie się
    skończy (każdy ruch to też okazja do zapytania źródła, czy puścić)."""
    import pd_winutil as W
    i = 0
    while not stop.is_set() and i < 300:
        W.mouse_move(x + (1 if i % 2 else 0), y)
        i += 1
        time.sleep(0.04)


def drop_at(paths, x, y, timeout=4.0):
    """Upuszcza pliki w punkcie (x, y) ekranu (piksele fizyczne). Zwraca (ok, opis). Blokuje do ~timeout s."""
    if sys.platform != "win32":
        return False, "tylko Windows"
    paths = [os.path.abspath(p) for p in paths if os.path.exists(p)]
    if not paths:
        return False, "brak plików"
    result = {"phase": "start"}
    live = {}

    def run():
        c = _api()
        wt = c["wt"]
        ctypes = c["ctypes"]
        result["ole_init"] = c["ole32"].OleInitialize(None) & 0xFFFFFFFF
        stop = threading.Event()
        pdo, pidls = None, []
        try:
            import pd_winutil as W
            W.mouse_move(x, y)
            result["phase"] = "dane"
            pdo, pidls = _shell_data_object(c, paths)
            src = _DropSource(c, timeout)
            live["src"] = src
            threading.Thread(target=_nudge, args=(x, y, stop), daemon=True).start()
            eff = wt.DWORD(0)
            result["phase"] = "DoDragDrop"
            hr = c["ole32"].DoDragDrop(pdo, src.ptr(), DROPEFFECT_COPY, ctypes.byref(eff))
            result["phase"] = "koniec"
            result.update(hr=hr & 0xFFFFFFFF, effect=int(eff.value), accepted=src.accepted,
                          feedback=src.feedback, calls=src.calls)
        except Exception as e:
            result["error"] = repr(e)
        finally:
            stop.set()
            try:
                _release(c, pdo)
                for p in pidls:
                    c["ole32"].CoTaskMemFree(p)
            except Exception:
                pass
            try:
                c["ole32"].OleUninitialize()
            except Exception:
                pass

    t = threading.Thread(target=run, name="ole-drop", daemon=True)
    t.start()
    t.join(timeout + 3)
    if t.is_alive():
        # awaryjnie: Esc kończy przeciąganie (OLE pyta wtedy źródło z fEscapePressed=TRUE)
        try:
            import ctypes
            u = ctypes.WinDLL("user32")
            u.keybd_event(0x1B, 0, 0, 0)
            u.keybd_event(0x1B, 0, 2, 0)
        except Exception:
            pass
        t.join(4)
    if t.is_alive() or result.get("phase") != "koniec":
        src = live.get("src")
        stack = ""
        try:
            import traceback
            fr = sys._current_frames().get(t.ident)
            stack = "".join(traceback.format_stack(fr)[-3:]) if fr else ""
        except Exception:
            pass
        result.setdefault("error", "przeciąganie nie zakończyło się na czas")
        result["diag"] = {"calls": src.calls if src else None, "feedback": src.feedback if src else None,
                          "accepted": src.accepted if src else None, "stack": stack[-600:]}
    _log(f"{len(paths)} plik(ów) w ({x}, {y}): {result}")
    if result.get("error"):
        return False, result["error"]
    ok = result.get("hr") == DRAGDROP_S_DROP and bool(result.get("effect", 0) & DROPEFFECT_COPY)
    return ok, ("" if ok else "to miejsce nie przyjmuje plików")


def save_to_desktop(paths):
    """Gdy upuszczenie się nie uda: kopia na pulpit użytkownika. Zwraca ścieżki kopii."""
    import shutil
    from pd_common import known_folder, unique_path
    desk = known_folder("desktop")
    out = []
    for p in paths:
        dst = unique_path(os.path.join(desk, os.path.basename(p.rstrip("\\/"))))
        if os.path.isdir(p):
            shutil.copytree(p, dst)
        else:
            shutil.copy2(p, dst)
        out.append(dst)
    return out
