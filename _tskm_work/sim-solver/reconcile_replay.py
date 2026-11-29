"""
Post-battle JSONL reconciler & optimal-strategy replay analyzer ("实战操作轴 vs 最优解操作轴").
1. Parses a TskAnalyzer .jsonl battle file.
2. Reconciles logged damage_segment records against Python A-I mechanics (<0.1% cross-check vs C#).
3. Runs Beam Search under the same initial state and recorded sampled_base_ct RNG.
4. Outputs a structured comparison report (Markdown + JSON) highlighting exact turn-by-turn
   strategy improvements.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Dict, List, Optional, Tuple

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from beam_search import BeamSearchResult, run_beam_search
from engine import (
    ActionDecision,
    BattleState,
    apply_player_decision,
    build_initial_state_from_jsonl,
    step_until_player_decision,
)
from mechanics import (
    DamageBrackets,
    EXPECTED_ROLL,
    compute_damage,
    compute_total_war_max_dmg_score,
    compute_total_war_overkill_score,
)


def load_jsonl(path: str) -> List[dict]:
    events: List[dict] = []
    with open(path, "r", encoding="utf-8") as fh:
        for idx, line in enumerate(fh, 1):
            line = line.strip()
            if not line:
                continue
            try:
                events.append(json.loads(line))
            except json.JSONDecodeError as ex:
                raise ValueError(f"Invalid JSON at {path}:{idx}: {ex}") from ex
    return events


def reconcile_logged_segments(events: List[dict]) -> dict:
    """Verify every logged damage_segment against Python's A-I bracket kernel."""
    segs = [e for e in events if e.get("type") == "damage_segment"]
    summary = next((e for e in reversed(events) if e.get("type") == "battle_summary"), None)

    checked = 0
    max_cs_py_drift = 0.0
    max_obs_err = 0.0
    exact = 0
    approx = 0
    unexplained = 0

    for seg in segs:
        atk = float(seg.get("battle_atk", 0) or 0)
        dmg = int(seg.get("damage", 0) or 0)
        br = seg.get("brackets", {})
        if atk <= 0 or dmg <= 0 or not br:
            continue
        b = DamageBrackets(
            A=float(br.get("A", 1.0)),
            B=float(br.get("B", 1.0)),
            C=float(br.get("C", 1.0)),
            D=float(br.get("D", 1.0)),
            E=float(br.get("E", 1.0)),
            F=float(br.get("F", 1.0)),
            G=float(br.get("G", 1.0)),
            H=float(br.get("H", 1.0)),
            I=float(br.get("I", 1.0)),
        )
        py_theory = 1.0 * EXPECTED_ROLL if b.I <= 1e-9 else (atk * b.product() * EXPECTED_ROLL)
        cs_theory = float(seg.get("theory", 0) or 0)
        if cs_theory > 0:
            drift = abs(py_theory - cs_theory) / cs_theory
            max_cs_py_drift = max(max_cs_py_drift, drift)
        obs_err = abs(dmg - py_theory) / py_theory if py_theory > 0 else 0.0
        max_obs_err = max(max_obs_err, obs_err)
        checked += 1
        if obs_err <= 0.012:
            exact += 1
        elif obs_err <= 0.05:
            approx += 1
        else:
            unexplained += 1

    rec_cs = (summary or {}).get("reconcile", {})
    return {
        "total_segments": len(segs),
        "checked_segments": checked,
        "exact_matches": exact,
        "approx_matches": approx,
        "unexplained": unexplained,
        "max_cs_py_drift": max_cs_py_drift,
        "max_obs_rel_err": max_obs_err,
        "cs_residual_hp": int(rec_cs.get("residual_hp", 0) or 0),
        "cs_enemy_hp_drop": int(rec_cs.get("enemy_hp_drop", 0) or 0),
    }


