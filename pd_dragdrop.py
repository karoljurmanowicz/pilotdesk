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


def _shell_data_object(paths):
    """IDataObject powłoki dla plików z jednego folderu (CF_HDROP, nazwy, identyfikatory – jak z Eksploratora)."""
    import pythoncom
    from win32com.shell import shell
    parent = os.path.dirname(os.path.abspath(paths[0]))
    desktop = shell.SHGetDesktopFolder()
    pidl = desktop.ParseDisplayName(0, None, parent)[1]
    folder = desktop.BindToObject(pidl, None, shell.IID_IShellFolder)
    children = [folder.ParseDisplayName(0, None, os.path.basename(os.path.abspath(p)))[1] for p in paths]
    res = folder.GetUIObjectOf(0, children, pythoncom.IID_IDataObject, 0)
    return res[1] if isinstance(res, tuple) else res


class _DropSource:
    """Źródło przeciągania sterowane programowo: „puszcza” plik, gdy cel pod kursorem go przyjmuje."""
    _com_interfaces_ = None  # ustawiane przy tworzeniu (pythoncom importowany leniwie)
    _public_methods_ = ["QueryContinueDrag", "GiveFeedback"]

    def __init__(self, timeout=4.0):
        self.t0 = time.time()
        self.timeout = timeout
        self.accepted = False
        self.feedback = 0
        self.last_effect = None

    def QueryContinueDrag(self, escape, keystate):
        if self.accepted:
            return DRAGDROP_S_DROP
        if escape or time.time() - self.t0 > self.timeout:
            return DRAGDROP_S_CANCEL
        return 0

    def GiveFeedback(self, effect):
        self.feedback += 1
        self.last_effect = effect
        if effect & DROPEFFECT_COPY:
            self.accepted = True
        return DRAGDROP_S_USEDEFAULTCURSORS


def _nudge(x, y, stop):
    """OLE szuka celu przy ruchu myszy – lekko ruszamy kursorem w miejscu upuszczenia."""
    import pd_winutil as W
    i = 0
    while not stop.is_set() and i < 60:
        W.mouse_move(x + (1 if i % 2 else 0), y)
        i += 1
        time.sleep(0.05)


def drop_at(paths, x, y, timeout=4.0):
    """Upuszcza pliki w punkcie (x, y) ekranu (piksele fizyczne). Zwraca (ok, opis). Blokuje do ~timeout s."""
    if sys.platform != "win32":
        return False, "tylko Windows"
    paths = [os.path.abspath(p) for p in paths if os.path.exists(p)]
    if not paths:
        return False, "brak plików"
    result = {}

    def run():
        import pythoncom
        from win32com.server.util import wrap
        pythoncom.OleInitialize()
        stop = threading.Event()
        try:
            import pd_winutil as W
            W.mouse_move(x, y)
            data = _shell_data_object(paths)
            src_obj = _DropSource(timeout)
            src_obj._com_interfaces_ = [pythoncom.IID_IDropSource]
            src = wrap(src_obj, pythoncom.IID_IDropSource)
            threading.Thread(target=_nudge, args=(x, y, stop), daemon=True).start()
            effect = pythoncom.DoDragDrop(data, src, DROPEFFECT_COPY)
            result["effect"] = effect
            result["accepted"] = src_obj.accepted
            result["feedback"] = src_obj.feedback
        except Exception as e:
            result["error"] = repr(e)
        finally:
            stop.set()
            try:
                pythoncom.OleUninitialize()
            except Exception:
                pass

    t = threading.Thread(target=run, name="ole-drop", daemon=True)
    t.start()
    t.join(timeout + 6)
    _log(f"{len(paths)} plik(ów) w ({x}, {y}): {result}")
    if result.get("error"):
        return False, result["error"]
    ok = bool(result.get("accepted")) and bool(result.get("effect", 0) & DROPEFFECT_COPY)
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
