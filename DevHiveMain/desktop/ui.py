"""Lightweight always-on-top Floating Icon + Rectangle GUI for DevHive Desktop (pure Python tkinter)."""
from __future__ import annotations

import ctypes
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Any
from . import git_ops
from .client import DesktopApiClient, load_desktop_state, save_desktop_state
from .controller import DesktopController, MIN_THOUGHT_CHARS

DARK_BG = "#0B0E14"
DARK_SURFACE = "#141923"
COBALT = "#1447E6"
AMBER = "#D97706"
PAPER = "#FFFFFF"
MUTED_BG = "#F4F6FA"
BORDER = "#DCE2EE"
INK = "#0A0C12"
MUTED_INK = "#525E75"
SUCCESS = "#15803D"
DANGER = "#B91C1C"


def _enable_hidpi() -> None:
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass


class DevHiveDesktopApp:
    """Floating icon pill that expands into a compact rectangle Git + CCTB workstation."""

    PILL_SIZE = 62
    RECT_W = 430
    RECT_H = 620

    def __init__(self, root: tk.Tk | None = None, *, api_client: DesktopApiClient | None = None) -> None:
        _enable_hidpi()
        self.root = root or tk.Tk()
        self.state = load_desktop_state()
        self.api = api_client or DesktopApiClient(
            self.state.get("base_url") or "http://127.0.0.1:8000",
            token=self.state.get("token") or "",
        )
        self.ctrl = DesktopController(self.api)
        self.projects: list[dict[str, Any]] = []
        self.repos: list[dict[str, Any]] = []
        self.expanded = False
        self.active_tab = "git"
        self._drag_origin = (0, 0, 0, 0, False)

        self._setup_root()
        self._build_pill()
        self._build_drawer()
        self._apply_geometry()

        if self.api.token:
            self._run_bg(self._bootstrap_session, on_done=self._on_bootstrapped)

    def _setup_root(self) -> None:
        self.root.title("DevHive Companion")
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.configure(bg=DARK_BG)

    def _apply_geometry(self) -> None:
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        x = self.state.get("pos_x")
        y = self.state.get("pos_y")
        if x is None or y is None:
            x = max(24, sw - self.PILL_SIZE - 28)
            y = max(48, sh - self.PILL_SIZE - 90)
        if self.expanded:
            rx = min(max(12, int(x) - self.RECT_W + self.PILL_SIZE), max(12, sw - self.RECT_W - 12))
            ry = min(max(12, int(y) - self.RECT_H + self.PILL_SIZE), max(12, sh - self.RECT_H - 48))
            self.root.geometry(f"{self.RECT_W}x{self.RECT_H}+{rx}+{ry}")
        else:
            px = min(max(12, int(x)), max(12, sw - self.PILL_SIZE - 12))
            py = min(max(12, int(y)), max(12, sh - self.PILL_SIZE - 48))
            self.root.geometry(f"{self.PILL_SIZE}x{self.PILL_SIZE}+{px}+{py}")

    # ---- Drag & Toggle Mechanics -------------------------------------------------
    def _on_press(self, event: tk.Event) -> None:
        self._drag_origin = (event.x_root, event.y_root, self.root.winfo_x(), self.root.winfo_y(), False)

    def _on_drag(self, event: tk.Event) -> None:
        x0, y0, wx, wy, moved = self._drag_origin
        dx, dy = event.x_root - x0, event.y_root - y0
        if abs(dx) > 4 or abs(dy) > 4:
            moved = True
        self._drag_origin = (x0, y0, wx, wy, moved)
        if moved:
            self.root.geometry(f"+{wx + dx}+{wy + dy}")

    def _on_release(self, _event: tk.Event, *, toggle_on_click: bool = False) -> None:
        _, _, _, _, moved = self._drag_origin
        if moved:
            self.state["pos_x"] = self.root.winfo_x()
            self.state["pos_y"] = self.root.winfo_y()
            save_desktop_state(self.state)
        elif toggle_on_click:
            self.toggle_expanded()

    def toggle_expanded(self, force: bool | None = None) -> None:
        target = (not self.expanded) if force is None else force
        if target == self.expanded:
            return
        self.expanded = target
        if self.expanded:
            self.pill_frame.pack_forget()
            self.drawer_frame.pack(fill="both", expand=True)
        else:
            self.drawer_frame.pack_forget()
            self.pill_frame.pack(fill="both", expand=True)
        self._apply_geometry()

    # ---- Floating Icon Pill ------------------------------------------------------
    def _build_pill(self) -> None:
        self.pill_frame = tk.Frame(self.root, bg=DARK_BG, width=self.PILL_SIZE, height=self.PILL_SIZE)
        self.pill_canvas = tk.Canvas(
            self.pill_frame, width=self.PILL_SIZE, height=self.PILL_SIZE,
            bg=DARK_BG, highlightthickness=2, highlightbackground=COBALT, cursor="hand2",
        )
        self.pill_canvas.pack(fill="both", expand=True)
        self._draw_pill_icon()
        self.pill_canvas.bind("<ButtonPress-1>", self._on_press)
        self.pill_canvas.bind("<B1-Motion>", self._on_drag)
        self.pill_canvas.bind("<ButtonRelease-1>", lambda e: self._on_release(e, toggle_on_click=True))
        self.pill_frame.pack(fill="both", expand=True)

    def _draw_pill_icon(self) -> None:
        c = self.pill_canvas
        c.delete("all")
        snap = self.ctrl.snapshot
        ring = AMBER if snap.cctb_required else COBALT
        c.configure(highlightbackground=ring)
        # Circuit-tree emblem lines matching DevHive BrandMark
        c.create_line(26, 44, 36, 44, fill="#FFFFFF", width=2)
        c.create_line(31, 44, 31, 20, fill="#FFFFFF", width=2)
        c.create_line(31, 34, 19, 25, fill="#FFFFFF", width=1.6)
        c.create_line(31, 34, 43, 25, fill="#FFFFFF", width=1.6)
        c.create_line(31, 28, 22, 16, fill="#FFFFFF", width=1.6)
        c.create_line(31, 28, 40, 16, fill="#FFFFFF", width=1.6)
        c.create_oval(23, 20, 39, 36, fill=DARK_SURFACE, outline="#FFFFFF", width=1.6)
        c.create_oval(29, 10, 33, 14, fill=ring, outline="#FFFFFF", width=1)
        c.create_oval(16, 22, 21, 27, fill=ring, outline="#FFFFFF", width=1)
        c.create_oval(41, 22, 46, 27, fill=ring, outline="#FFFFFF", width=1)
        # Push badge bottom-right
        badge = f"{snap.dev_pushes}/{snap.dev_push_threshold}"
        c.create_rectangle(32, 44, 59, 59, fill=ring, outline="")
        c.create_text(45, 51, text=badge, fill="#FFFFFF", font=("Segoe UI", 8, "bold"))

    # ---- Expanded Rectangle Workstation -----------------------------------------
    def _build_drawer(self) -> None:
        self.drawer_frame = tk.Frame(self.root, bg=PAPER, highlightthickness=1, highlightbackground=DARK_BG)

        # Header (draggable)
        self.header = tk.Frame(self.drawer_frame, bg=DARK_BG, height=44)
        self.header.pack(fill="x")
        self.header.bind("<ButtonPress-1>", self._on_press)
        self.header.bind("<B1-Motion>", self._on_drag)
        self.header.bind("<ButtonRelease-1>", lambda e: self._on_release(e, toggle_on_click=False))

        title = tk.Label(self.header, text="DevHive Mini", fg="#FFFFFF", bg=DARK_BG, font=("Segoe UI", 10, "bold"))
        title.pack(side="left", padx=12, pady=10)
        title.bind("<ButtonPress-1>", self._on_press)
        title.bind("<B1-Motion>", self._on_drag)

        self.badge_lbl = tk.Label(
            self.header, text="Dev 0/3 · Repo 0/5", fg="#C7D7FE", bg=DARK_SURFACE,
            font=("Segoe UI", 8, "bold"), padx=8, pady=3,
        )
        self.badge_lbl.pack(side="left", padx=4)

        close_btn = tk.Button(
            self.header, text="×", command=self.root.destroy, fg="#CBD5E1", bg=DARK_BG,
            activebackground="#1E2534", activeforeground="#FFFFFF", bd=0, font=("Segoe UI", 12), width=3, cursor="hand2",
        )
        close_btn.pack(side="right", padx=(0, 4))
        min_btn = tk.Button(
            self.header, text="Hide", command=lambda: self.toggle_expanded(False), fg="#FFFFFF", bg=COBALT,
            activebackground="#1D4ED8", activeforeground="#FFFFFF", bd=0, font=("Segoe UI", 8, "bold"), padx=8, pady=2, cursor="hand2",
        )
        min_btn.pack(side="right", padx=4, pady=8)

        # Body host (either auth view or workspace tabs)
        self.body_host = tk.Frame(self.drawer_frame, bg=PAPER)
        self.body_host.pack(fill="both", expand=True)
        self._build_auth_view()
        self._build_main_view()

        if self.api.token:
            self.main_view.pack(fill="both", expand=True)
        else:
            self.auth_view.pack(fill="both", expand=True)

    def _build_auth_view(self) -> None:
        self.auth_view = tk.Frame(self.body_host, bg=PAPER, padx=22, pady=24)
        tk.Label(self.auth_view, text="Sign in to DevHive", fg=INK, bg=PAPER, font=("Segoe UI", 14, "bold")).pack(anchor="w")
        tk.Label(
            self.auth_view, text="Connect your floating Git + CCTB widget to track pushes automatically.",
            fg=MUTED_INK, bg=PAPER, font=("Segoe UI", 9), wraplength=370, justify="left",
        ).pack(anchor="w", pady=(4, 16))

        self.url_var = tk.StringVar(value=self.state.get("base_url") or "http://127.0.0.1:8000")
        self.email_var = tk.StringVar()
        self.pass_var = tk.StringVar()

        for label, var, show in (
            ("DevHive Server / Gateway URL", self.url_var, ""),
            ("Email address", self.email_var, ""),
            ("Password", self.pass_var, "*"),
        ):
            tk.Label(self.auth_view, text=label, fg=INK, bg=PAPER, font=("Segoe UI", 9, "bold")).pack(anchor="w", pady=(8, 2))
            tk.Entry(self.auth_view, textvariable=var, show=show, font=("Segoe UI", 10), bg=MUTED_BG, relief="solid", bd=1).pack(
                fill="x", ipady=5
            )

        self.auth_err = tk.Label(self.auth_view, text="", fg=DANGER, bg=PAPER, font=("Segoe UI", 9), wraplength=370)
        self.auth_err.pack(anchor="w", pady=(8, 4))
        tk.Button(
            self.auth_view, text="Connect Widget", command=self._submit_login, bg=COBALT, fg="#FFFFFF",
            bd=0, font=("Segoe UI", 10, "bold"), pady=8, cursor="hand2",
        ).pack(fill="x", pady=(8, 0))

    def _build_main_view(self) -> None:
        self.main_view = tk.Frame(self.body_host, bg=PAPER)

        # Context selectors
        ctx = tk.Frame(self.main_view, bg=MUTED_BG, padx=12, pady=8)
        ctx.pack(fill="x")

        top_row = tk.Frame(ctx, bg=MUTED_BG)
        top_row.pack(fill="x", pady=(0, 4))
        self.repo_var = tk.StringVar()
        self.repo_combo = ttk.Combobox(top_row, textvariable=self.repo_var, state="readonly", width=32)
        self.repo_combo.pack(side="left", fill="x", expand=True)
        self.repo_combo.bind("<<ComboboxSelected>>", lambda _e: self._on_repo_selected())
        tk.Button(top_row, text="↻", command=self._refresh_async, bg=PAPER, fg=INK, bd=1, relief="solid", padx=8, cursor="hand2").pack(
            side="left", padx=(6, 0)
        )

        dir_row = tk.Frame(ctx, bg=MUTED_BG)
        dir_row.pack(fill="x")
        self.dir_var = tk.StringVar(value=self.state.get("repo_dir") or str(Path.cwd()))
        tk.Entry(dir_row, textvariable=self.dir_var, font=("Consolas", 8), bg=PAPER, relief="solid", bd=1).pack(
            side="left", fill="x", expand=True, ipady=2
        )
        tk.Button(dir_row, text="Folder…", command=self._pick_folder, bg=PAPER, fg=INK, bd=1, relief="solid", font=("Segoe UI", 8), padx=6).pack(
            side="left", padx=(6, 0)
        )

        # Tab bar
        tabs = tk.Frame(self.main_view, bg=PAPER, padx=12, pady=6)
        tabs.pack(fill="x")
        self.git_tab_btn = tk.Button(
            tabs, text="Git Actions", command=lambda: self._switch_tab("git"),
            bg=COBALT, fg="#FFFFFF", bd=0, font=("Segoe UI", 9, "bold"), padx=14, pady=5, cursor="hand2",
        )
        self.git_tab_btn.pack(side="left", padx=(0, 6))
        self.cctb_tab_btn = tk.Button(
            tabs, text="CCTB Form (3 Fields)", command=lambda: self._switch_tab("cctb"),
            bg=MUTED_BG, fg=INK, bd=0, font=("Segoe UI", 9, "bold"), padx=14, pady=5, cursor="hand2",
        )
        self.cctb_tab_btn.pack(side="left")

        self.tab_host = tk.Frame(self.main_view, bg=PAPER)
        self.tab_host.pack(fill="both", expand=True)
        self._build_git_tab()
        self._build_cctb_tab()
        self.git_tab.pack(fill="both", expand=True)

    def _build_git_tab(self) -> None:
        self.git_tab = tk.Frame(self.tab_host, bg=PAPER, padx=12, pady=4)
        self.git_branch_lbl = tk.Label(self.git_tab, text="Branch: main", fg=INK, bg=PAPER, font=("Segoe UI", 9, "bold"))
        self.git_branch_lbl.pack(anchor="w")

        self.files_list = tk.Listbox(self.git_tab, height=7, font=("Consolas", 8), bg=MUTED_BG, selectmode="extended", bd=1, relief="solid")
        self.files_list.pack(fill="x", pady=(4, 6))

        stage_row = tk.Frame(self.git_tab, bg=PAPER)
        stage_row.pack(fill="x", pady=(0, 8))
        for text, cmd in (
            ("Stage All", self._stage_all),
            ("Unstage", self._unstage_all),
            ("Pull", self._pull),
            ("Push ↗", self._push),
        ):
            bg = COBALT if "Push" in text else MUTED_BG
            fg = "#FFFFFF" if "Push" in text else INK
            tk.Button(stage_row, text=text, command=cmd, bg=bg, fg=fg, bd=0, font=("Segoe UI", 8, "bold"), padx=10, pady=5, cursor="hand2").pack(
                side="left", padx=(0, 6)
            )

        tk.Label(self.git_tab, text="Commit message", fg=INK, bg=PAPER, font=("Segoe UI", 9, "bold")).pack(anchor="w")
        msg_row = tk.Frame(self.git_tab, bg=PAPER)
        msg_row.pack(fill="x", pady=(2, 8))
        self.commit_var = tk.StringVar()
        tk.Entry(msg_row, textvariable=self.commit_var, font=("Segoe UI", 9), bg=MUTED_BG, relief="solid", bd=1).pack(
            side="left", fill="x", expand=True, ipady=4
        )
        tk.Button(msg_row, text="Commit", command=self._commit, bg=DARK_BG, fg="#FFFFFF", bd=0, font=("Segoe UI", 8, "bold"), padx=10, pady=5, cursor="hand2").pack(
            side="left", padx=(6, 0)
        )

        tk.Label(self.git_tab, text="Git & Cadence Log", fg=MUTED_INK, bg=PAPER, font=("Segoe UI", 8, "bold")).pack(anchor="w")
        self.log_box = tk.Text(self.git_tab, height=8, font=("Consolas", 8), bg=DARK_BG, fg="#E2E8F0", state="disabled", wrap="word")
        self.log_box.pack(fill="both", expand=True, pady=(2, 8))

    def _build_cctb_tab(self) -> None:
        self.cctb_tab = tk.Frame(self.tab_host, bg=PAPER, padx=12, pady=4)
        self.cctb_banner = tk.Label(
            self.cctb_tab, text="Ready to capture CCTB from recent Git pushes.",
            fg=COBALT, bg="#EEF2FF", font=("Segoe UI", 8, "bold"), padx=8, pady=5, wraplength=390, justify="left",
        )
        self.cctb_banner.pack(fill="x", pady=(0, 8))

        # Field 1: Mandatory Code & File Changes
        tk.Label(self.cctb_tab, text="1. Code & File Changes * (Mandatory — auto-tracked via Git)", fg=INK, bg=PAPER, font=("Segoe UI", 8, "bold")).pack(anchor="w")
        self.cctb_files_box = tk.Text(self.cctb_tab, height=4, font=("Consolas", 8), bg=MUTED_BG, fg=INK, bd=1, relief="solid")
        self.cctb_files_box.pack(fill="x", pady=(2, 6))

        # Field 2: Mandatory Thoughts
        tk.Label(self.cctb_tab, text="2. Thoughts — Why this code was written * (Mandatory)", fg=INK, bg=PAPER, font=("Segoe UI", 8, "bold")).pack(anchor="w")
        self.cctb_thought_box = tk.Text(self.cctb_tab, height=5, font=("Segoe UI", 9), bg=PAPER, fg=INK, bd=1, relief="solid", wrap="word")
        self.cctb_thought_box.pack(fill="x", pady=(2, 6))

        # Field 3: Business Effect (Default pre-filled)
        tk.Label(self.cctb_tab, text="3. Business Effect (Before → After — default prefilled)", fg=INK, bg=PAPER, font=("Segoe UI", 8, "bold")).pack(anchor="w")
        self.biz_before_var = tk.StringVar()
        self.biz_after_var = tk.StringVar()
        tk.Label(self.cctb_tab, text="Before:", fg=MUTED_INK, bg=PAPER, font=("Segoe UI", 8)).pack(anchor="w")
        tk.Entry(self.cctb_tab, textvariable=self.biz_before_var, font=("Segoe UI", 8), bg=MUTED_BG, bd=1, relief="solid").pack(fill="x", ipady=2)
        tk.Label(self.cctb_tab, text="After:", fg=MUTED_INK, bg=PAPER, font=("Segoe UI", 8)).pack(anchor="w", pady=(3, 0))
        tk.Entry(self.cctb_tab, textvariable=self.biz_after_var, font=("Segoe UI", 8), bg=MUTED_BG, bd=1, relief="solid").pack(fill="x", ipady=2)

        self.cctb_err = tk.Label(self.cctb_tab, text="", fg=DANGER, bg=PAPER, font=("Segoe UI", 8), wraplength=390)
        self.cctb_err.pack(anchor="w", pady=(6, 2))
        tk.Button(
            self.cctb_tab, text="Submit CCTB & Reset Push Counter", command=self._submit_cctb,
            bg=COBALT, fg="#FFFFFF", bd=0, font=("Segoe UI", 9, "bold"), pady=7, cursor="hand2",
        ).pack(fill="x", pady=(4, 8))

    def _switch_tab(self, tab: str) -> None:
        self.active_tab = tab
        if tab == "git":
            self.cctb_tab.pack_forget()
            self.git_tab.pack(fill="both", expand=True)
            self.git_tab_btn.configure(bg=COBALT, fg="#FFFFFF")
            self.cctb_tab_btn.configure(bg=MUTED_BG, fg=INK)
        else:
            self.git_tab.pack_forget()
            self.cctb_tab.pack(fill="both", expand=True)
            self.cctb_tab_btn.configure(bg=COBALT, fg="#FFFFFF")
            self.git_tab_btn.configure(bg=MUTED_BG, fg=INK)

    # ---- Background Runner & Actions ---------------------------------------------
    def _run_bg(self, fn, on_done=None) -> None:
        def worker():
            try:
                res = fn()
                if on_done:
                    self.root.after(0, lambda: on_done(res, None))
            except Exception as exc:
                if on_done:
                    self.root.after(0, lambda e=exc: on_done(None, e))

        threading.Thread(target=worker, daemon=True).start()

    def _append_log(self, msg: str) -> None:
        self.log_box.configure(state="normal")
        self.log_box.insert("end", msg.rstrip() + "\n")
        self.log_box.see("end")
        self.log_box.configure(state="disabled")

    def _submit_login(self) -> None:
        url = self.url_var.get().strip()
        email = self.email_var.get().strip()
        pwd = self.pass_var.get()
        self.api = DesktopApiClient(url)
        self.ctrl = DesktopController(self.api)

        def work():
            data = self.api.login(email, pwd)
            self.state["base_url"] = url
            self.state["token"] = data["token"]
            save_desktop_state(self.state)
            return self._bootstrap_session()

        def done(_res, err):
            if err:
                self.auth_err.configure(text=str(err))
                return
            self.auth_view.pack_forget()
            self.main_view.pack(fill="both", expand=True)
            self._on_bootstrapped(_res, None)

        self._run_bg(work, on_done=done)

    def _bootstrap_session(self) -> dict[str, Any]:
        projects = self.api.list_projects()
        pid = self.state.get("project_id") or (projects[0]["id"] if projects else "")
        repos = self.api.list_repositories(pid) if pid else []
        rid = self.state.get("repository_id") or (repos[0]["id"] if repos else "")
        return {"projects": projects, "project_id": pid, "repos": repos, "repository_id": rid}

    def _on_bootstrapped(self, res: dict[str, Any] | None, err: Exception | None) -> None:
        if err or not res:
            return
        self.projects = res["projects"]
        self.repos = res["repos"]
        self.state["project_id"] = res["project_id"]
        self.state["repository_id"] = res["repository_id"]
        save_desktop_state(self.state)
        self.repo_combo["values"] = [r["full_name"] for r in self.repos]
        selected = next((r for r in self.repos if r["id"] == res["repository_id"]), None)
        if selected:
            self.repo_var.set(selected["full_name"])
        self._refresh_async()

    def _on_repo_selected(self) -> None:
        name = self.repo_var.get()
        match = next((r for r in self.repos if r["full_name"] == name), None)
        if match:
            self.state["repository_id"] = match["id"]
            save_desktop_state(self.state)
            self._refresh_async()

    def _pick_folder(self) -> None:
        chosen = filedialog.askdirectory(initialdir=self.dir_var.get() or str(Path.cwd()))
        if chosen:
            self.dir_var.set(chosen)
            self.state["repo_dir"] = chosen
            save_desktop_state(self.state)
            self._refresh_async()

    def _refresh_async(self) -> None:
        repo_dir = self.dir_var.get().strip()
        repo_id = self.state.get("repository_id") or ""
        if not repo_dir or not git_ops.is_git_repo(repo_dir):
            return
        self._run_bg(lambda: self.ctrl.refresh(repo_dir, repo_id), on_done=self._render_snapshot)

    def _render_snapshot(self, snap, err) -> None:
        if err or snap is None:
            if err:
                self._append_log(f"[error] {err}")
            return
        self.badge_lbl.configure(
            text=f"Dev {snap.dev_pushes}/{snap.dev_push_threshold} · Repo {snap.repo_pushes}/{snap.repo_push_threshold}",
            bg=AMBER if snap.cctb_required else DARK_SURFACE,
            fg="#FFFFFF",
        )
        self.git_branch_lbl.configure(text=f"Branch: {snap.branch} ({(snap.head_sha or '')[:8] or 'no commits'})")
        self.files_list.delete(0, "end")
        for f in snap.working_files:
            tag = "[staged]" if f.staged else "[unstaged]"
            self.files_list.insert("end", f"{tag} {f.status:8s} {f.path}")

        # Sync CCTB Form fields
        self.cctb_files_box.delete("1.0", "end")
        if snap.pending_files:
            lines = [f"{f['status']:8s} +{f.get('additions', 0)} -{f.get('deletions', 0)}  {f['path']}" for f in snap.pending_files]
            self.cctb_files_box.insert("1.0", "\n".join(lines))
        else:
            self.cctb_files_box.insert("1.0", "(No pushed/committed Git file changes detected yet)")

        if not self.cctb_thought_box.get("1.0", "end").strip() and snap.defaults.get("thought"):
            self.cctb_thought_box.insert("1.0", snap.defaults["thought"])
        if not self.biz_before_var.get().strip():
            self.biz_before_var.set(snap.defaults.get("business_before", ""))
        if not self.biz_after_var.get().strip():
            self.biz_after_var.set(snap.defaults.get("business_after", ""))

        if snap.cctb_required:
            reasons = ", ".join(snap.trigger_reasons) or "Push threshold reached"
            self.cctb_banner.configure(text=f"CCTB REQUIRED ({reasons}) — Complete Code/Files + Thoughts below.", fg=AMBER, bg="#FFFBEB")
        else:
            self.cctb_banner.configure(text="Tracked pushes below threshold — or log CCTB anytime after committing.", fg=COBALT, bg="#EEF2FF")
        self._draw_pill_icon()

    def _stage_all(self) -> None:
        self._run_bg(lambda: self.ctrl.stage(self.dir_var.get()), on_done=lambda res, e: (self._append_log(res or str(e)), self._refresh_async()))

    def _unstage_all(self) -> None:
        self._run_bg(lambda: self.ctrl.unstage(self.dir_var.get()), on_done=lambda res, e: (self._append_log(res or str(e)), self._refresh_async()))

    def _pull(self) -> None:
        self._run_bg(lambda: self.ctrl.pull(self.dir_var.get()), on_done=lambda res, e: (self._append_log(res or str(e)), self._refresh_async()))

    def _commit(self) -> None:
        msg = self.commit_var.get().strip()
        def work():
            sha, out = self.ctrl.commit(self.dir_var.get(), msg)
            return f"Committed {sha[:8]}: {out}"
        def done(res, e):
            if not e:
                self.commit_var.set("")
            self._append_log(res or f"[commit error] {e}")
            self._refresh_async()
        self._run_bg(work, on_done=done)

    def _push(self) -> None:
        repo_id = self.state.get("repository_id") or ""
        if not repo_id:
            messagebox.showwarning("DevHive Mini", "Select a synced repository first.")
            return
        def done(res, e):
            if e:
                self._append_log(f"[push error] {e}")
                return
            self._append_log(res.get("output") or "Push complete.")
            self._render_snapshot(self.ctrl.snapshot, None)
            if res.get("cctb_required"):
                self.toggle_expanded(True)
                self._switch_tab("cctb")
        self._run_bg(lambda: self.ctrl.push(self.dir_var.get(), repo_id), on_done=done)

    def _submit_cctb(self) -> None:
        repo_id = self.state.get("repository_id") or ""
        thought = self.cctb_thought_box.get("1.0", "end").strip()
        b_before = self.biz_before_var.get()
        b_after = self.biz_after_var.get()
        snap = self.ctrl.snapshot

        if not snap.pending_files:
            self.cctb_err.configure(text="Mandatory Code & File Changes missing: stage/commit/push at least 1 changed file.")
            return
        if len(thought) < MIN_THOUGHT_CHARS:
            self.cctb_err.configure(text=f"Mandatory Thoughts missing: explain why the code was written (min {MIN_THOUGHT_CHARS} chars).")
            return
        self.cctb_err.configure(text="")

        def work():
            return self.ctrl.submit_cctb(
                self.dir_var.get(),
                repo_id,
                files_changed=snap.pending_files,
                thought=thought,
                business_before=b_before,
                business_after=b_after,
            )

        def done(res, err):
            if err:
                self.cctb_err.configure(text=str(err))
                return
            self.cctb_thought_box.delete("1.0", "end")
            self._append_log(f"CCTB captured ({len(res.get('files_changed', []))} files, rev {res.get('revision')}).")
            self._render_snapshot(self.ctrl.snapshot, None)
            self._switch_tab("git")
            self.toggle_expanded(False)  # collapse neatly back to floating icon

        self._run_bg(work, on_done=done)

    def run(self) -> None:
        self.root.mainloop()