def extract_actual_decisions(events: List[dict]) -> List[ActionDecision]:
    """Fold raw action_commit events (SelectCommand + UseExSkill) into per-CT ActionDecision items."""
    commits = [e for e in events if e.get("type") == "action_commit"]
    # Deduplicate updated seq entries (OnDeployNote emits updated action_commit with sampled_base_ct)
    by_seq: Dict[int, dict] = {}
    for c in commits:
        seq = int(c.get("seq", 0))
        by_seq[seq] = c
    ordered = [by_seq[k] for k in sorted(by_seq.keys())]

    decisions: List[ActionDecision] = []
    for c in ordered:
        cmd = str(c.get("command", ""))
        ct = int(c.get("ct", 0))
        ldr = int(c.get("leader_slot", 0))
        tgt = int(c.get("target_slot", 0))
        if cmd in ("Attack", "Charge", "Unison"):
            kind = "ATTACK" if cmd == "Attack" else ("CHARGE" if cmd == "Charge" else "UNISON_WAIT")
            decisions.append(ActionDecision(ct=ct, kind=kind, leader_slot=ldr, target_slot=tgt, ex_choices={}))
        elif cmd in ("Ex1", "Ex2"):
            ex_idx = 2 if cmd == "Ex2" else 1
            if decisions and decisions[-1].kind == "ATTACK" and abs(decisions[-1].ct - ct) <= 1:
                decisions[-1].ex_choices[ldr] = ex_idx
            else:
                decisions.append(ActionDecision(ct=ct, kind="ATTACK", leader_slot=ldr, target_slot=tgt, ex_choices={ldr: ex_idx}))
    return decisions


def replay_actual_timeline(
    initial_state: BattleState,
    actual_decisions: List[ActionDecision],
    recorded_base_cts: List[int],
    base_ct_mode: str = "avg",
) -> BattleState:
    st = initial_state.clone()
    step_until_player_decision(st, base_ct_mode=base_ct_mode)
    for dec in actual_decisions:
        if st.done:
            break
        apply_player_decision(st, dec, recorded_base_cts=recorded_base_cts, base_ct_mode=base_ct_mode)
        step_until_player_decision(st, base_ct_mode=base_ct_mode)
    return st


def format_decision(dec: ActionDecision, unit_names: Dict[int, str]) -> str:
    ldr_name = unit_names.get(dec.leader_slot, f"Slot{dec.leader_slot + 1}")
    if dec.kind == "CHARGE":
        return f"CHARGE (L={ldr_name})"
    if dec.kind == "UNISON_WAIT":
        return f"UNISON_WAIT (L={ldr_name})"
    ex_parts = []
    for s, idx in sorted(dec.ex_choices.items()):
        if idx > 0:
            ex_parts.append(f"{unit_names.get(s, f'S{s+1}')}:EX{idx}")
    ex_str = "+" + ",".join(ex_parts) if ex_parts else "+Normal"
    return f"ATTACK{ex_str} (L={ldr_name} -> T{dec.target_slot + 1})"


