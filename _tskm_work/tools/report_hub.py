#!/usr/bin/env python3
"""
TskAnalyzer Desktop Report Hub (Recent 5 + Permanent Favorites Manager).

Features:
  - Scans BepInEx/plugins/TskAnalyzer/logs/ for valid played battles (automatically filtering
    out 0-damage / 0-action instant RETRY logs).
  - Shows the 5 most recent NON-favorited battle reports ("最近五场").
  - Supports permanently favoriting reports: copies HTML/MD/JSON/CSV + source .jsonl & optional
    AI plan into BepInEx/plugins/TskAnalyzer/reports/favorites/<battle_ref>/ so favorited
    reports are permanently preserved, never count toward the Recent 5 quota, and remain
    viewable even if raw logs or un-favorited report caches are cleaned.
  - Background-threaded analysis via tsk_replay.py so the native dark-theme tkinter UI never freezes.
"""

from __future__ import annotations

import datetime
import glob
import json
import os
import shutil
import subprocess
import sys
import threading
import webbrowser
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional

ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
LOGS_DIR = os.path.join(ROOT, "BepInEx", "plugins", "TskAnalyzer", "logs")
REPORTS_DIR = os.path.join(ROOT, "BepInEx", "plugins", "TskAnalyzer", "reports")
PLANS_DIR = os.path.join(ROOT, "BepInEx", "plugins", "TskAnalyzer", "plans")
TSK_REPLAY = os.path.join(ROOT, "tsk_replay.py")
SOLVER_DIR = os.path.join(ROOT, "_tskm_work", "sim-solver")


def fmt_damage_short(dmg: int) -> str:
    v = int(dmg or 0)
    av = abs(v)
    if av >= 1_000_000_000_000:
        return f"{v / 1_000_000_000_000:.2f}T"
    if av >= 1_000_000_000:
        return f"{v / 1_000_000_000:.2f}B"
    if av >= 1_000_000:
        return f"{v / 1_000_000:.2f}M"
    if av >= 1_000:
        return f"{v / 1_000:.1f}K"
    return str(v)


def fmt_timestamp(ts: float) -> str:
    if not ts:
        return "—"
    return datetime.datetime.fromtimestamp(ts).strftime("%m-%d %H:%M")


