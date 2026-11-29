#!/usr/bin/env python3
"""
Root CLI entrypoint for Twinkle Star Knights post-battle replay & optimal-strategy solver
(mirrors dpsmeter_analyze.py in rlyehshoujotaix_cl).

Examples:
  python tsk_replay.py --list
  python tsk_replay.py --latest
  python tsk_replay.py --latest --format all --objective fastest_clear --beam 32
  python tsk_replay.py --input BepInEx/plugins/TskAnalyzer/logs/B-261129-180000-0001.jsonl --format html
"""

import argparse
import glob
import json
import os
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
SOLVER_DIR = os.path.join(ROOT, "_tskm_work", "sim-solver")
LOGS_DIR = os.path.join(ROOT, "BepInEx", "plugins", "TskAnalyzer", "logs")
REPORTS_DIR = os.path.join(ROOT, "BepInEx", "plugins", "TskAnalyzer", "reports")

sys.path.insert(0, SOLVER_DIR)
from html_report import render_html_report  # noqa: E402
from reconcile_replay import analyze_battle_file, render_markdown_report  # noqa: E402


def list_battle_logs() -> list[str]:
    if not os.path.isdir(LOGS_DIR):
        return []
    files = [
        f
        for f in glob.glob(os.path.join(LOGS_DIR, "B-*.jsonl"))
        if os.path.isfile(f) and os.path.getsize(f) > 0
    ]
    files.sort(key=os.path.getmtime, reverse=True)
    return files


def main() -> int:
    ap = argparse.ArgumentParser(description="TskAnalyzer post-battle optimal-strategy replay tool")
    ap.add_argument("target", nargs="?", default="", help="Battle .jsonl path or BattleRef prefix")
    ap.add_argument("--input", dest="input_path", default="", help="Explicit path to battle .jsonl file")
    ap.add_argument("--list", action="store_true", help="List recorded battles")
    ap.add_argument("--latest", action="store_true", help="Analyze the most recent battle log")
    ap.add_argument("--objective", choices=["total_war", "max_damage", "fastest_clear"], default="total_war")
    ap.add_argument("--format", choices=["md", "json", "html", "all"], default="all", help="Output report format(s)")
    ap.add_argument("--out-dir", default="", help="Override output directory for reports")
    ap.add_argument("--beam", type=int, default=24)
    ap.add_argument("--max-steps", type=int, default=45)
    ap.add_argument("--base-ct", choices=["avg", "min", "max"], default="avg")
    args = ap.parse_args()

    if args.list:
        files = list_battle_logs()
        if not files:
            print(f"[LIST] no battle logs found in {LOGS_DIR}")
            return 0
        for idx, f in enumerate(files[:30], 1):
            print(f"  {idx:2d}. {os.path.basename(f)} ({os.path.getsize(f)} bytes)")
        return 0

    path = args.input_path or args.target
    if args.latest or not path:
        files = list_battle_logs()
        if not files:
            print(f"[ERR] no battle logs found in {LOGS_DIR}. Play a battle first or pass a .jsonl file path.")
            return 1
        path = files[0]
    elif not os.path.exists(path):
        cand = os.path.join(LOGS_DIR, path if path.endswith(".jsonl") else path + ".jsonl")
        if os.path.exists(cand):
            path = cand

    if not os.path.exists(path):
        print(f"[ERR] file not found: {path}")
        return 1

    out_dir = args.out_dir or REPORTS_DIR
    os.makedirs(out_dir, exist_ok=True)
    report = analyze_battle_file(
        path,
        objective=args.objective,
        beam_width=args.beam,
        max_decisions=args.max_steps,
        base_ct_mode=args.base_ct,
    )

    stem = os.path.splitext(os.path.basename(path))[0]
    written: list[str] = []
    if args.format in ("md", "all"):
        md_path = os.path.join(out_dir, f"{stem}_{args.objective}.md")
        with open(md_path, "w", encoding="utf-8") as fh:
            fh.write(render_markdown_report(report))
        written.append(md_path)
    if args.format in ("json", "all"):
        json_path = os.path.join(out_dir, f"{stem}_{args.objective}.json")
        with open(json_path, "w", encoding="utf-8") as fh:
            json.dump(report, fh, ensure_ascii=False, indent=2)
        written.append(json_path)
    if args.format in ("html", "all"):
        html_path = os.path.join(out_dir, f"{stem}_{args.objective}.html")
        with open(html_path, "w", encoding="utf-8") as fh:
            fh.write(render_html_report(report))
        written.append(html_path)

    rec = report["reconcile"]
    cal = report.get("calibration", {})
    act = report["actual_replay"]
    opt = report["optimal_strategy"]
    print(f"[OK] battle={report['battle_ref']} obj={args.objective} nodes={opt['explored_nodes']}")
    print(f"[RECONCILE] segs={rec['total_segments']} exact={rec['exact_matches']} drift={rec['max_cs_py_drift']*100:.4f}% residual_hp={rec['cs_residual_hp']} cal_err={cal.get('total_dmg_rel_err',0)*100:.2f}%")
    print(f"[ACTUAL ] res={act['result']} ct={act['end_ct']} dmg={act['total_damage']} max_turn={act['max_turn_damage']} ok={act['overkill']} score={act['total_war_score']}")
    print(f"[OPTIMAL] res={opt['result']} ct={opt['end_ct']} dmg={opt['total_damage']} max_turn={opt['max_turn_damage']} ok={opt['overkill']} score={opt['total_war_score']} gain={opt['score_gain']:+.2f}")
    print(f"[MISTAKES] count={len(report.get('mistakes', []))}")
    for w in written:
        print(f"[REPORT ] {w}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
