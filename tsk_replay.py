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
from ct_table import export_ct_table_csv  # noqa: E402
from html_report import render_html_report  # noqa: E402
from reconcile_replay import _rows_from_dicts, analyze_battle_file, render_markdown_report  # noqa: E402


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
    ap.add_argument("--format", choices=["md", "json", "html", "csv", "all"], default="all", help="Output report format(s)")
    ap.add_argument("--out-dir", default="", help="Override output directory for reports")
    ap.add_argument("--beam", type=int, default=24)
    ap.add_argument("--max-steps", type=int, default=0, help="Max solver steps (0 = adaptive max(45, int(max_ct*1.6)))")
    ap.add_argument("--base-ct", choices=["avg", "min", "max"], default="avg")
    ap.add_argument("--mode", choices=["greedy", "safe"], default="greedy", help="greedy=max score, safe=robust P10 floor")
    ap.add_argument("--pin-until-ct", type=int, default=0, help="Lock actual decisions up to CT N, optimize after CT N")
    ap.add_argument("--force-min-ct", action="store_true", help="What-If: assume all allies roll minCT (100%% fastest-CT lock)")
    ap.add_argument("--plan", default="", help="Optional AI/analyst adjustment plan JSON path")
    ap.add_argument("--no-plan", action="store_true", help="Ignore auto-discovered plans/<battle_ref>_plan.json")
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
        pin_until_ct=args.pin_until_ct,
        force_min_ct=args.force_min_ct,
        mode=args.mode,
        plan_path=args.plan,
        auto_plan=not args.no_plan,
    )

    stem = os.path.splitext(os.path.basename(path))[0]
    suffix = args.objective
    if args.mode == "safe":
        suffix += "_safe"
    if args.pin_until_ct > 0:
        suffix += f"_pin{args.pin_until_ct}"
    if args.force_min_ct:
        suffix += "_minct"
    written: list[str] = []
    if args.format in ("md", "all"):
        md_path = os.path.join(out_dir, f"{stem}_{suffix}.md")
        with open(md_path, "w", encoding="utf-8") as fh:
            fh.write(render_markdown_report(report))
        written.append(md_path)
    if args.format in ("json", "all"):
        json_path = os.path.join(out_dir, f"{stem}_{suffix}.json")
        with open(json_path, "w", encoding="utf-8") as fh:
            json.dump(report, fh, ensure_ascii=False, indent=2)
        written.append(json_path)
    if args.format in ("html", "all"):
        html_path = os.path.join(out_dir, f"{stem}_{suffix}.html")
        with open(html_path, "w", encoding="utf-8") as fh:
            fh.write(render_html_report(report))
        written.append(html_path)
    if args.format in ("csv", "all"):
        ct_tables = report.get("ct_tables") or {}
        u_names = ct_tables.get("unit_names") or []
        if u_names:
            act_csv = os.path.join(out_dir, f"{stem}_{suffix}_actual_ct.csv")
            opt_csv = os.path.join(out_dir, f"{stem}_{suffix}_optimal_ct.csv")
            export_ct_table_csv(_rows_from_dicts(ct_tables.get("actual_rows") or []), u_names, act_csv)
            export_ct_table_csv(_rows_from_dicts(ct_tables.get("optimal_rows") or []), u_names, opt_csv)
            written.extend([act_csv, opt_csv])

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
