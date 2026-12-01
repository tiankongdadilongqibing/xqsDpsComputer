#!/usr/bin/env python3
"""
One-click launcher for viewing the latest TskAnalyzer battle replay report.
1. Finds the latest non-empty B-*.jsonl in BepInEx/plugins/TskAnalyzer/logs/.
2. If the matching HTML report is missing or older than the battle log / solver code,
   runs tsk_replay.py --format all to generate fresh HTML / MD / JSON / CSV reports.
3. Opens the HTML dual-CT-table report in the system default browser.
"""

from __future__ import annotations

import argparse
import glob
import os
import subprocess
import sys
import webbrowser

ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
LOGS_DIR = os.path.join(ROOT, "BepInEx", "plugins", "TskAnalyzer", "logs")
REPORTS_DIR = os.path.join(ROOT, "BepInEx", "plugins", "TskAnalyzer", "reports")
PLANS_DIR = os.path.join(ROOT, "BepInEx", "plugins", "TskAnalyzer", "plans")
TSK_REPLAY = os.path.join(ROOT, "tsk_replay.py")
SOLVER_DIR = os.path.join(ROOT, "_tskm_work", "sim-solver")


def _find_latest_log() -> str | None:
    if not os.path.isdir(LOGS_DIR):
        return None
    files = [
        f
        for f in glob.glob(os.path.join(LOGS_DIR, "B-*.jsonl"))
        if os.path.isfile(f) and os.path.getsize(f) > 0
    ]
    if not files:
        return None
    files.sort(key=os.path.getmtime, reverse=True)
    # Prefer the most recent valid played battle (skip 0-damage instant RETRY logs)
    tools_dir = os.path.dirname(os.path.abspath(__file__))
    if tools_dir not in sys.path:
        sys.path.insert(0, tools_dir)
    try:
        from report_hub import _parse_log_metadata
        for f in files:
            if _parse_log_metadata(f) is not None:
                return f
    except Exception:
        pass
    return files[0]


def _latest_code_mtime() -> float:
    watch = [
        TSK_REPLAY,
        os.path.join(SOLVER_DIR, "ct_table.py"),
        os.path.join(SOLVER_DIR, "html_report.py"),
        os.path.join(SOLVER_DIR, "reconcile_replay.py"),
        os.path.join(SOLVER_DIR, "engine.py"),
        os.path.join(SOLVER_DIR, "beam_search.py"),
    ]
    mtimes = [os.path.getmtime(p) for p in watch if os.path.isfile(p)]
    return max(mtimes) if mtimes else 0.0


def _pause_on_error() -> None:
    if sys.stdin and sys.stdin.isatty():
        try:
            input("\n按回车键关闭窗口...")
        except EOFError:
            pass


def main() -> int:
    ap = argparse.ArgumentParser(description="Analyze (if needed) and open the latest TskAnalyzer HTML report.")
    ap.add_argument("--objective", choices=["total_war", "max_damage", "fastest_clear"], default="total_war")
    ap.add_argument("--force", action="store_true", help="Always re-run analysis even if cached HTML is up to date")
    ap.add_argument("--no-open", action="store_true", help="Do not launch browser (for verification)")
    args = ap.parse_args()

    latest_log = _find_latest_log()
    if not latest_log:
        print(f"[ERR] 未在以下目录找到任何战斗日志：\n  {LOGS_DIR}")
        _pause_on_error()
        return 1

    stem = os.path.splitext(os.path.basename(latest_log))[0]
    html_path = os.path.join(REPORTS_DIR, f"{stem}_{args.objective}.html")
    plan_path = os.path.join(PLANS_DIR, f"{stem}_plan.json")

    need_run = args.force or (not os.path.isfile(html_path))
    if not need_run:
        html_mtime = os.path.getmtime(html_path)
        plan_mtime = os.path.getmtime(plan_path) if os.path.isfile(plan_path) else 0.0
        if html_mtime < os.path.getmtime(latest_log) or html_mtime < _latest_code_mtime() or html_mtime < plan_mtime:
            need_run = True

    if need_run:
        print(f"[TskAnalyzer] 正在分析最近一场战斗：{os.path.basename(latest_log)} ...")
        cmd = [
            sys.executable,
            TSK_REPLAY,
            "--input",
            latest_log,
            "--objective",
            args.objective,
            "--format",
            "all",
        ]
        res = subprocess.run(cmd, cwd=ROOT)
        if res.returncode != 0 or not os.path.isfile(html_path):
            print(f"[ERR] 报告生成失败 (exit={res.returncode})。")
            _pause_on_error()
            return res.returncode or 1
    else:
        print(f"[TskAnalyzer] 最近报告已是最新：{os.path.basename(html_path)}")

    print(f"[OPEN] {html_path}")
    if not args.no_open:
        try:
            os.startfile(html_path)  # type: ignore[attr-defined]
        except Exception:
            webbrowser.open("file:///" + html_path.replace("\\", "/"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