def analyze_battle_file(
    jsonl_path: str,
    objective: str = "total_war",
    beam_width: int = 24,
    max_decisions: int = 45,
    base_ct_mode: str = "avg",
) -> dict:
    events = load_jsonl(jsonl_path)
    start = next((e for e in events if e.get("type") == "battle_start"), {})
    summary = next((e for e in reversed(events) if e.get("type") == "battle_summary"), {})

    rec = reconcile_logged_segments(events)
    init_state, recorded_base_cts = build_initial_state_from_jsonl(events)
    actual_decisions = extract_actual_decisions(events)
    actual_replay = replay_actual_timeline(init_state, actual_decisions, recorded_base_cts, base_ct_mode=base_ct_mode)

    beam_res: BeamSearchResult = run_beam_search(
        init_state,
        recorded_base_cts=recorded_base_cts,
        objective=objective,
        beam_width=beam_width,
        max_decisions=max_decisions,
        base_ct_mode=base_ct_mode,
    )

    unit_names = {u.slot: u.name for u in init_state.allies}

    # Build step-by-step diff between actual replay and optimal beam trajectory
    diffs = []
    opt_hist = beam_res.best_state.history
    act_hist = actual_replay.history
    n_steps = max(len(act_hist), len(opt_hist))
    for i in range(n_steps):
        a_step = act_hist[i] if i < len(act_hist) else None
        o_step = opt_hist[i] if i < len(opt_hist) else None
        a_str = format_decision(a_step.decision, unit_names) if a_step else "-"
        o_str = format_decision(o_step.decision, unit_names) if o_step else "-"
        if a_str != o_str:
            diffs.append(
                {
                    "step": i + 1,
                    "actual_ct": a_step.ct if a_step else None,
                    "actual_action": a_str,
                    "actual_dmg": a_step.damage_dealt if a_step else 0,
                    "optimal_ct": o_step.ct if o_step else None,
                    "optimal_action": o_str,
                    "optimal_dmg": o_step.damage_dealt if o_step else 0,
                    "optimal_note": o_step.decision.note if o_step else "",
                }
            )

    opt = beam_res.best_state
    act_score = actual_replay.total_war_score()
    opt_score = opt.total_war_score()

    return {
        "file": os.path.basename(jsonl_path),
        "battle_ref": start.get("battle_ref", summary.get("battle_ref", "unknown")),
        "stage_name": start.get("stage_name", start.get("quest_name", "")),
        "objective": objective,
        "reconcile": rec,
        "logged_summary": {
            "result": summary.get("result", "UNKNOWN"),
            "total_player_damage": int(summary.get("total_player_damage", 0) or 0),
            "max_damage": int(summary.get("max_damage", 0) or 0),
            "max_turn_damage": int(summary.get("max_turn_damage", 0) or 0),
            "overkill": int(summary.get("overkill", 0) or 0),
            "end_ct": int(summary.get("end_ct", 0) or 0),
            "max_rush": int(summary.get("max_rush", 0) or 0),
        },
        "actual_replay": {
            "result": actual_replay.result,
            "steps": len(act_hist),
            "end_ct": actual_replay.ct,
            "remaining_ct": max(0, actual_replay.max_ct - actual_replay.ct),
            "total_damage": actual_replay.total_player_damage,
            "max_turn_damage": actual_replay.max_turn_damage,
            "max_single_hit": actual_replay.max_single_hit,
            "overkill": actual_replay.overkill_damage,
            "max_rush": actual_replay.max_rush,
            "total_war_score": round(act_score, 2),
            "timeline": [
                {
                    "step": idx + 1,
                    "ct": s.ct,
                    "action": format_decision(s.decision, unit_names),
                    "dmg": s.damage_dealt,
                    "rush": s.rush_after,
                    "ex": s.ex_after,
                }
                for idx, s in enumerate(act_hist)
            ],
        },
        "optimal_strategy": {
            "result": opt.result,
            "steps": len(opt_hist),
            "explored_nodes": beam_res.explored_nodes,
            "beam_width": beam_res.beam_width,
            "end_ct": opt.ct,
            "remaining_ct": max(0, opt.max_ct - opt.ct),
            "total_damage": opt.total_player_damage,
            "max_turn_damage": opt.max_turn_damage,
            "max_single_hit": opt.max_single_hit,
            "overkill": opt.overkill_damage,
            "max_rush": opt.max_rush,
            "total_war_score": round(opt_score, 2),
            "score_gain": round(opt_score - act_score, 2),
            "damage_gain": opt.total_player_damage - actual_replay.total_player_damage,
            "timeline": [
                {
                    "step": idx + 1,
                    "ct": s.ct,
                    "action": format_decision(s.decision, unit_names),
                    "note": s.decision.note,
                    "dmg": s.damage_dealt,
                    "rush": s.rush_after,
                    "ex": s.ex_after,
                }
                for idx, s in enumerate(opt_hist)
            ],
        },
        "divergences": diffs,
    }


