"""
AI / Analyst Plan Adjustment Engine (WP-5.6).

Allows an AI analyst (or user) to inspect a battle's Actual replay & Beam Search baseline,
author surgical per-CT adjustments (or a custom sequence) in a declarative JSON plan file,
and verify the adjusted plan through the EXACT same deterministic engine.py simulator so
every damage figure, EX delta, buff countdown, A-I 9-bracket breakdown, and 20-seed
robustness score in Table B is 100% engine-verified (never hand-estimated).

Plan JSON schema (auto-discovered at BepInEx/plugins/TskAnalyzer/plans/<battle_ref>_plan.json
or passed via --plan <path>):
{
  "battle_ref": "B-261130-010800-0015",
  "base": "actual",          // "actual" | "beam"
  "author": "AI Analyst",
  "title": "...",
  "summary": "...",
  "edits": [
    {
      "ct": 11,
      "step": 11,            // optional 1-based step index disambiguator
      "kind": "ATTACK",      // optional: ATTACK | CHARGE | UNISON_WAIT
      "leader_slot": 3,      // optional
      "target_slot": 2,      // optional
      "ex_choices": {"3": 2},// partial merge into base ex_choices (or full replace if replace_ex=true)
      "replace_ex": false,
      "sister_triggers": [0],// optional
      "hold_sisters": false, // optional
      "reason": "..."
    }
  ]
}
"""

from __future__ import annotations

import json
import os
from typing import Dict, List, Optional, Tuple

from beam_search import replay_decisions_detailed
from engine import ActionDecision, BattleState


def default_plan_path(battle_ref: str, logs_or_root_dir: str) -> str:
    """Resolve canonical auto-discovery path: BepInEx/plugins/TskAnalyzer/plans/<battle_ref>_plan.json."""
    cur = os.path.abspath(logs_or_root_dir)
    # Walk up if given a file path inside logs/
    if os.path.isfile(cur):
        cur = os.path.dirname(cur)
    if os.path.basename(cur).lower() == "logs":
        plugin_dir = os.path.dirname(cur)
    elif os.path.isdir(os.path.join(cur, "BepInEx", "plugins", "TskAnalyzer")):
        plugin_dir = os.path.join(cur, "BepInEx", "plugins", "TskAnalyzer")
    else:
        plugin_dir = cur
    return os.path.join(plugin_dir, "plans", f"{battle_ref}_plan.json")


def load_plan_file(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict):
        raise ValueError(f"Plan file must be a JSON object: {path}")
    return data


def _clone_base_decision(d: ActionDecision) -> ActionDecision:
    return ActionDecision(
        ct=int(d.ct),
        kind=str(d.kind),
        leader_slot=int(d.leader_slot),
        target_slot=int(d.target_slot),
        ex_choices=dict(d.ex_choices or {}),
        note=str(d.note or ""),
        ex_skill_ids=dict(d.ex_skill_ids or {}),
        ex_skill_names=dict(d.ex_skill_names or {}),
        ex_costs=dict(d.ex_costs or {}),
        recorded_return_cts=dict(d.recorded_return_cts or {}),
        logged_actors=list(d.logged_actors or []),
        sister_triggers=list(d.sister_triggers or []),
        hold_sisters=bool(d.hold_sisters),
    )


