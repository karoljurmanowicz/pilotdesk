"""Szybka diagnoza upuszczania (bez PilotDesk.exe): okno-cel + drop_at w zwykłym Pythonie."""
import os
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pd_dragdrop  # noqa: E402

tmp = tempfile.mkdtemp()
out = os.path.join(tmp, "cel.json")
tgt = subprocess.Popen([sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "ci_drop_target.py"), out])
time.sleep(5)
fp = os.path.join(tmp, "diag.png")
with open(fp, "wb") as f:
    f.write(b"x" * 1000)
t0 = time.time()
r = pd_dragdrop.drop_at([fp], 300, 250)
print("drop_at:", r, round(time.time() - t0, 1), "s")
print("szczegóły:", pd_dragdrop.LAST)
time.sleep(2)
print("cel dostał:", open(out, encoding="utf-8").read() if os.path.exists(out) else "NIC")
tgt.kill()
try:
    import pd_log
    print(open(pd_log.log_path(), encoding="utf-8", errors="replace").read()[-3000:])
except Exception as e:
    print(e)