def render_markdown_report(report: dict) -> str:
    rec = report["reconcile"]
    act = report["actual_replay"]
    opt = report["optimal_strategy"]
    lines = [
        f"# 战后最优策略复盘报告 — {report['battle_ref']} ({report['stage_name'] or report['file']})",
        "",
        f"- **优化目标**: `{report['objective']}` (Beam Width = `{opt['beam_width']}`, 搜索节点 = `{opt['explored_nodes']}`)",
        f"- **对账校验**: 段数={rec['total_segments']}, 精确={rec['exact_matches']}, 近似={rec['approx_matches']}, 未解={rec['unexplained']}, C#/Python公式漂移={rec['max_cs_py_drift']*100:.4f}%, HP残差={rec['cs_residual_hp']}",
        "",
        "## 1. 实战模拟 vs 最优解总览",
        "",
        "| 指标 | 实战操作轴 (模拟回放) | 最优解操作轴 (Beam Search) | 提升差值 |",
        "| :--- | ---: | ---: | ---: |",
        f"| 结果 | `{act['result']}` | `{opt['result']}` | - |",
        f"| 结束 CT / 剩余 CT | {act['end_ct']} / {act['remaining_ct']} | {opt['end_ct']} / {opt['remaining_ct']} | {opt['remaining_ct'] - act['remaining_ct']:+d} CT |",
        f"| 总伤害 | {act['total_damage']:,} | {opt['total_damage']:,} | {opt['damage_gain']:+,} |",
        f"| 最大单回合伤害 | {act['max_turn_damage']:,} | {opt['max_turn_damage']:,} | {opt['max_turn_damage'] - act['max_turn_damage']:+,} |",
        f"| Overkill | {act['overkill']:,} | {opt['overkill']:,} | {opt['overkill'] - act['overkill']:+,} |",
        f"| 最大 RUSH | {act['max_rush']} | {opt['max_rush']} | {opt['max_rush'] - act['max_rush']:+d} |",
        f"| 总力战估算分 | {act['total_war_score']:,.1f} | {opt['total_war_score']:,.1f} | {opt['score_gain']:+,.1f} |",
        "",
        "## 2. 关键决策分歧点（实战 vs 最优建议）",
        "",
    ]

    if not report["divergences"]:
        lines.append("> 实战操作轴与当前束搜索最优解完全一致！")
    else:
        lines.append("| 步数 | 实战 CT & 操作 | 实战当步伤 | 最优 CT & 建议操作 | 最优当步伤 |")
        lines.append("| ---: | :--- | ---: | :--- | ---: |")
        for d in report["divergences"][:20]:
            act_cell = f"CT {d['actual_ct']}: {d['actual_action']}" if d["actual_ct"] is not None else "-"
            opt_cell = f"CT {d['optimal_ct']}: {d['optimal_action']}" if d["optimal_ct"] is not None else "-"
            lines.append(f"| #{d['step']} | {act_cell} | {d['actual_dmg']:,} | {opt_cell} | {d['optimal_dmg']:,} |")

    lines.extend(["", "## 3. 最优解完整操作轴", "", "| 步 | CT | 指令 | 当步伤 | RUSH | 剩余EX |", "| ---: | ---: | :--- | ---: | ---: | ---: |"])
    for s in opt["timeline"]:
        lines.append(f"| {s['step']} | {s['ct']} | {s['action']} | {s['dmg']:,} | {s['rush']} | {s['ex']} |")

    return "\n".join(lines) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description="TskAnalyzer post-battle reconciler & Beam Search optimal-strategy solver")
    ap.add_argument("jsonl", help="Path to battle .jsonl file")
    ap.add_argument("--objective", choices=["total_war", "max_damage", "fastest_clear"], default="total_war")
    ap.add_argument("--beam", type=int, default=24)
    ap.add_argument("--max-steps", type=int, default=45)
    ap.add_argument("--base-ct", choices=["avg", "min", "max"], default="avg")
    ap.add_argument("--out-md", default="", help="Write Markdown report to this path")
    ap.add_argument("--out-json", default="", help="Write JSON report to this path")
    args = ap.parse_args()

    report = analyze_battle_file(
        args.jsonl,
        objective=args.objective,
        beam_width=args.beam,
        max_decisions=args.max_steps,
        base_ct_mode=args.base_ct,
    )

    if args.out_md:
        with open(args.out_md, "w", encoding="utf-8") as fh:
            fh.write(render_markdown_report(report))
    if args.out_json:
        with open(args.out_json, "w", encoding="utf-8") as fh:
            json.dump(report, fh, ensure_ascii=False, indent=2)

    # Strictly ASCII console summary (Windows GBK console safe!)
    rec = report["reconcile"]
    act = report["actual_replay"]
    opt = report["optimal_strategy"]
    print(f"[REPLAY] ref={report['battle_ref']} obj={report['objective']} beam={opt['beam_width']} nodes={opt['explored_nodes']}")
    print(f"[RECONCILE] segs={rec['total_segments']} exact={rec['exact_matches']} drift={rec['max_cs_py_drift']*100:.4f}% residual_hp={rec['cs_residual_hp']}")
    print(f"[ACTUAL ] result={act['result']} ct={act['end_ct']} dmg={act['total_damage']} max_turn={act['max_turn_damage']} ok={act['overkill']} tw_score={act['total_war_score']}")
    print(f"[OPTIMAL] result={opt['result']} ct={opt['end_ct']} dmg={opt['total_damage']} max_turn={opt['max_turn_damage']} ok={opt['overkill']} tw_score={opt['total_war_score']} gain={opt['score_gain']:+.2f}")
    print(f"[DIFFS  ] count={len(report['divergences'])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
