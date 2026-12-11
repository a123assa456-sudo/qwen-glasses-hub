"""Native Windows directory and file picker dialogs via tkinter."""

from __future__ import annotations

import os


def pick_directory(initial_dir: str = "") -> str:
    """Open a topmost native directory chooser dialog and return selected path or empty string."""
    try:
        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
        root.withdraw()
        try:
            root.attributes("-topmost", True)
        except Exception:
            pass
        init = initial_dir if initial_dir and os.path.isdir(initial_dir) else os.getcwd()
        selected = filedialog.askdirectory(initialdir=init, title="选择工作目录")
        root.destroy()
        return selected or ""
    except Exception:
        return ""


def pick_file(initial_dir: str = "") -> str:
    """Open a topmost native file chooser dialog and return selected path or empty string."""
    try:
        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
        root.withdraw()
        try:
            root.attributes("-topmost", True)
        except Exception:
            pass
        init = initial_dir if initial_dir and os.path.isdir(initial_dir) else os.getcwd()
        selected = filedialog.askopenfilename(
            initialdir=init,
            title="选择可执行文件",
            filetypes=[("可执行文件", "*.exe;*.cmd;*.bat"), ("所有文件", "*.*")],
        )
        root.destroy()
        return selected or ""
    except Exception:
        return ""
