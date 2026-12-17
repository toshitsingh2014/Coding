"""Tkinter UI: Host share / Viewer join. Session ID + password only."""

from __future__ import annotations

import threading
import tkinter as tk
from tkinter import ttk

from . import APP_NAME, __version__
from .client import close as viewer_close
from .client import join
from .errors import QuickConnectError
from .server import HostSession


class QuickConnectApp(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title(f"{APP_NAME} {__version__}")
        self.geometry("520x420")
        self.minsize(480, 380)
        self.host: HostSession | None = None
        self.viewer = None
        self._build()

    def _build(self) -> None:
        pad = {"padx": 16, "pady": 8}
        header = ttk.Label(
            self,
            text="Internet only — session ID and password. No LAN. No relay URL.",
            wraplength=480,
        )
        header.pack(**pad)

        notebook = ttk.Notebook(self)
        notebook.pack(fill="both", expand=True, padx=12, pady=8)

        share = ttk.Frame(notebook)
        join_tab = ttk.Frame(notebook)
        notebook.add(share, text="Share this computer")
        notebook.add(join_tab, text="Join a computer")

        self.host_status = tk.StringVar(value="Not sharing.")
        ttk.Label(share, textvariable=self.host_status, wraplength=460).pack(anchor="w", **pad)
        self.session_var = tk.StringVar(value="—")
        self.password_var = tk.StringVar(value="—")
        ttk.Label(share, text="Session ID").pack(anchor="w", padx=16)
        ttk.Entry(share, textvariable=self.session_var, font=("Consolas", 16), state="readonly").pack(
            fill="x", padx=16
        )
        ttk.Label(share, text="Password").pack(anchor="w", padx=16, pady=(8, 0))
        ttk.Entry(share, textvariable=self.password_var, font=("Consolas", 16), state="readonly").pack(
            fill="x", padx=16
        )
        btns = ttk.Frame(share)
        btns.pack(fill="x", **pad)
        ttk.Button(btns, text="Share over the internet", command=self._start_host).pack(side="left")
        ttk.Button(btns, text="Stop sharing", command=self._stop_host).pack(side="left", padx=8)

        self.join_session = tk.StringVar()
        self.join_password = tk.StringVar()
        self.join_status = tk.StringVar(value="Enter the host’s session ID and password.")
        ttk.Label(join_tab, text="Session ID").pack(anchor="w", padx=16, pady=(12, 0))
        ttk.Entry(join_tab, textvariable=self.join_session, font=("Consolas", 16)).pack(fill="x", padx=16)
        ttk.Label(join_tab, text="Password").pack(anchor="w", padx=16, pady=(8, 0))
        ttk.Entry(join_tab, textvariable=self.join_password, font=("Consolas", 16)).pack(fill="x", padx=16)
        ttk.Label(join_tab, textvariable=self.join_status, wraplength=460).pack(anchor="w", **pad)
        jbtns = ttk.Frame(join_tab)
        jbtns.pack(fill="x", **pad)
        ttk.Button(jbtns, text="Connect", command=self._start_join).pack(side="left")
        ttk.Button(jbtns, text="Disconnect", command=self._stop_join).pack(side="left", padx=8)

        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def _start_host(self) -> None:
        if self.host and self.host.alive:
            return
        self.host_status.set("Starting…")
        threading.Thread(target=self._host_thread, daemon=True).start()

    def _host_thread(self) -> None:
        session = HostSession(status=lambda m: self.after(0, self.host_status.set, m))
        self.host = session
        try:
            session.start()
        except Exception as exc:
            self.after(0, self.host_status.set, str(exc))
            return
        self.after(0, self.session_var.set, session.creds.session_id)
        self.after(0, self.password_var.set, session.creds.password)

    def _stop_host(self) -> None:
        if self.host:
            self.host.stop()
            self.host = None
        self.host_status.set("Not sharing.")
        self.session_var.set("—")
        self.password_var.set("—")

    def _start_join(self) -> None:
        self.join_status.set("Looking up the host’s public internet address…")
        threading.Thread(target=self._join_thread, daemon=True).start()

    def _join_thread(self) -> None:
        try:
            session = join(self.join_session.get(), self.join_password.get())
        except QuickConnectError as exc:
            self.after(0, self.join_status.set, exc.message)
            return
        except Exception as exc:
            self.after(0, self.join_status.set, f"Cannot reach that computer over the internet ({exc}).")
            return
        self.viewer = session
        self.after(
            0,
            self.join_status.set,
            f"Connected over the internet to {session.hostname}.",
        )

    def _stop_join(self) -> None:
        if self.viewer:
            viewer_close(self.viewer)
            self.viewer = None
        self.join_status.set("Disconnected.")

    def _on_close(self) -> None:
        try:
            self._stop_join()
            self._stop_host()
        finally:
            self.destroy()


def main() -> None:
    try:
        app = QuickConnectApp()
    except tk.TclError as exc:
        raise SystemExit(
            f"{APP_NAME} needs a display for the window. Use: python -m quick_connect host|join\n{exc}"
        ) from exc
    app.mainloop()