def apply_plan_adjustments(
    plan_spec: dict,
    initial_state: BattleState,
    actual_decisions: List[ActionDecision],
    beam_state: BattleState,
    recorded_base_cts: Optional[List[int]] = None,
    base_ct_mode: str = "avg",
    recorded_return_cts: Optional[List[int]] = None,
    recorded_enemy_return_cts: Optional[List[int]] = None,
) -> Tuple[BattleState, dict]:
    """
    Apply declarative edits onto either actual_decisions or beam_state.history decisions,
    replay the adjusted plan deterministically through engine.py with record_details=True,
    and return (adjusted_state, plan_meta_dict).
    """
    base_mode = str(plan_spec.get("base", "beam") or "beam").strip().lower()
    if base_mode == "actual":
        decisions = [_clone_base_decision(d) for d in actual_decisions]
        use_recorded_ret = recorded_return_cts
        use_enemy_ret = recorded_enemy_return_cts
    else:
        base_mode = "beam"
        decisions = [_clone_base_decision(h.decision) for h in beam_state.history]
        use_recorded_ret = None
        use_enemy_ret = None

    edits_raw = list(plan_spec.get("edits") or [])
    applied_edits: List[dict] = []
    reasons_by_ct: Dict[str, List[str]] = {}
    adjusted_cts: List[int] = []
    first_edit_idx: Optional[int] = None

    for ed in edits_raw:
        if not isinstance(ed, dict):
            continue
        target_step = ed.get("step")
        target_ct = ed.get("ct")

        # Locate target decision index: prefer explicit 1-based step if given, else match by ct
        match_idx: Optional[int] = None
        if target_step is not None:
            idx0 = int(target_step) - 1
            if 0 <= idx0 < len(decisions):
                match_idx = idx0
        if match_idx is None and target_ct is not None:
            t_ct = int(target_ct)
            for idx0, d in enumerate(decisions):
                if int(d.ct) == t_ct:
                    match_idx = idx0
                    break
        if match_idx is None:
            continue
        if first_edit_idx is None or match_idx < first_edit_idx:
            first_edit_idx = match_idx

        d = decisions[match_idx]
        if "kind" in ed and ed["kind"]:
            d.kind = str(ed["kind"]).upper()
        if "leader_slot" in ed and ed["leader_slot"] is not None:
            d.leader_slot = int(ed["leader_slot"])
        if "target_slot" in ed and ed["target_slot"] is not None:
            d.target_slot = int(ed["target_slot"])
        if "ex_choices" in ed and isinstance(ed["ex_choices"], dict):
            replace_ex = bool(ed.get("replace_ex", False))
            if replace_ex:
                d.ex_choices = {}
                d.ex_skill_ids.clear()
                d.ex_skill_names.clear()
                d.ex_costs.clear()
            for k, v in ed["ex_choices"].items():
                sl = int(k)
                new_val = int(v)
                old_val = int(d.ex_choices.get(sl, 0) or 0)
                d.ex_choices[sl] = new_val
                if new_val != old_val or replace_ex:
                    # Clear recorded skill telemetry for modified slot so engine resolves active EX1/EX2 cleanly
                    d.ex_skill_ids.pop(sl, None)
                    d.ex_skill_names.pop(sl, None)
                    d.ex_costs.pop(sl, None)
        if "sister_triggers" in ed and ed["sister_triggers"] is not None:
            d.sister_triggers = [int(x) for x in ed["sister_triggers"]]
        if "hold_sisters" in ed and ed["hold_sisters"] is not None:
            d.hold_sisters = bool(ed["hold_sisters"])
        if bool(ed.get("clear_return_ct", False)):
            d.recorded_return_cts.clear()

        reason = str(ed.get("reason") or "AI 调优调整").strip()
        d.note = f"[AI调优] {reason}" if not d.note else f"{d.note} | [AI调优] {reason}"
        ct_val = int(target_ct if target_ct is not None else d.ct)
        if ct_val not in adjusted_cts:
            adjusted_cts.append(ct_val)
        reasons_by_ct.setdefault(str(ct_val), []).append(reason)
        applied_edits.append(
            {
                "step": match_idx + 1,
                "ct": ct_val,
                "leader_slot": d.leader_slot,
                "target_slot": d.target_slot,
                "ex_choices": {str(k): int(v) for k, v in sorted(d.ex_choices.items())},
                "sister_triggers": list(d.sister_triggers),
                "reason": reason,
            }
        )

    # From the first edited step onward, clear logged skill IDs/names/costs so the engine
    # resolves EX1/EX2 vs EX2+ strictly from simulated awakening/spec_gauge state (no illegal double-EX2+).
    if first_edit_idx is not None:
        for d in decisions[first_edit_idx:]:
            d.ex_skill_ids.clear()
            d.ex_skill_names.clear()
            d.ex_costs.clear()

    # Replay the adjusted decisions deterministically with full WP-5 details
    pinned_cnt = len(decisions) if base_mode == "actual" else 0
    adjusted_state = replay_decisions_detailed(
        initial_state=initial_state,
        decisions=decisions,
        recorded_base_cts=recorded_base_cts,
        base_ct_mode=base_ct_mode,
        recorded_return_cts=use_recorded_ret,
        recorded_enemy_return_cts=use_enemy_ret,
        pinned_prefix_count=pinned_cnt,
    )

    plan_meta = {
        "applied": True,
        "base": base_mode,
        "author": str(plan_spec.get("author") or "AI Analyst"),
        "title": str(plan_spec.get("title") or "AI 分析调优轴"),
        "summary": str(plan_spec.get("summary") or ""),
        "adjusted_cts": sorted(adjusted_cts),
        "reasons_by_ct": reasons_by_ct,
        "edits_applied": applied_edits,
        "beam_baseline": {
            "result": beam_state.result,
            "end_ct": int(beam_state.ct),
            "total_damage": int(beam_state.total_player_damage),
            "max_turn_damage": int(beam_state.max_turn_damage),
            "total_war_score": round(float(beam_state.total_war_score()), 2),
        },
        "adjusted_result": {
            "result": adjusted_state.result,
            "end_ct": int(adjusted_state.ct),
            "total_damage": int(adjusted_state.total_player_damage),
            "max_turn_damage": int(adjusted_state.max_turn_damage),
            "total_war_score": round(float(adjusted_state.total_war_score()), 2),
        },
    }
    return adjusted_state, plan_meta
