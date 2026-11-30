"""Okno-„program” przyjmujące upuszczane pliki (OLE, jak prawdziwe programy). Zapisuje, co dostało."""
import json
import os
import sys
import tkinter as tk

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pd_files  # noqa: E402

out = sys.argv[1]
root = tk.Tk()
root.title("Cel upuszczania")
root.geometry("400x300+100+100")
root.attributes("-topmost", True)
f = tk.Frame(root, bg="#8899CC", width=400, height=300)
f.pack(fill="both", expand=True)
pd_files.preload(root)


def got(paths, x, y):
    with open(out, "w", encoding="utf-8") as fh:
        json.dump({"paths": paths, "x": x, "y": y}, fh)


print("cel gotowy:", pd_files.enable_file_drop(f, got), pd_files.TKDND_ERROR, flush=True)
root.after(120000, root.destroy)
root.mainloop()
