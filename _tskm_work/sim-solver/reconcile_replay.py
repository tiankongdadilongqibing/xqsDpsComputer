"""
Post-battle JSONL reconciler, per-tick calibration gate, & optimal-strategy replay analyzer
("实战操作轴 vs 最优解操作轴").
1. Parses a TskAnalyzer .jsonl battle file via roster_loader + skill_interpreter.
2. Reconciles logged damage_segment records against Python A-I mechanics (<0.1% cross-check vs C#).
3. Drives engine.py with recorded action_commit & return_ct streams to compute per-tick calibration:
     total_dmg_rel_err, max_seg_rel_err, ct_mismatch_count, ex_mismatch_count, unmodeled_effects[].
4. Runs Beam Search under the same initial state and recorded RNG to produce comparative reports.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Dict, List, Optional, Tuple

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from beam_search import BeamSearchResult, evaluate_plan_robustness, run_beam_search
from ct_table import (
    CtCell,
    CtRow,
    build_ct_comparison_bundle,
    export_ct_table_csv,
    render_compact_chart,
    render_ct_table_markdown,
)
from ex_audit import audit_ex_allocation
from plan_adjuster import apply_plan_adjustments, default_plan_path, load_plan_file
from engine import (
    ActionDecision,
    BattleState,
    apply_player_decision,
    build_state_from_roster,
    extract_recorded_ct_streams,
    step_until_player_decision,
)
from mechanics import DamageBrackets, EXPECTED_ROLL
from roster_loader import load_roster_from_events
from skill_interpreter import audit_skill_effects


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
    first_drift_seg: Optional[dict] = None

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
            if first_drift_seg is None:
                first_drift_seg = {
                    "ct": int(seg.get("ct", 0)),
                    "attacker": seg.get("attacker", ""),
                    "hit_kind": seg.get("hit_kind", ""),
                    "observed_dmg": dmg,
                    "theory_dmg": round(py_theory, 1),
                    "rel_err": round(obs_err, 4),
                    "brackets": br,
                }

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
        "first_drift_segment": first_drift_seg,
    }


def extract_actual_decisions(events: List[dict]) -> List[ActionDecision]:
    """Fold raw player action_commit events (SelectCommand + UseExSkill) into per-CT ActionDecision items."""
    commits = [
        e for e in events
        if e.get("type") == "action_commit" and e.get("is_player", True) and str(e.get("command", "")) != "EnemyDeploy"
    ]
    by_seq: Dict[int, dict] = {}
    for c in commits:
        seq = int(c.get("seq", 0))
        by_seq[seq] = c
    ordered = [by_seq[k] for k in sorted(by_seq.keys())]

    decisions: List[ActionDecision] = []
    pending_sisters: List[int] = []
    for c in ordered:
        cmd = str(c.get("command", ""))
        ct = int(c.get("ct", 0))
        ldr = int(c.get("leader_slot", 0))
        tgt = int(c.get("target_slot", 0))
        actors = [int(a) for a in (c.get("actors", []) or []) if isinstance(a, int)]
        ret_cts = [int(r) for r in (c.get("return_ct", []) or []) if isinstance(r, int) and r > 0]
        if cmd == "Sister":
            if decisions and decisions[-1].kind == "ATTACK" and decisions[-1].ct == ct:
                decisions[-1].sister_triggers.append(ldr)
            else:
                pending_sisters.append(ldr)
            continue
        if cmd in ("Attack", "Charge", "Unison"):
            kind = "ATTACK" if cmd == "Attack" else ("CHARGE" if cmd == "Charge" else "UNISON_WAIT")
            dec = ActionDecision(
                ct=ct,
                kind=kind,
                leader_slot=ldr,
                target_slot=tgt,
                ex_choices={},
                logged_actors=actors,
                sister_triggers=list(pending_sisters) if kind == "ATTACK" else [],
            )
            if kind == "ATTACK":
                pending_sisters.clear()
            if actors and len(ret_cts) == len(actors):
                for sl, rc in zip(sorted(actors), ret_cts):
                    dec.recorded_return_cts[sl] = rc
            decisions.append(dec)
        elif cmd in ("Ex1", "Ex2"):
            ex_idx = 2 if cmd == "Ex2" else 1
            sid = int(c.get("skill_id", 0) or 0)
            aname = str(c.get("actor_name", "") or "")
            sname = aname.split(":", 1)[1].strip() if ":" in aname else ""
            acost = c.get("actual_ex_cost")
            if decisions and decisions[-1].kind == "ATTACK" and abs(decisions[-1].ct - ct) <= 1:
                dec = decisions[-1]
            else:
                dec = ActionDecision(ct=ct, kind="ATTACK", leader_slot=ldr, target_slot=tgt, ex_choices={}, logged_actors=actors)
                decisions.append(dec)
            dec.ex_choices[ldr] = ex_idx
            if sid > 0:
                dec.ex_skill_ids[ldr] = sid
            if sname:
                dec.ex_skill_names[ldr] = sname
            if acost is not None and int(acost) >= 0:
                dec.ex_costs[ldr] = int(acost)
            # Attach return_ct recorded on the trailing Ex commit (game logs SetMoveBack in slot order 0..4)
            if ret_cts and dec.logged_actors and len(ret_cts) == len(dec.logged_actors):
                for sl, rc in zip(sorted(dec.logged_actors), ret_cts):
                    dec.recorded_return_cts[sl] = rc
            elif len(ret_cts) == 1 and len(dec.logged_actors) <= 1:
                dec.recorded_return_cts[ldr] = ret_cts[0]
    return decisions


def replay_actual_timeline(
    initial_state: BattleState,
    actual_decisions: List[ActionDecision],
    recorded_base_cts: List[int],
    base_ct_mode: str = "avg",
    recorded_return_cts: Optional[List[int]] = None,
    recorded_enemy_return_cts: Optional[List[int]] = None,
) -> BattleState:
    st = initial_state.clone()
    step_until_player_decision(st, base_ct_mode=base_ct_mode, recorded_enemy_return_cts=recorded_enemy_return_cts)
    for dec in actual_decisions:
        if st.done:
            break
        apply_player_decision(
            st,
            dec,
            recorded_base_cts=recorded_base_cts,
            base_ct_mode=base_ct_mode,
            recorded_return_cts=recorded_return_cts,
        )
        step_until_player_decision(st, base_ct_mode=base_ct_mode, recorded_enemy_return_cts=recorded_enemy_return_cts)
    return st


def compute_tick_calibration(
    events: List[dict],
    actual_decisions: List[ActionDecision],
    actual_replay: BattleState,
    rec: dict,
    unmodeled: list,
) -> dict:
    """Compare simulated actual_replay trajectory against logged action_commit / tick_snapshot / summary."""
    summary = next((e for e in reversed(events) if e.get("type") == "battle_summary"), {}) or {}
    logged_total_dmg = int(summary.get("total_player_damage", 0) or 0)
    if logged_total_dmg <= 0:
        logged_total_dmg = sum(
            int(e.get("damage", 0) or 0)
            for e in events
            if e.get("type") == "damage_segment" and e.get("attacker_is_player", True)
        )

    sim_total_dmg = actual_replay.total_player_damage
    if logged_total_dmg > 0:
        total_dmg_rel_err = abs(sim_total_dmg - logged_total_dmg) / float(logged_total_dmg)
    else:
        total_dmg_rel_err = 0.0

    # Compare per-decision CT alignment & EX alignment
    commits_by_seq: Dict[int, dict] = {}
    for e in events:
        if e.get("type") == "action_commit" and e.get("is_player", True) and str(e.get("command", "")) in ("Attack", "Charge", "Unison"):
            commits_by_seq[int(e.get("seq", 0))] = e
    logged_commits = [commits_by_seq[k] for k in sorted(commits_by_seq.keys())]

    ct_mismatch_count = 0
    ex_mismatch_count = 0
    first_ct_drift: Optional[dict] = None
    first_ex_drift: Optional[dict] = None

    for idx, step in enumerate(actual_replay.history):
        if idx < len(actual_decisions):
            expected_ct = actual_decisions[idx].ct
            if expected_ct > 0 and step.ct != expected_ct:
                ct_mismatch_count += 1
                if first_ct_drift is None:
                    first_ct_drift = {"step": idx + 1, "logged_ct": expected_ct, "sim_ct": step.ct, "action": step.decision.kind}
        if idx < len(logged_commits):
            logged_ex_before = logged_commits[idx].get("player_ex_before")
            if logged_ex_before is not None and int(logged_ex_before) > 0:
                if abs(step.ex_before - int(logged_ex_before)) > 2:
                    ex_mismatch_count += 1
                    if first_ex_drift is None:
                        first_ex_drift = {"step": idx + 1, "ct": step.ct, "logged_ex": int(logged_ex_before), "sim_ex": step.ex_before}

    unmodeled_dicts = [
        {
            "unit": u.unit_name,
            "skill_id": u.skill_id,
            "skill": u.skill_name,
            "effect_type": u.effect_type,
            "v1": u.v1,
            "target": u.target,
        }
        for u in unmodeled
    ]
    tier = "L1" if len(unmodeled_dicts) == 0 else "L2"
    l1_pass = (total_dmg_rel_err < 0.01) and (ct_mismatch_count == 0)

    return {
        "tier": tier,
        "l1_gate_pass": l1_pass,
        "logged_total_damage": logged_total_dmg,
        "sim_total_damage": sim_total_dmg,
        "total_dmg_rel_err": round(total_dmg_rel_err, 6),
        "max_seg_rel_err": round(float(rec.get("max_obs_rel_err", 0.0)), 6),
        "ct_mismatch_count": ct_mismatch_count,
        "ex_mismatch_count": ex_mismatch_count,
        "first_ct_drift": first_ct_drift,
        "first_ex_drift": first_ex_drift,
        "first_drift_segment": rec.get("first_drift_segment"),
        "unmodeled_effects": unmodeled_dicts,
    }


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


def _serialize_timeline(hist, unit_names: Dict[int, str], include_note: bool = False) -> List[dict]:
    out = []
    for idx, s in enumerate(hist):
        item = {
            "step": idx + 1,
            "ct": s.ct,
            "wave": s.wave,
            "action": format_decision(s.decision, unit_names),
            "kind": s.decision.kind,
            "leader_slot": s.decision.leader_slot,
            "actor_slots": list(s.actor_slots),
            "dmg": s.damage_dealt,
            "rush": s.rush_after,
            "ex_before": s.ex_before,
            "ex": s.ex_after,
            "ex_overflow": s.ex_overflow,
            "enemy_hp_after": s.enemy_hp_after,
            "return_cts": dict(s.return_cts),
            "active_buffs": {
                str(slot): [{"type": bt, "val": bv, "rem_ct": bct} for bt, bv, bct in blist]
                for slot, blist in s.active_buffs_summary.items()
            },
            "segments": [
                {
                    "hit_kind": sg.hit_kind,
                    "attacker": sg.attacker_name,
                    "target_slot": sg.target_slot,
                    "damage": sg.damage,
                    "rush": sg.rush,
                    "stunned": sg.target_stunned,
                    "brackets": sg.brackets,
                }
                for sg in s.segments
            ],
        }
        if include_note:
            item["note"] = s.decision.note
        out.append(item)
    return out


def analyze_battle_file(
    jsonl_path: str,
    objective: str = "total_war",
    beam_width: int = 24,
    max_decisions: int = 0,
    base_ct_mode: str = "avg",
    run_search: bool = True,
    pin_until_ct: int = 0,
    force_min_ct: bool = False,
    mode: str = "greedy",
    plan_path: str = "",
    auto_plan: bool = True,
) -> dict:
    events = load_jsonl(jsonl_path)
    start = next((e for e in reversed(events) if e.get("type") == "battle_start"), {})
    summary = next((e for e in reversed(events) if e.get("type") == "battle_summary"), {})

    rec = reconcile_logged_segments(events)
    roster = load_roster_from_events(events)
    init_state = build_state_from_roster(roster)
    p_base_cts, p_return_cts, e_return_cts = extract_recorded_ct_streams(events)
    unmodeled = audit_skill_effects(init_state.allies)

    # Adaptive max_decisions when omitted (<= 0): guarantees 30CT 1CT-loop runs are never truncated at 25 steps
    eff_max_decisions = int(max_decisions) if int(max_decisions or 0) > 0 else max(45, int(init_state.max_ct * 1.6))

    actual_decisions = extract_actual_decisions(events)
    # Use recorded return_cts when they match the decision stream for deterministic CT tracking
    actual_replay = replay_actual_timeline(
        init_state,
        actual_decisions,
        p_base_cts,
        base_ct_mode=base_ct_mode,
        recorded_return_cts=p_return_cts if p_return_cts else None,
        recorded_enemy_return_cts=e_return_cts if e_return_cts else None,
    )
    calibration = compute_tick_calibration(events, actual_decisions, actual_replay, rec, unmodeled)

    # Optional What-If fastest-CT enchantment simulation (--force-min-ct) for optimal search
    search_init_state = init_state.clone()
    search_base_ct_mode = base_ct_mode
    search_recorded_base_cts: Optional[List[int]] = p_base_cts
    if force_min_ct:
        for u in search_init_state.allies:
            u.fastest_ct_lock = True
            u.max_wt = u.min_wt
        search_base_ct_mode = "min"
        search_recorded_base_cts = None

    truncated_at_ct: Optional[int] = None
    if run_search:
        use_seed = actual_decisions if (init_state.infinite_hp or pin_until_ct > 0) else None
        beam_res: BeamSearchResult = run_beam_search(
            search_init_state,
            recorded_base_cts=search_recorded_base_cts,
            objective=objective,
            beam_width=beam_width,
            max_decisions=eff_max_decisions,
            base_ct_mode=search_base_ct_mode,
            seed_decisions=use_seed,
            pin_until_ct=pin_until_ct,
            recorded_return_cts=p_return_cts if (pin_until_ct > 0 and p_return_cts) else None,
            recorded_enemy_return_cts=e_return_cts if (pin_until_ct > 0 and e_return_cts) else None,
            mode=mode,
        )
        opt = beam_res.best_state
        truncated_at_ct = beam_res.truncated_at_ct
        if not force_min_ct and mode != "safe":
            if objective == "total_war" and actual_replay.total_war_score() > opt.total_war_score() and actual_replay.total_player_damage > opt.total_player_damage:
                opt = actual_replay
            elif objective == "max_damage" and actual_replay.total_player_damage > opt.total_player_damage:
                opt = actual_replay
        explored_nodes = beam_res.explored_nodes
        tt_pruned = beam_res.tt_pruned
        eff_beam_w = beam_res.beam_width
        safe_rerank_status = beam_res.safe_rerank_status

        # Optional AI / Analyst post-search adjustment plan (--plan or auto-discovered plans/<battle_ref>_plan.json)
        plan_adjustment: Optional[dict] = None
        resolved_plan_path = plan_path.strip() if plan_path else ""
        if not resolved_plan_path and auto_plan and pin_until_ct == 0 and not force_min_ct and mode == "greedy":
            bref = str(start.get("battle_ref", summary.get("battle_ref", "")) or "")
            if bref:
                cand_plan = default_plan_path(bref, jsonl_path)
                if os.path.isfile(cand_plan):
                    resolved_plan_path = cand_plan
        if resolved_plan_path and os.path.isfile(resolved_plan_path):
            plan_spec = load_plan_file(resolved_plan_path)
            opt, plan_adjustment = apply_plan_adjustments(
                plan_spec=plan_spec,
                initial_state=search_init_state,
                actual_decisions=actual_decisions,
                beam_state=opt,
                recorded_base_cts=search_recorded_base_cts,
                base_ct_mode=search_base_ct_mode,
                recorded_return_cts=p_return_cts if p_return_cts else None,
                recorded_enemy_return_cts=e_return_cts if e_return_cts else None,
            )
            plan_adjustment["plan_file"] = os.path.basename(resolved_plan_path)
            truncated_at_ct = None

        robustness = evaluate_plan_robustness(
            search_init_state,
            [h.decision for h in opt.history],
            objective=objective,
            trials=20,
        )
    else:
        opt = actual_replay
        explored_nodes = 0
        tt_pruned = 0
        eff_beam_w = 0
        safe_rerank_status = ""
        robustness = None
        plan_adjustment = None

    unit_names = {u.slot: u.name for u in init_state.allies}

    # Build step-by-step diff between actual replay and optimal beam trajectory
    diffs = []
    opt_hist = opt.history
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

    act_score = actual_replay.total_war_score()
    opt_score = opt.total_war_score()

    # Optional diagnostics hook (WP-2 Task 2.1) & generic EX allocation audit
    mistakes = []
    try:
        from diagnostics import analyze_mistakes
        mistakes = analyze_mistakes(init_state, actual_replay, opt)
    except ImportError:
        mistakes = []
    ex_audit = audit_ex_allocation(events)

    # WP-5 Single Table Model: unified dual per-CT 5-character tables + minimal edits + confidence gate
    ct_bundle = build_ct_comparison_bundle(
        events=events,
        initial_state=init_state,
        actual_decisions=actual_decisions,
        actual_replay=actual_replay,
        optimal_state=opt,
        calibration=calibration,
        robustness=robustness,
        recorded_base_cts=p_base_cts,
        base_ct_mode=base_ct_mode,
        recorded_return_cts=p_return_cts if p_return_cts else None,
        recorded_enemy_return_cts=e_return_cts if e_return_cts else None,
        objective=objective,
        optimal_truncated_at_ct=truncated_at_ct,
        pin_until_ct=pin_until_ct,
        mode=mode,
        force_min_ct=force_min_ct,
        run_minimal_edits=run_search,
    )

    return {
        "file": os.path.basename(jsonl_path),
        "battle_ref": start.get("battle_ref", summary.get("battle_ref", "unknown")),
        "stage_name": start.get("stage_name", start.get("quest_name", "")),
        "objective": objective,
        "mode": mode,
        "pin_until_ct": pin_until_ct,
        "force_min_ct": force_min_ct,
        "roster_warnings": roster.warnings,
        "reconcile": rec,
        "calibration": calibration,
        "ex_audit": ex_audit,
        "ct_tables": ct_bundle.to_dict(),
        "plan_adjustment": plan_adjustment,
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
            "total_ex_overflow": actual_replay.total_ex_overflow,
            "total_war_score": round(act_score, 2),
            "timeline": _serialize_timeline(act_hist, unit_names, include_note=False),
        },
        "optimal_strategy": {
            "result": opt.result,
            "steps": len(opt_hist),
            "explored_nodes": explored_nodes,
            "tt_pruned": tt_pruned,
            "beam_width": eff_beam_w,
            "safe_rerank_status": safe_rerank_status,
            "robustness": robustness,
            "truncated_at_ct": truncated_at_ct,
            "end_ct": opt.ct,
            "remaining_ct": max(0, opt.max_ct - opt.ct),
            "total_damage": opt.total_player_damage,
            "max_turn_damage": opt.max_turn_damage,
            "max_single_hit": opt.max_single_hit,
            "overkill": opt.overkill_damage,
            "max_rush": opt.max_rush,
            "total_ex_overflow": opt.total_ex_overflow,
            "total_war_score": round(opt_score, 2),
            "score_gain": round(opt_score - act_score, 2),
            "damage_gain": opt.total_player_damage - actual_replay.total_player_damage,
            "timeline": _serialize_timeline(opt_hist, unit_names, include_note=True),
        },
        "divergences": diffs,
        "mistakes": mistakes,
    }


def _rows_from_dicts(row_dicts: List[dict]) -> List[CtRow]:
    rows: List[CtRow] = []
    for r in row_dicts or []:
        cells = [
            CtCell(
                slot=int(c.get("slot", i)),
                unit_name=str(c.get("unit_name", f"S{i+1}")),
                acted=bool(c.get("acted", False)),
                is_leader=bool(c.get("is_leader", False)),
                action_kind=str(c.get("action_kind", "")),
                skill_name=str(c.get("skill_name", "")),
                is_awakening_skill=bool(c.get("is_awakening_skill", False)),
                is_ex2plus_ready=bool(c.get("is_ex2plus_ready", False)),
                entered_ex2plus=bool(c.get("entered_ex2plus", False)),
                spec_gauge=int(c.get("spec_gauge", 0) or 0),
                spec_gauge_max=int(c.get("spec_gauge_max", 0) or 0),
                return_ct=c.get("return_ct"),
                return_ct_min=c.get("return_ct_min"),
                return_ct_max=c.get("return_ct_max"),
                is_ct_locked=bool(c.get("is_ct_locked", False)),
                idle_ct_pos=c.get("idle_ct_pos"),
                idle_status=str(c.get("idle_status", "")),
                stun_ct=int(c.get("stun_ct", 0) or 0),
                unit_damage=int(c.get("unit_damage", 0) or 0),
                display=str(c.get("display", "")),
            )
            for i, c in enumerate(r.get("cells") or [])
        ]
        rows.append(
            CtRow(
                step=int(r.get("step", 0)),
                wave=int(r.get("wave", 1)),
                ct=int(r.get("ct", 0)),
                sub_beat=int(r.get("sub_beat", 0)),
                ct_label=str(r.get("ct_label", r.get("ct", 0))),
                kind=str(r.get("kind", "ATTACK")),
                leader_slot=int(r.get("leader_slot", 0)),
                actor_slots=list(r.get("actor_slots") or []),
                cells=cells,
                sisters=list(r.get("sisters") or []),
                target_slot=int(r.get("target_slot", 0)),
                target_label=str(r.get("target_label", "—")),
                ex_before=int(r.get("ex_before", 0)),
                ex_after=int(r.get("ex_after", 0)),
                ex_overflow=int(r.get("ex_overflow", 0)),
                rush_before=int(r.get("rush_before", 0)),
                rush_after=int(r.get("rush_after", 0)),
                turn_damage=int(r.get("turn_damage", 0)),
                stun_broken=bool(r.get("stun_broken", False)),
                pulled_to_1ct=bool(r.get("pulled_to_1ct", False)),
                ex2plus_entered_names=list(r.get("ex2plus_entered_names") or []),
                note=str(r.get("note", "")),
                segments=list(r.get("segments") or []),
                active_buffs=dict(r.get("active_buffs") or {}),
                return_cts=dict(r.get("return_cts") or {}),
            )
        )
    return rows


def render_markdown_report(report: dict) -> str:
    rec = report["reconcile"]
    cal = report.get("calibration", {})
    act = report["actual_replay"]
    opt = report["optimal_strategy"]
    ct_tables = report.get("ct_tables") or {}
    gate = ct_tables.get("confidence_gate") or {}
    unmodeled = cal.get("unmodeled_effects", []) or []
    rob = opt.get("robustness") or {}
    risk_str = (
        f", 高风险拍=CT {rob['highest_risk_ct']} ({rob['highest_risk_pct']:.0f}%漂移)"
        if rob.get("highest_risk_ct") is not None
        else ""
    )
    rob_str = (
        f" | 推荐轴鲁棒性: 稳健率/预期复现率 `{rob['pass_rate_pct']:.1f}%` ({rob.get('passed_trials', 0)}/{rob['trials']}组不断轴, "
        f"P10/P50/P90={rob['dmg_p10']:,}/{rob['dmg_p50']:,}/{rob['dmg_p90']:,}{risk_str})"
        if rob.get("trials")
        else ""
    )
    whatif_tags = []
    if report.get("mode") == "safe":
        whatif_tags.append("mode=`safe`(稳健最优)")
    if int(report.get("pin_until_ct", 0) or 0) > 0:
        whatif_tags.append(f"pin-until-ct=`{report['pin_until_ct']}`")
    if report.get("force_min_ct"):
        whatif_tags.append("force-min-ct=`ON`(全队最速抽签测算)")
    whatif_str = (" | What-If: " + ", ".join(whatif_tags)) if whatif_tags else ""

    lines = [
        f"# 战后最优策略复盘报告 — {report['battle_ref']} ({report['stage_name'] or report['file']})",
        "",
        f"- **优化目标**: `{report['objective']}` (Beam Width = `{opt['beam_width']}`, 搜索节点 = `{opt['explored_nodes']}`, TT去重剪枝 = `{opt.get('tt_pruned', 0)}`){whatif_str}{rob_str}",
        f"- **对账校验**: 段数={rec['total_segments']}, 精确={rec['exact_matches']}, 近似={rec['approx_matches']}, 未解={rec['unexplained']}, C#/Python公式漂移={rec['max_cs_py_drift']*100:.4f}%, HP残差={rec['cs_residual_hp']}",
        f"- **逐 Tick 校准 ({cal.get('tier', 'L1')})**: 总伤相对误差={cal.get('total_dmg_rel_err', 0.0)*100:.2f}%, CT偏差={cal.get('ct_mismatch_count', 0)}, EX偏差={cal.get('ex_mismatch_count', 0)}, 未建模词条={len(unmodeled)}",
        "",
    ]

    # 1. Confidence Gate Banner (WP-5 Suggestion #1)
    if gate:
        lvl = gate.get("level", "medium")
        alert_kind = "TIP" if lvl == "high" else ("IMPORTANT" if lvl == "medium" else "WARNING")
        lines.extend([
            f"> [!{alert_kind}]",
            f"> **{gate.get('badge', '')}**：{gate.get('message', '')}",
            "",
        ])

    if unmodeled:
        lines.extend([
            "> [!WARNING]",
            f"> **检出 {len(unmodeled)} 条未知技能词条 (`unmodeled_effects`)**：请将以下 `effect_type` 补充至 `_tskm_work/sim-solver/skill_interpreter.py` 或 `_tskm_work/sim-solver/skills/overrides.json`。",
            "",
            "| 角色 | Skill ID | 技能名 | 未知 `effect_type` | `v1` | `target` |",
            "| :--- | ---: | :--- | ---: | ---: | ---: |",
        ])
        for u in unmodeled:
            lines.append(
                f"| {u.get('unit', '')} | {u.get('skill_id', 0)} | {u.get('skill', '')} | `{u.get('effect_type', 0)}` | {u.get('v1', 0)} | {u.get('target', 0)} |"
            )
        lines.append("")

    lines.extend([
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
    ])

    # WP-5: First Divergence + Minimal Edits Top-3 + Dual Per-CT 5-Character Tables + Compact Copy-Paste Chart
    unit_names_list = ct_tables.get("unit_names") or []
    actual_ct_rows = _rows_from_dicts(ct_tables.get("actual_rows") or [])
    optimal_ct_rows = _rows_from_dicts(ct_tables.get("optimal_rows") or [])
    first_div = ct_tables.get("first_divergence")
    minimal_edits = ct_tables.get("minimal_edits") or []

    if unit_names_list and (actual_ct_rows or optimal_ct_rows):
        lines.extend(["## 1B. 首个分叉点与「最小改动提分 Top-3」", ""])
        if first_div:
            lines.extend([
                f"- **首个分叉拍**: **CT {first_div['ct']}**（第 #{first_div['step']} 拍）— {first_div['reason']}",
                f"  - 实战：`{first_div['actual_summary']}`",
                f"  - 最优：`{first_div['optimal_summary']}`",
            ])
        else:
            lines.append("- **首个分叉拍**: 实战操作轴与最优解逐拍完全一致！")
        lines.append("")

        if minimal_edits:
            lines.extend([
                "### 最小改动提分 Top-3（沿实战轴仅改单步，立即可照抄）",
                "",
                "| 排名 | CT | 改动类型 | 单步改动建议 | 预计伤害提升 | 预计总力战分差 | 尾部沿用检查 |",
                "| ---: | ---: | :--- | :--- | ---: | ---: | :--- |",
            ])
            for ed in minimal_edits:
                tw = str(ed.get("tail_warning") or "").strip()
                tail_col = f"⚠ {tw}" if tw else "✅ 无连带失配"
                lines.append(
                    f"| #{ed['rank']} | CT {ed['ct']} | `{ed['edit_type']}` | {ed['description']} | {ed['damage_gain']:+,} | {ed['score_gain']:+,.1f} | {tail_col} |"
                )
            lines.append("")

        ex2_tl = ct_tables.get("ex2plus_timeline") or {}
        act_ex2 = ex2_tl.get("actual") or {}
        opt_ex2 = ex2_tl.get("optimal") or {}
        if (act_ex2.get("total_entries", 0) or act_ex2.get("total_casts", 0)
                or opt_ex2.get("total_entries", 0) or opt_ex2.get("total_casts", 0)):
            lines.extend([
                "## 1B-2. EX2+（觉醒/特化技）进入与释放周期对照",
                "",
                f"> 实战总计进入 **{act_ex2.get('total_entries', 0)}** 次 / 释放 **{act_ex2.get('total_casts', 0)}** 次（未释放 {act_ex2.get('total_unspent', 0)} 次）；最优轴总计进入 **{opt_ex2.get('total_entries', 0)}** 次 / 释放 **{opt_ex2.get('total_casts', 0)}** 次（未释放 {opt_ex2.get('total_unspent', 0)} 次）。",
                "",
                "| 角色 | 实战 EX2+ 进入→释放周期 | 实战(进/放/未放) | 最优 EX2+ 进入→释放周期 | 最优(进/放/未放) |",
                "| :--- | :--- | :---: | :--- | :---: |",
            ])
            act_pu = {u["slot"]: u for u in (act_ex2.get("per_unit") or [])}
            opt_pu = {u["slot"]: u for u in (opt_ex2.get("per_unit") or [])}
            for sl, uname in enumerate(unit_names_list):
                au = act_pu.get(sl) or {}
                ou = opt_pu.get(sl) or {}
                a_stat = f"{au.get('entries', 0)} / {au.get('casts', 0)} / {au.get('unspent', 0)}"
                o_stat = f"{ou.get('entries', 0)} / {ou.get('casts', 0)} / {ou.get('unspent', 0)}"
                lines.append(
                    f"| {uname} | {au.get('summary', '—')} | {a_stat} | {ou.get('summary', '—')} | {o_stat} |"
                )
            lines.append("")

        hl_ct = first_div["ct"] if first_div else None
        lines.extend([
            "## 1C. 表 A：我方 5 角色逐 CT 实战操作表（Actual）",
            "",
            f"> 实录段伤合计：**{ct_tables.get('actual_total_damage', 0):,}**（与 `.jsonl` 原始 `damage_segment` 总和误差 `0`）。角标：`[L]` 队长、`⚡` 觉醒特化技、`★进EX2+` 本拍进入EX2+、`⚡就绪` EX2+待释放、`(→N🔒)` 确定落点、`★破晕`、`⚠+N` EX溢出、`🔗1CT` 拉条衔接。",
            "",
            render_ct_table_markdown(actual_ct_rows, unit_names_list, highlight_ct=hl_ct),
            "",
        ])

        trunc_ct = ct_tables.get("optimal_truncated_at_ct")
        trunc_note = f" ⚠️ 触达步数上限，于 CT {trunc_ct} 截断（可增大 `--max-steps`）。" if trunc_ct is not None else ""
        rob_banner = ""
        if rob.get("trials"):
            rob_banner = f" 预期复现率：**{rob['pass_rate_pct']:.1f}% ({rob.get('passed_trials', 0)}/{rob['trials']} 组不断轴)**"
            if rob.get("highest_risk_ct") is not None:
                rob_banner += f"，最高风险拍：**CT {rob['highest_risk_ct']} ({rob['highest_risk_pct']:.0f}% 漂移)**"
            if rob.get("pass_rate_pct", 100.0) < 70.0 and report.get("mode") != "safe":
                rob_banner += "（复现率 < 70%，可加 `--mode safe` 搜稳健轴）"
            rob_banner += "。"

        plan_adj = report.get("plan_adjustment") or None
        if plan_adj and plan_adj.get("applied"):
            bm = plan_adj.get("beam_baseline") or {}
            ar = plan_adj.get("adjusted_result") or {}
            lines.extend([
                f"## 1D. 表 B：我方 5 角色逐 CT 最优建议表（🤖 AI 调优最终版 — {plan_adj.get('title', '')}）",
                "",
                f"> **AI 分析调优说明**（基于 `{plan_adj.get('base', 'beam')}` 经引擎实测验证，文件 `{plan_adj.get('plan_file', '')}`）：{plan_adj.get('summary', '')}",
                f"> 三轨对比：实战 `{act['total_damage']:,}` (峰值 `{act['max_turn_damage']:,}`, 分 `{act['total_war_score']:,.1f}`) → 算法基线 `{bm.get('total_damage', 0):,}` (峰值 `{bm.get('max_turn_damage', 0):,}`, 分 `{bm.get('total_war_score', 0):,.1f}`) → **AI 调优版 `{ar.get('total_damage', 0):,}` (峰值 `{ar.get('max_turn_damage', 0):,}`, 分 `{ar.get('total_war_score', 0):,.1f}`)**。{rob_banner}{trunc_note}",
                "",
            ])
            edits_app = plan_adj.get("edits_applied") or []
            if edits_app:
                lines.append("| 调优拍 | 调整说明 |")
                lines.append("| ---: | :--- |")
                for ea in edits_app:
                    lines.append(f"| CT {ea['ct']} | {ea['reason']} |")
                lines.append("")
            lines.extend([
                render_ct_table_markdown(optimal_ct_rows, unit_names_list, highlight_ct=hl_ct),
                "",
            ])
        else:
            lines.extend([
                "## 1D. 表 B：我方 5 角色逐 CT 最优建议表（Optimal）",
                "",
                f"> 模拟总伤合计：**{ct_tables.get('optimal_total_damage', 0):,}**。{rob_banner}{trunc_note}",
                "",
                render_ct_table_markdown(optimal_ct_rows, unit_names_list, highlight_ct=hl_ct),
                "",
            ])

        compact_opt = ct_tables.get("compact_optimal_text") or render_compact_chart(optimal_ct_rows)
        if compact_opt:
            lines.extend([
                "## 1E. 最优解极简手抄版（Compact Copy-Paste Chart）",
                "",
                "```text",
                compact_opt,
                "```",
                "",
            ])

    mistakes = report.get("mistakes", [])
    if mistakes:
        lines.extend(["## 2. 自动归因失误清单", "", "| CT | 失误类型 | 说明 | 伤害差值 | 总力战分差 |", "| ---: | :--- | :--- | ---: | ---: |"])
        for m in mistakes:
            lines.append(
                f"| CT {m['ct']} | `{m['category']}` | {m['summary']} | {m['damage_loss']:+,} | {m['score_loss']:+,.1f} |"
            )
        lines.append("")

    ex_audit = report.get("ex_audit") or {}
    ovf = ex_audit.get("overflow") or {}
    roi_rank = ex_audit.get("skill_roi_ranking") or []
    low_roi = ex_audit.get("low_roi_findings") or []
    if ovf or roi_rank:
        lines.extend([
            "## 2B. EX 溢出与每发 EX 边际收益审计",
            "",
            f"- **EX 溢出统计** (`{ovf.get('mode', 'unknown')}`): 累计溢出 **{ovf.get('total_ex_overflow', 0)} EX** ({ovf.get('overflow_count', 0)} 次, 约折合 **{ovf.get('missed_ex2_equiv', 0):.2f}** 发 EX2)",
            "",
        ])
        if low_roi:
            lines.extend(["### 低收益 EX 替换建议", "", "| CT | 类型 | 说明 | 预估净增伤害 |", "| ---: | :--- | :--- | ---: |"])
            for f in low_roi[:12]:
                lines.append(f"| CT {f['ct']} | `{f['category']}` | {f['reason']} | +{f['est_damage_gain']:,} |")
            lines.append("")
        if roi_rank:
            lines.extend(["### 技能每点 EX 边际收益排行（直伤 + 剩余回合 Buff/易伤折现）", "", "| 技能 | 次数 | 耗EX | 均直伤 | 均边际总收益 | 每点EX收益 |", "| :--- | ---: | ---: | ---: | ---: | ---: |"])
            for r in roi_rank[:15]:
                pull_tag = " [拉条]" if r.get("has_pull") else ""
                lines.append(
                    f"| {r['skill']}{pull_tag} | {r['casts']} | {r['total_ex']} | {r['avg_direct_dmg']:,} | {r['avg_marginal_dmg']:,} | {r['marginal_dmg_per_ex']:,} |"
                )
            lines.append("")

    lines.extend(["## 3. 关键决策分歧点（实战 vs 最优建议）", ""])
    if not report["divergences"]:
        lines.append("> 实战操作轴与当前束搜索最优解完全一致！")
    else:
        lines.append("| 步数 | 实战 CT & 操作 | 实战当步伤 | 最优 CT & 建议操作 | 最优当步伤 |")
        lines.append("| ---: | :--- | ---: | :--- | ---: |")
        for d in report["divergences"][:20]:
            act_cell = f"CT {d['actual_ct']}: {d['actual_action']}" if d["actual_ct"] is not None else "-"
            opt_cell = f"CT {d['optimal_ct']}: {d['optimal_action']}" if d["optimal_ct"] is not None else "-"
            lines.append(f"| #{d['step']} | {act_cell} | {d['actual_dmg']:,} | {opt_cell} | {d['optimal_dmg']:,} |")

    lines.extend(["", "## 4. 最优解完整操作轴", "", "| 步 | CT | 指令 | 当步伤 | RUSH | 剩余EX |", "| ---: | ---: | :--- | ---: | ---: | ---: |"])
    for s in opt["timeline"]:
        lines.append(f"| {s['step']} | {s['ct']} | {s['action']} | {s['dmg']:,} | {s['rush']} | {s['ex']} |")

    return "\n".join(lines) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description="TskAnalyzer post-battle reconciler & Beam Search optimal-strategy solver")
    ap.add_argument("jsonl", help="Path to battle .jsonl file")
    ap.add_argument("--objective", choices=["total_war", "max_damage", "fastest_clear"], default="total_war")
    ap.add_argument("--beam", type=int, default=24)
    ap.add_argument("--max-steps", type=int, default=0, help="Max solver steps (0 = adaptive max(45, int(max_ct*1.6)))")
    ap.add_argument("--base-ct", choices=["avg", "min", "max"], default="avg")
    ap.add_argument("--mode", choices=["greedy", "safe"], default="greedy", help="greedy=max score, safe=robust P10 floor")
    ap.add_argument("--pin-until-ct", type=int, default=0, help="Lock actual decisions up to CT N, optimize after CT N")
    ap.add_argument("--force-min-ct", action="store_true", help="What-If: assume all allies roll minCT (100%% fastest-CT lock)")
    ap.add_argument("--plan", default="", help="Optional AI/analyst adjustment plan JSON path")
    ap.add_argument("--no-plan", action="store_true", help="Ignore auto-discovered plans/<battle_ref>_plan.json")
    ap.add_argument("--out-md", default="", help="Write Markdown report to this path")
    ap.add_argument("--out-json", default="", help="Write JSON report to this path")
    ap.add_argument("--calibrate-only", action="store_true", help="Skip Beam Search and only run per-tick calibration")
    ap.add_argument("--strict", action="store_true", help="Exit non-zero if total_dmg_rel_err >= 1.0% or ct_mismatch_count > 0")
    args = ap.parse_args()

    report = analyze_battle_file(
        args.jsonl,
        objective=args.objective,
        beam_width=args.beam,
        max_decisions=args.max_steps,
        base_ct_mode=args.base_ct,
        run_search=not args.calibrate_only,
        pin_until_ct=args.pin_until_ct,
        force_min_ct=args.force_min_ct,
        mode=args.mode,
        plan_path=args.plan,
        auto_plan=not args.no_plan,
    )

    if args.out_md:
        with open(args.out_md, "w", encoding="utf-8") as fh:
            fh.write(render_markdown_report(report))
    if args.out_json:
        with open(args.out_json, "w", encoding="utf-8") as fh:
            json.dump(report, fh, ensure_ascii=False, indent=2)

    rec = report["reconcile"]
    cal = report["calibration"]
    act = report["actual_replay"]
    opt = report["optimal_strategy"]
    print(f"[REPLAY] ref={report['battle_ref']} obj={report['objective']} mode={report.get('mode', 'greedy')} beam={opt['beam_width']} nodes={opt['explored_nodes']}")
    print(f"[RECONCILE] segs={rec['total_segments']} exact={rec['exact_matches']} drift={rec['max_cs_py_drift']*100:.4f}% residual_hp={rec['cs_residual_hp']}")
    print(
        f"[CALIBRATE] tier={cal['tier']} dmg_err={cal['total_dmg_rel_err']*100:.2f}% "
        f"max_seg_err={cal['max_seg_rel_err']*100:.2f}% ct_mismatch={cal['ct_mismatch_count']} "
        f"ex_mismatch={cal['ex_mismatch_count']} unmodeled={len(cal['unmodeled_effects'])}"
    )
    if cal["unmodeled_effects"]:
        print(f"[UNMODELED] count={len(cal['unmodeled_effects'])} (add to skill_interpreter.py or skills/overrides.json)")
        for u in cal["unmodeled_effects"]:
            u_name = str(u.get("unit", "")).encode("ascii", "backslashreplace").decode("ascii")
            s_name = str(u.get("skill", "")).encode("ascii", "backslashreplace").decode("ascii")
            print(
                f"  - effect_type={u.get('effect_type', 0)} v1={u.get('v1', 0)} target={u.get('target', 0)} "
                f"skill_id={u.get('skill_id', 0)} unit={u_name} skill={s_name}"
            )
    print(f"[ACTUAL ] result={act['result']} ct={act['end_ct']} dmg={act['total_damage']} max_turn={act['max_turn_damage']} ok={act['overkill']} tw_score={act['total_war_score']}")
    print(f"[OPTIMAL] result={opt['result']} ct={opt['end_ct']} dmg={opt['total_damage']} max_turn={opt['max_turn_damage']} ok={opt['overkill']} tw_score={opt['total_war_score']} gain={opt['score_gain']:+.2f}")
    print(f"[DIFFS  ] count={len(report['divergences'])} mistakes={len(report.get('mistakes', []))}")

    if args.strict and not cal["l1_gate_pass"]:
        print(f"[STRICT_FAIL] dmg_err={cal['total_dmg_rel_err']*100:.2f}% ct_mismatch={cal['ct_mismatch_count']} first_ct={cal['first_ct_drift']} first_seg={cal['first_drift_segment']}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