def _parse_log_metadata(jsonl_path: str) -> Optional[dict]:
    """Fast scan of a B-*.jsonl battle file. Returns None for empty / 0-damage instant RETRY logs."""
    stem = os.path.splitext(os.path.basename(jsonl_path))[0]
    battle_ref = stem
    stage_name = ""
    acts = 0
    segs = 0
    summary_dmg = 0
    seg_dmg = 0
    result = ""
    try:
        with open(jsonl_path, "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    ev = json.loads(line)
                except json.JSONDecodeError:
                    continue
                t = ev.get("type")
                if t == "battle_start":
                    battle_ref = str(ev.get("battle_ref") or battle_ref)
                    stage_name = str(ev.get("stage_name") or ev.get("quest_name") or stage_name)
                elif t == "action_commit" and ev.get("is_player", True):
                    if ev.get("command") in ("Attack", "Charge", "Unison"):
                        acts += 1
                elif t == "damage_segment" and ev.get("attacker_is_player", True):
                    segs += 1
                    seg_dmg += int(ev.get("damage", 0) or 0)
                elif t == "battle_summary":
                    result = str(ev.get("result") or result)
                    summary_dmg = int(ev.get("total_player_damage", 0) or 0)
    except OSError:
        return None

    total_dmg = summary_dmg if summary_dmg > 0 else seg_dmg
    # Filter out instant RETRY / empty lobby logs with zero actual combat
    if segs == 0 and total_dmg <= 0:
        return None
    if result == "RETRY" and segs <= 2 and acts <= 2 and total_dmg < 50_000:
        return None

    return {
        "battle_ref": battle_ref,
        "stem": stem,
        "jsonl_path": jsonl_path,
        "mtime": os.path.getmtime(jsonl_path),
        "stage_name": stage_name or "未知关卡",
        "actions": acts,
        "segments": segs,
        "actual_damage": total_dmg,
        "result": result or "END",
    }


def _read_report_summary(json_path: str) -> dict:
    if not json_path or not os.path.isfile(json_path):
        return {}
    try:
        with open(json_path, "r", encoding="utf-8") as fh:
            rep = json.load(fh)
        opt = rep.get("optimal_strategy") or {}
        act = rep.get("actual_replay") or {}
        adj = rep.get("plan_adjustment") or {}
        ct = rep.get("ct_tables") or {}
        return {
            "stage_name": str(rep.get("stage_name") or ""),
            "actual_damage": int(ct.get("actual_total_damage") or act.get("total_damage") or 0),
            "optimal_damage": int(opt.get("total_damage") or 0),
            "actual_score": float(act.get("total_war_score") or 0.0),
            "optimal_score": float(opt.get("total_war_score") or 0.0),
            "has_ai_plan": bool(adj.get("applied")),
            "ai_plan_title": str(adj.get("title") or ""),
        }
    except Exception:
        return {}


@dataclass
class ReportEntry:
    battle_ref: str
    stem: str
    stage_name: str
    mtime: float
    actual_damage: int
    optimal_damage: int = 0
    actions: int = 0
    result: str = "END"
    jsonl_path: str = ""
    html_path: str = ""
    json_path: str = ""
    report_dir: str = ""
    is_analyzed: bool = False
    is_stale: bool = False
    has_ai_plan: bool = False
    ai_plan_title: str = ""
    is_favorite: bool = False
    favorite_note: str = ""
    favorited_at: str = ""


class ReportHubStore:
    """Pure-Python storage & lifecycle manager for Recent-5 + Permanent Favorites."""

    RECENT_LIMIT = 5

    def __init__(
        self,
        logs_dir: str = LOGS_DIR,
        reports_dir: str = REPORTS_DIR,
        plans_dir: str = PLANS_DIR,
        objective: str = "total_war",
        code_watch_paths: Optional[List[str]] = None,
    ) -> None:
        self.logs_dir = logs_dir
        self.reports_dir = reports_dir
        self.plans_dir = plans_dir
        self.favorites_dir = os.path.join(self.reports_dir, "favorites")
        self.favorites_index_path = os.path.join(self.favorites_dir, "favorites.json")
        self.objective = objective
        self._code_watch_paths = code_watch_paths if code_watch_paths is not None else [
            TSK_REPLAY,
            os.path.join(SOLVER_DIR, "ct_table.py"),
            os.path.join(SOLVER_DIR, "html_report.py"),
            os.path.join(SOLVER_DIR, "reconcile_replay.py"),
            os.path.join(SOLVER_DIR, "plan_adjuster.py"),
            os.path.join(SOLVER_DIR, "engine.py"),
            os.path.join(SOLVER_DIR, "beam_search.py"),
        ]
        self._meta_cache: Dict[str, tuple[float, Optional[dict]]] = {}

    def _latest_code_mtime(self) -> float:
        mtimes = [os.path.getmtime(p) for p in self._code_watch_paths if os.path.isfile(p)]
        return max(mtimes) if mtimes else 0.0

    def _load_favorites_raw(self) -> List[dict]:
        if not os.path.isfile(self.favorites_index_path):
            return []
        try:
            with open(self.favorites_index_path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, dict) and isinstance(data.get("items"), list):
                return list(data["items"])
            if isinstance(data, list):
                return list(data)
        except Exception:
            return []
        return []

    def _save_favorites_raw(self, items: List[dict]) -> None:
        os.makedirs(self.favorites_dir, exist_ok=True)
        payload = {"schema": "1.0", "items": items}
        tmp_path = self.favorites_index_path + ".tmp"
        with open(tmp_path, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
        os.replace(tmp_path, self.favorites_index_path)

    def favorite_refs(self) -> set[str]:
        return {str(it.get("battle_ref") or "") for it in self._load_favorites_raw() if it.get("battle_ref")}

    def _get_log_meta_cached(self, path: str) -> Optional[dict]:
        try:
            mt = os.path.getmtime(path)
        except OSError:
            return None
        cached = self._meta_cache.get(path)
        if cached and cached[0] == mt:
            return cached[1]
        meta = _parse_log_metadata(path)
        self._meta_cache[path] = (mt, meta)
        return meta

    def list_favorites(self) -> List[ReportEntry]:
        """Return all permanently favorited reports (newest favorited first)."""
        items = self._load_favorites_raw()
        out: List[ReportEntry] = []
        for it in items:
            bref = str(it.get("battle_ref") or "")
            if not bref:
                continue
            fav_sub = os.path.join(self.favorites_dir, bref)
            stem = str(it.get("stem") or bref)
            html_p = os.path.join(fav_sub, f"{stem}_{self.objective}.html")
            json_p = os.path.join(fav_sub, f"{stem}_{self.objective}.json")
            if not os.path.isfile(html_p) and it.get("html_file"):
                cand = os.path.join(fav_sub, str(it["html_file"]))
                if os.path.isfile(cand):
                    html_p = cand
            if not os.path.isfile(json_p) and it.get("json_file"):
                cand = os.path.join(fav_sub, str(it["json_file"]))
                if os.path.isfile(cand):
                    json_p = cand

            rep_sum = _read_report_summary(json_p)
            out.append(
                ReportEntry(
                    battle_ref=bref,
                    stem=stem,
                    stage_name=rep_sum.get("stage_name") or str(it.get("stage_name") or "未知关卡"),
                    mtime=float(it.get("battle_mtime") or 0.0),
                    actual_damage=int(rep_sum.get("actual_damage") or it.get("actual_damage") or 0),
                    optimal_damage=int(rep_sum.get("optimal_damage") or it.get("optimal_damage") or 0),
                    actions=int(it.get("actions") or 0),
                    result=str(it.get("result") or "END"),
                    jsonl_path=os.path.join(fav_sub, f"{stem}.jsonl") if os.path.isfile(os.path.join(fav_sub, f"{stem}.jsonl")) else "",
                    html_path=html_p if os.path.isfile(html_p) else "",
                    json_path=json_p if os.path.isfile(json_p) else "",
                    report_dir=fav_sub,
                    is_analyzed=os.path.isfile(html_p),
                    is_stale=False,
                    has_ai_plan=bool(rep_sum.get("has_ai_plan", it.get("has_ai_plan", False))),
                    ai_plan_title=str(rep_sum.get("ai_plan_title") or it.get("ai_plan_title") or ""),
                    is_favorite=True,
                    favorite_note=str(it.get("note") or ""),
                    favorited_at=str(it.get("favorited_at") or ""),
                )
            )
        return out

    def list_recent(self, limit: int = RECENT_LIMIT) -> List[ReportEntry]:
        """
        Return the most recent `limit` NON-favorited valid battles.
        Favorited battles are excluded and do NOT consume any of the 5 recent slots.
        """
        fav_refs = self.favorite_refs()
        code_mt = self._latest_code_mtime()
        if not os.path.isdir(self.logs_dir):
            return []
        files = [
            f
            for f in glob.glob(os.path.join(self.logs_dir, "B-*.jsonl"))
            if os.path.isfile(f) and os.path.getsize(f) > 0
        ]
        files.sort(key=os.path.getmtime, reverse=True)

        entries: List[ReportEntry] = []
        for path in files:
            if len(entries) >= limit:
                break
            meta = self._get_log_meta_cached(path)
            if not meta:
                continue
            bref = meta["battle_ref"]
            if bref in fav_refs:
                continue

            stem = meta["stem"]
            html_p = os.path.join(self.reports_dir, f"{stem}_{self.objective}.html")
            json_p = os.path.join(self.reports_dir, f"{stem}_{self.objective}.json")
            plan_p = os.path.join(self.plans_dir, f"{bref}_plan.json")
            has_html = os.path.isfile(html_p)
            is_stale = False
            if has_html:
                h_mt = os.path.getmtime(html_p)
                p_mt = os.path.getmtime(plan_p) if os.path.isfile(plan_p) else 0.0
                if h_mt < meta["mtime"] or h_mt < code_mt or h_mt < p_mt:
                    is_stale = True
            rep_sum = _read_report_summary(json_p) if (has_html and not is_stale) else {}
            entries.append(
                ReportEntry(
                    battle_ref=bref,
                    stem=stem,
                    stage_name=rep_sum.get("stage_name") or meta["stage_name"],
                    mtime=meta["mtime"],
                    actual_damage=int(meta["actual_damage"] or rep_sum.get("actual_damage") or 0),
                    optimal_damage=int(rep_sum.get("optimal_damage") or 0),
                    actions=meta["actions"],
                    result=meta["result"],
                    jsonl_path=path,
                    html_path=html_p if has_html else "",
                    json_path=json_p if os.path.isfile(json_p) else "",
                    report_dir=self.reports_dir,
                    is_analyzed=has_html,
                    is_stale=is_stale,
                    has_ai_plan=bool(rep_sum.get("has_ai_plan") or os.path.isfile(plan_p)),
                    ai_plan_title=str(rep_sum.get("ai_plan_title") or ""),
                    is_favorite=False,
                )
            )
        return entries

    def prune_old_unfavorited_reports(self, keep_limit: int = RECENT_LIMIT) -> int:
        """
        Keep only the latest `keep_limit` unfavorited battle report sets in reports/ root.
        NEVER touches reports/favorites/ or logs/. Returns number of removed stale files.
        """
        if not os.path.isdir(self.reports_dir):
            return 0
        keep_stems = {e.stem for e in self.list_recent(limit=keep_limit)}
        removed = 0
        for name in os.listdir(self.reports_dir):
            full = os.path.join(self.reports_dir, name)
            if not os.path.isfile(full):
                continue
            if not name.startswith("B-"):
                continue
            # Extract battle stem B-YYMMDD-HHMMSS-NNNN (first 4 hyphen-delimited parts)
            parts = name.split("_", 1)
            stem = parts[0]
            if stem not in keep_stems:
                try:
                    os.remove(full)
                    removed += 1
                except OSError:
                    pass
        return removed

    def run_analysis(self, entry: ReportEntry, force: bool = False) -> str:
        """Run tsk_replay.py --format all for `entry` if missing/stale/forced; return generated HTML path."""
        os.makedirs(self.reports_dir, exist_ok=True)
        html_p = os.path.join(self.reports_dir, f"{entry.stem}_{self.objective}.html")
        if entry.is_favorite and entry.html_path and os.path.isfile(entry.html_path) and not force:
            return entry.html_path
        if not force and os.path.isfile(html_p) and not entry.is_stale:
            return html_p
        if not entry.jsonl_path or not os.path.isfile(entry.jsonl_path):
            raise FileNotFoundError(f"找不到战斗日志文件: {entry.jsonl_path}")

        target_out_dir = entry.report_dir if (entry.is_favorite and entry.report_dir) else self.reports_dir
        os.makedirs(target_out_dir, exist_ok=True)
        out_html = os.path.join(target_out_dir, f"{entry.stem}_{self.objective}.html")

        # Resolve python executable cleanly (if launched under pythonw.exe, use sibling python.exe for subprocess)
        py_exe = sys.executable
        if py_exe.lower().endswith("pythonw.exe"):
            cand_py = py_exe[:-len("pythonw.exe")] + "python.exe"
            if os.path.isfile(cand_py):
                py_exe = cand_py

        creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        cmd = [
            py_exe,
            TSK_REPLAY,
            "--input",
            entry.jsonl_path,
            "--objective",
            self.objective,
            "--format",
            "all",
            "--out-dir",
            target_out_dir,
        ]
        res = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, creationflags=creation_flags)
        if res.returncode != 0 or not os.path.isfile(out_html):
            err_msg = (res.stderr or res.stdout or f"exit={res.returncode}").strip()
            raise RuntimeError(f"分析失败 ({entry.battle_ref}): {err_msg[-400:]}")
        if not entry.is_favorite:
            self.prune_old_unfavorited_reports(keep_limit=self.RECENT_LIMIT)
        return out_html

    def add_favorite(self, entry: ReportEntry, note: str = "") -> ReportEntry:
        """
        Permanently archive all report files + source .jsonl + optional AI plan into
        reports/favorites/<battle_ref>/ and record in favorites.json.
        """
        if not entry.is_analyzed or not entry.html_path or not os.path.isfile(entry.html_path):
            self.run_analysis(entry, force=False)

        fav_sub = os.path.join(self.favorites_dir, entry.battle_ref)
        os.makedirs(fav_sub, exist_ok=True)

        # Copy all matching report files (<stem>_<objective>*) into permanent archive
        copied_html = ""
        copied_json = ""
        prefix = f"{entry.stem}_{self.objective}"
        if os.path.isdir(self.reports_dir):
            for fname in os.listdir(self.reports_dir):
                src = os.path.join(self.reports_dir, fname)
                if os.path.isfile(src) and fname.startswith(prefix):
                    dst = os.path.join(fav_sub, fname)
                    shutil.copy2(src, dst)
                    if fname.endswith(".html"):
                        copied_html = fname
                    elif fname.endswith(".json"):
                        copied_json = fname

        # Preserve source .jsonl and optional AI plan snapshot inside favorite archive
        if entry.jsonl_path and os.path.isfile(entry.jsonl_path):
            shutil.copy2(entry.jsonl_path, os.path.join(fav_sub, f"{entry.stem}.jsonl"))
        plan_src = os.path.join(self.plans_dir, f"{entry.battle_ref}_plan.json")
        if os.path.isfile(plan_src):
            shutil.copy2(plan_src, os.path.join(fav_sub, f"{entry.battle_ref}_plan.json"))

        rep_sum = _read_report_summary(os.path.join(fav_sub, copied_json)) if copied_json else {}
        items = [it for it in self._load_favorites_raw() if it.get("battle_ref") != entry.battle_ref]
        now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
        items.insert(
            0,
            {
                "battle_ref": entry.battle_ref,
                "stem": entry.stem,
                "stage_name": rep_sum.get("stage_name") or entry.stage_name,
                "battle_mtime": entry.mtime,
                "actual_damage": int(rep_sum.get("actual_damage") or entry.actual_damage),
                "optimal_damage": int(rep_sum.get("optimal_damage") or entry.optimal_damage),
                "actions": entry.actions,
                "result": entry.result,
                "has_ai_plan": bool(rep_sum.get("has_ai_plan", entry.has_ai_plan)),
                "ai_plan_title": str(rep_sum.get("ai_plan_title") or entry.ai_plan_title),
                "html_file": copied_html or f"{entry.stem}_{self.objective}.html",
                "json_file": copied_json or f"{entry.stem}_{self.objective}.json",
                "note": note.strip(),
                "favorited_at": now_str,
            },
        )
        self._save_favorites_raw(items)
        # Clean up duplicate root copy so recent-5 stays tidy while favorite archive holds the permanent copy
        self.prune_old_unfavorited_reports(keep_limit=self.RECENT_LIMIT)
        return self.list_favorites()[0]

    def update_favorite_note(self, battle_ref: str, note: str) -> None:
        items = self._load_favorites_raw()
        for it in items:
            if it.get("battle_ref") == battle_ref:
                it["note"] = note.strip()
        self._save_favorites_raw(items)

    def remove_favorite(self, battle_ref: str) -> None:
        items = [it for it in self._load_favorites_raw() if it.get("battle_ref") != battle_ref]
        self._save_favorites_raw(items)
        fav_sub = os.path.join(self.favorites_dir, battle_ref)
        if os.path.isdir(fav_sub):
            shutil.rmtree(fav_sub, ignore_errors=True)


def open_path_in_os(path: str) -> None:
    if not path or not os.path.exists(path):
        return
    try:
        os.startfile(path)  # type: ignore[attr-defined]
    except Exception:
        webbrowser.open("file:///" + path.replace("\\", "/"))


# ==================== Native Dark-Theme Desktop GUI (tkinter) ====================

def launch_gui(store: Optional[ReportHubStore] = None) -> int:
    import tkinter as tk
    from tkinter import messagebox, simpledialog

    hub = store or ReportHubStore()

    C_BG = "#0d1117"
    C_PANEL = "#161b22"
    C_CARD = "#1c222b"
    C_BORDER = "#30363d"
    C_TEXT = "#e6edf3"
    C_MUTED = "#8b949e"
    C_GOLD = "#f2cc60"
    C_BLUE = "#58a6ff"
    C_GREEN = "#3fb950"
    C_PURPLE = "#bc8cff"
    C_RED = "#f85149"
    C_BTN = "#21262d"
    C_BTN_PRIMARY = "#238636"
    C_BTN_STAR = "#9e6a03"

    root = tk.Tk()
    root.title("TskAnalyzer 战斗复盘中心 — 最近五场 & 永久收藏")
    root.configure(bg=C_BG)
    win_w, win_h = 1040, 680
    sw = root.winfo_screenwidth()
    sh = root.winfo_screenheight()
    root.geometry(f"{win_w}x{win_h}+{max(0, (sw - win_w) // 2)}+{max(0, (sh - win_h) // 2)}")
    root.minsize(880, 560)

    font_title = ("Microsoft YaHei UI", 14, "bold")
    font_sub = ("Microsoft YaHei UI", 9)
    font_tab = ("Microsoft YaHei UI", 10, "bold")
    font_card_title = ("Microsoft YaHei UI", 11, "bold")
    font_card_meta = ("Microsoft YaHei UI", 9)
    font_btn = ("Microsoft YaHei UI", 9, "bold")

    state = {"tab": "recent", "busy": False}

    # --- Header ---
    hdr = tk.Frame(root, bg=C_PANEL, highlightbackground=C_BORDER, highlightthickness=1)
    hdr.pack(fill="x", padx=14, pady=(12, 8))

    hdr_left = tk.Frame(hdr, bg=C_PANEL)
    hdr_left.pack(side="left", padx=14, pady=10)
    tk.Label(hdr_left, text="⚔ TskAnalyzer 战斗复盘中心", font=font_title, fg=C_GOLD, bg=C_PANEL).pack(anchor="w")
    lbl_stats = tk.Label(hdr_left, text="加载中...", font=font_sub, fg=C_MUTED, bg=C_PANEL)
    lbl_stats.pack(anchor="w", pady=(2, 0))

    hdr_right = tk.Frame(hdr, bg=C_PANEL)
    hdr_right.pack(side="right", padx=12, pady=10)

    def _mk_btn(parent, text, cmd, bg=C_BTN, fg=C_TEXT, padx=10):
        b = tk.Button(
            parent,
            text=text,
            command=cmd,
            font=font_btn,
            bg=bg,
            fg=fg,
            activebackground=C_BLUE,
            activeforeground="#0d1117",
            relief="flat",
            bd=0,
            padx=padx,
            pady=5,
            cursor="hand2",
        )
        return b

    # --- Tabs bar ---
    tab_bar = tk.Frame(root, bg=C_BG)
    tab_bar.pack(fill="x", padx=14, pady=(0, 6))

    btn_tab_recent = _mk_btn(tab_bar, "🕒 最近五场报告 (0)", lambda: switch_tab("recent"), bg=C_PANEL, fg=C_GOLD, padx=14)
    btn_tab_recent.pack(side="left", padx=(0, 8))
    btn_tab_fav = _mk_btn(tab_bar, "⭐ 永久收藏夹 (0)", lambda: switch_tab("favorites"), bg=C_PANEL, fg=C_MUTED, padx=14)
    btn_tab_fav.pack(side="left")

    tk.Label(
        tab_bar,
        text="提示：收藏的报告独立归档永久保留，不占用「最近五场」名额",
        font=font_sub,
        fg=C_MUTED,
        bg=C_BG,
    ).pack(side="right")

    # --- Scrollable Card Area ---
    list_outer = tk.Frame(root, bg=C_BG)
    list_outer.pack(fill="both", expand=True, padx=14, pady=(0, 8))

    canvas = tk.Canvas(list_outer, bg=C_BG, highlightthickness=0)
    scrollbar = tk.Scrollbar(list_outer, orient="vertical", command=canvas.yview)
    cards_frame = tk.Frame(canvas, bg=C_BG)

    cards_frame.bind("<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
    canvas_win = canvas.create_window((0, 0), window=cards_frame, anchor="nw")
    canvas.bind("<Configure>", lambda e: canvas.itemconfigure(canvas_win, width=e.width))
    canvas.configure(yscrollcommand=scrollbar.set)

    canvas.pack(side="left", fill="both", expand=True)
    scrollbar.pack(side="right", fill="y")

    def _on_mousewheel(event):
        canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")

    root.bind_all("<MouseWheel>", _on_mousewheel)

    # --- Status Bar ---
    status_bar = tk.Frame(root, bg=C_PANEL, highlightbackground=C_BORDER, highlightthickness=1)
    status_bar.pack(fill="x", padx=14, pady=(0, 10))
    lbl_status = tk.Label(status_bar, text="就绪。", font=font_sub, fg=C_MUTED, bg=C_PANEL, anchor="w")
    lbl_status.pack(fill="x", padx=12, pady=6)

    def set_status(msg: str, color: str = C_MUTED):
        lbl_status.config(text=msg, fg=color)
        root.update_idletasks()

    def run_bg(task_desc: str, fn: Callable[[], object], on_done: Optional[Callable[[object], None]] = None):
        if state["busy"]:
            messagebox.showinfo("请稍候", "当前有分析任务正在运行，请等待完成后再操作。")
            return
        state["busy"] = True
        set_status(f"⏳ {task_desc}", C_GOLD)

        def _worker():
            try:
                res = fn()
                root.after(0, lambda: _finish(res, None))
            except Exception as exc:
                root.after(0, lambda: _finish(None, exc))

        def _finish(res, err):
            state["busy"] = False
            if err is not None:
                set_status(f"❌ 失败：{err}", C_RED)
                messagebox.showerror("操作失败", str(err))
            else:
                set_status(f"✅ 完成：{task_desc}", C_GREEN)
                if on_done:
                    on_done(res)
            refresh_ui()

        threading.Thread(target=_worker, daemon=True).start()

    def on_open_report(entry: ReportEntry, force: bool = False):
        if not force and entry.is_analyzed and not entry.is_stale and entry.html_path and os.path.isfile(entry.html_path):
            open_path_in_os(entry.html_path)
            set_status(f"📂 已打开报告：{os.path.basename(entry.html_path)}", C_GREEN)
            return
        action_txt = "重新分析" if force else "分析"
        run_bg(
            f"正在{action_txt} {entry.battle_ref} ({entry.stage_name}) ...",
            lambda: hub.run_analysis(entry, force=force),
            on_done=lambda hp: open_path_in_os(str(hp)),
        )

    def on_add_favorite(entry: ReportEntry):
        note = simpledialog.askstring(
            "收藏战斗报告",
            f"为 {entry.battle_ref} ({entry.stage_name}) 添加可选备注（可直接留空确认）：",
            parent=root,
        )
        if note is None:
            return
        run_bg(
            f"正在永久归档收藏 {entry.battle_ref} ...",
            lambda: hub.add_favorite(entry, note=note),
            on_done=lambda _e: set_status(f"⭐ 已永久收藏 {entry.battle_ref}（已独立归档，不计入最近五场）", C_GOLD),
        )

    def on_edit_note(entry: ReportEntry):
        note = simpledialog.askstring(
            "编辑收藏备注",
            f"修改 {entry.battle_ref} 的备注：",
            initialvalue=entry.favorite_note,
            parent=root,
        )
        if note is None:
            return
        hub.update_favorite_note(entry.battle_ref, note)
        set_status(f"✏ 已更新 {entry.battle_ref} 的备注。", C_GREEN)
        refresh_ui()

    def on_remove_favorite(entry: ReportEntry):
        ok = messagebox.askyesno(
            "取消收藏",
            f"确定将 {entry.battle_ref} ({entry.stage_name}) 移出永久收藏夹吗？\n（仅删除收藏归档副本，不会删除原始战斗日志）",
            parent=root,
        )
        if not ok:
            return
        hub.remove_favorite(entry.battle_ref)
        set_status(f"已取消收藏 {entry.battle_ref}。", C_MUTED)
        refresh_ui()

    def on_analyze_all_recent():
        recent = hub.list_recent()
        todo = [e for e in recent if (not e.is_analyzed) or e.is_stale]
        if not todo:
            set_status("✅ 最近五场报告均已是最新，无需重算。", C_GREEN)
            return

        def _batch():
            for idx, e in enumerate(todo, 1):
                root.after(0, lambda i=idx, n=len(todo), ref=e.battle_ref: set_status(f"⏳ [{i}/{n}] 正在分析 {ref} ...", C_GOLD))
                hub.run_analysis(e, force=False)
            return len(todo)

        run_bg(f"批量分析 {len(todo)} 场最近战斗", _batch)

    # Header buttons
    _mk_btn(hdr_right, "⚡ 分析全部最近5场", on_analyze_all_recent, bg=C_BTN_PRIMARY, fg="#ffffff").pack(side="left", padx=(0, 6))
    _mk_btn(hdr_right, "📂 报告目录", lambda: open_path_in_os(hub.reports_dir)).pack(side="left", padx=(0, 6))
    _mk_btn(hdr_right, "🔄 刷新", lambda: refresh_ui()).pack(side="left")

    def switch_tab(tab_name: str):
        state["tab"] = tab_name
        canvas.yview_moveto(0)
        refresh_ui()

    def _render_card(entry: ReportEntry, idx: int):
        card = tk.Frame(cards_frame, bg=C_CARD, highlightbackground=C_GOLD if entry.is_favorite else C_BORDER, highlightthickness=1)
        card.pack(fill="x", pady=5)

        left = tk.Frame(card, bg=C_CARD)
        left.pack(side="left", fill="both", expand=True, padx=14, pady=10)

        # Row 1: Rank/Star + BattleRef + Stage + Badges
        r1 = tk.Frame(left, bg=C_CARD)
        r1.pack(anchor="w", fill="x")
        prefix = "★" if entry.is_favorite else f"#{idx}"
        tk.Label(r1, text=f"{prefix}  {entry.battle_ref}", font=font_card_title, fg=C_GOLD if entry.is_favorite else C_BLUE, bg=C_CARD).pack(side="left")
        tk.Label(r1, text=f"  {entry.stage_name}", font=font_card_title, fg=C_TEXT, bg=C_CARD).pack(side="left")

        if entry.has_ai_plan:
            tk.Label(r1, text=" 🤖 AI调优 ", font=("Microsoft YaHei UI", 8, "bold"), fg=C_PURPLE, bg="#281d38").pack(side="left", padx=(8, 0))
        if entry.is_favorite:
            tk.Label(r1, text=" 🔒 永久保留 ", font=("Microsoft YaHei UI", 8, "bold"), fg=C_GOLD, bg="#33270d").pack(side="left", padx=(6, 0))
        elif entry.is_analyzed and not entry.is_stale:
            tk.Label(r1, text=" ✅ 已分析 ", font=("Microsoft YaHei UI", 8, "bold"), fg=C_GREEN, bg="#142d1c").pack(side="left", padx=(6, 0))
        elif entry.is_analyzed and entry.is_stale:
            tk.Label(r1, text=" ⚠ 待更新 ", font=("Microsoft YaHei UI", 8, "bold"), fg=C_GOLD, bg="#33270d").pack(side="left", padx=(6, 0))
        else:
            tk.Label(r1, text=" ⏳ 未分析 ", font=("Microsoft YaHei UI", 8, "bold"), fg=C_MUTED, bg=C_BTN).pack(side="left", padx=(6, 0))

        # Row 2: Metrics
        opt_str = f"  →  最优建议 {fmt_damage_short(entry.optimal_damage)}" if entry.optimal_damage > 0 else "  （点击查看时自动生成最优解）"
        meta_txt = f"时间: {fmt_timestamp(entry.mtime)}   |   行动: {entry.actions} 拍   |   实录伤害: {fmt_damage_short(entry.actual_damage)}{opt_str}"
        tk.Label(left, text=meta_txt, font=font_card_meta, fg=C_MUTED, bg=C_CARD).pack(anchor="w", pady=(4, 0))

        # Row 3: Optional favorite note / AI plan title
        if entry.is_favorite and (entry.favorite_note or entry.favorited_at):
            note_txt = f"备注: {entry.favorite_note or '（无备注）'}   ·   收藏于 {entry.favorited_at}"
            tk.Label(left, text=note_txt, font=font_card_meta, fg=C_GOLD, bg=C_CARD).pack(anchor="w", pady=(3, 0))
        elif entry.ai_plan_title:
            tk.Label(left, text=f"调优说明: {entry.ai_plan_title}", font=font_card_meta, fg=C_PURPLE, bg=C_CARD).pack(anchor="w", pady=(3, 0))

        # Right action buttons
        right = tk.Frame(card, bg=C_CARD)
        right.pack(side="right", padx=12, pady=10)

        open_lbl = "📊 打开报告" if (entry.is_analyzed and not entry.is_stale) else "📊 分析并打开"
        _mk_btn(right, open_lbl, lambda e=entry: on_open_report(e, force=False), bg=C_BTN_PRIMARY, fg="#ffffff").pack(side="left", padx=(0, 6))

        if entry.is_favorite:
            _mk_btn(right, "✏ 备注", lambda e=entry: on_edit_note(e)).pack(side="left", padx=(0, 6))
            _mk_btn(right, "📂 目录", lambda e=entry: open_path_in_os(e.report_dir)).pack(side="left", padx=(0, 6))
            _mk_btn(right, "✖ 取消收藏", lambda e=entry: on_remove_favorite(e), bg="#3a1c1c", fg=C_RED).pack(side="left")
        else:
            _mk_btn(right, "🔄 重算", lambda e=entry: on_open_report(e, force=True)).pack(side="left", padx=(0, 6))
            _mk_btn(right, "⭐ 收藏", lambda e=entry: on_add_favorite(e), bg=C_BTN_STAR, fg="#ffffff").pack(side="left")

    def refresh_ui():
        recent = hub.list_recent()
        favs = hub.list_favorites()
        analyzed_cnt = sum(1 for e in recent if e.is_analyzed and not e.is_stale)
        lbl_stats.config(text=f"最近五场（未收藏）：{len(recent)} 场（已分析 {analyzed_cnt} 场）  |  永久收藏夹：{len(favs)} 场")

        btn_tab_recent.config(
            text=f"🕒 最近五场报告 ({len(recent)})",
            bg="#1f2d42" if state["tab"] == "recent" else C_PANEL,
            fg=C_GOLD if state["tab"] == "recent" else C_MUTED,
        )
        btn_tab_fav.config(
            text=f"⭐ 永久收藏夹 ({len(favs)})",
            bg="#33270d" if state["tab"] == "favorites" else C_PANEL,
            fg=C_GOLD if state["tab"] == "favorites" else C_MUTED,
        )

        for w in cards_frame.winfo_children():
            w.destroy()

        items = recent if state["tab"] == "recent" else favs
        if not items:
            empty_msg = (
                "暂无未收藏的近期有效战斗记录（0 伤害瞬间 RETRY 已自动过滤）。"
                if state["tab"] == "recent"
                else "永久收藏夹还是空的。\n在「最近五场报告」中点击「⭐ 收藏」即可将经典凹分轴永久归档，不占最近五场名额。"
            )
            tk.Label(cards_frame, text=empty_msg, font=font_card_title, fg=C_MUTED, bg=C_BG, pady=48).pack()
            return

        for idx, entry in enumerate(items, 1):
            _render_card(entry, idx)

    refresh_ui()
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(launch_gui())
