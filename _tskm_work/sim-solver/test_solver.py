#!/usr/bin/env python3
"""
Unit & end-to-end Golden Battle JSONL tests for sim-solver:
  1. Verifies Python mechanics match C# CtTimelinePolicy & DamageFormulaPolicy 1:1.
  2. Verifies Golden JSONL reconcile drift < 0.01% (< 0.1% target).
  3. Verifies Beam Search discovers a strictly higher-scoring strategy than suboptimal play
     (e.g. buff/debuff/stun setup + EX2 burst vs premature unbuffed spam).
Strictly ASCII stdout for Windows GBK console safety.
"""

import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import mechanics as m
from reconcile_replay import analyze_battle_file, render_markdown_report


def test_mechanics_parity() -> None:
    assert m.compute_return_ct(12, 80.0) == 5
    assert m.compute_return_ct(15, 25.0) == 11
    assert m.apply_pull_forward(5, 10, False) == 1
    assert m.apply_pull_forward(15, 8, True) == 15
    assert m.compute_charge_retreat_ct([12, 10, 7], 0.0) == 9
    assert m.compute_charge_retreat_ct([10, 8], 100.0) == 1
    assert m.compute_charge_retreat_ct([10], 100.0) == 0
    assert m.compute_knockback(5, 1, 80, 0.0) == 2
    assert m.compute_knockback(5, 0, 30, 0.0, True) == 10
    assert m.compute_unison_knockback(5, 1, 30, 0.0, 5) == 2
    assert m.compute_stun_duration_ct(True, 0) == 20
    assert m.compute_stun_duration_ct(True, 1) == 16
    assert m.compute_stun_duration_ct(True, 2) == 12
    assert m.compute_battle_atk(1001, 20.0, True, 50) == 1752
    assert abs(m.compute_rush_multiplier(101, 101) - 6.70) < 1e-6
    assert abs(m.compute_rush_multiplier(300, 300) - 8.04) < 1e-6
    assert m.compute_ex_gain(50, 500, 3.75) == 120
    assert abs(m.compute_total_war_max_dmg_score(1_048_576) - 200000.0) < 1e-5
    assert abs(m.compute_total_war_overkill_score(1_048_576) - 100000.0) < 1e-5
    print("[PASS] test_mechanics_parity")


def build_golden_suboptimal_battle_jsonl(path: str) -> None:
    """
    Create a realistic Golden Battle JSONL where:
      - Ally 0 (Supporter Venus): EX1 gives +100% ATK buff (cost 100) + pulls allies 6 CT; EX2 gives +50% dmg taken debuff (cost 150)
      - Ally 1 (Carry Light-DPS): EX1 250% attack (cost 100); EX2 700% nuke + +60% crit dmg (cost 200)
      - Enemy 0 (Dark Boss): 120,000 HP, 4 stun gauge
      - Player's ACTUAL suboptimal play: spams Normal attack without buffing/charging, deals low damage.
      - Beam Search should discover Buff + Debuff/Charge + EX2 burst -> strictly higher Total War score!
    """
    b_start = {
        "type": "battle_start",
        "schema": "1.0",
        "battle_ref": "B-golden-0001",
        "stage_name": "GoldenTotalWarBoss",
        "time_limit_ct": 60,
        "boost_setting": 0,
        "rocket_start": "PERFECT",
        "rocket_start_advance": 10,
        "player_team_max_hp": 50000,
        "enemy_team_max_hp": 120000,
        "player_init_ex": 200,
        "wave_count": 1,
        "allies": [
            {
                "slot": 0, "is_player": True, "unit_id": 1001, "name": "SupportA",
                "attr": 4, "role": 2, "atk": 4000, "crit": 60,
                "min_wt": 10, "max_wt": 12, "init_min_wt": 12, "charge_wt": 10, "weight": 30, "ex_rate": 50,
                "skills": [
                    {
                        "id": 101, "name": "AtkBuffPull", "cost_ex": 100, "cd": 0, "lv": 10,
                        "effects": [
                            {"type": 300, "v1": 12000, "time": 25, "target": 3},
                            {"type": 201, "v1": 6, "time": 0, "target": 3},
                        ],
                    },
                    {
                        "id": 102, "name": "TargetDebuff", "cost_ex": 150, "cd": 0, "lv": 10,
                        "effects": [
                            {"type": 414, "v1": 5000, "time": 25, "target": 4},
                            {"type": 404, "v1": 6000, "time": 25, "target": 4},
                        ],
                    },
                ],
            },
            {
                "slot": 1, "is_player": True, "unit_id": 1002, "name": "CarryB",
                "attr": 4, "role": 1, "atk": 8000, "crit": 80,
                "min_wt": 12, "max_wt": 14, "init_min_wt": 15, "charge_wt": 9, "weight": 30, "ex_rate": 40,
                "skills": [
                    {
                        "id": 201, "name": "LightSlash", "cost_ex": 100, "cd": 0, "lv": 10,
                        "effects": [{"type": 100, "v1": 25000, "v2": 1, "time": 0, "target": 2}],
                    },
                    {
                        "id": 202, "name": "SuperNova", "cost_ex": 200, "cd": 0, "lv": 10,
                        "effects": [
                            {"type": 357, "v1": 8000, "time": 10, "target": 1},
                            {"type": 100, "v1": 70000, "v2": 1, "time": 0, "target": 2},
                        ],
                    },
                ],
            },
        ],
        "enemies": [
            {
                "slot": 0, "is_player": False, "unit_id": 9001, "name": "DarkBoss",
                "attr": 5, "role": 1, "atk": 1500, "crit": 0,
                "min_wt": 18, "max_wt": 20, "init_min_wt": 20, "charge_wt": 10, "weight": 40, "ex_rate": 0,
                "skills": [],
            }
        ],
        "sisters": [],
    }

    tick0 = {
        "type": "tick_snapshot",
        "battle_ref": "B-golden-0001",
        "ct": 0, "max_ct": 60, "wave": 1, "phase": "AfterQTE", "over_rush_cap": 101,
        "player_team": {"hp": 50000, "max_hp": 50000, "ex": 200, "max_ex": 400, "stun": 8, "max_stun": 8, "rush": 0},
        "enemy_team": {"hp": 120000, "max_hp": 120000, "ex": 0, "max_ex": 400, "stun": 4, "max_stun": 4, "rush": 0},
        "units": [
            {"slot": 0, "is_player": True, "unit_id": 1001, "name": "SupportA", "base_atk": 4000, "battle_atk": 4000, "ct_pos": 2, "boss": False},
            {"slot": 1, "is_player": True, "unit_id": 1002, "name": "CarryB", "base_atk": 8000, "battle_atk": 8000, "ct_pos": 5, "boss": False},
            {"slot": 0, "is_player": False, "unit_id": 9001, "name": "DarkBoss", "base_atk": 1500, "battle_atk": 1500, "ct_pos": 20, "boss": True},
        ],
        "sisters": [],
    }

    # Suboptimal player actions: just normal attacks without using buff/debuff/EX2 synergy
    actions = [
        {"type": "action_commit", "battle_ref": "B-golden-0001", "seq": 1, "ct": 2, "wave": 1, "command": "Attack", "leader_slot": 0, "target_slot": 0, "sampled_base_ct": [11]},
        {"type": "action_commit", "battle_ref": "B-golden-0001", "seq": 2, "ct": 5, "wave": 1, "command": "Attack", "leader_slot": 1, "target_slot": 0, "sampled_base_ct": [13]},
        {"type": "action_commit", "battle_ref": "B-golden-0001", "seq": 3, "ct": 13, "wave": 1, "command": "Attack", "leader_slot": 0, "target_slot": 0, "sampled_base_ct": [11]},
        {"type": "action_commit", "battle_ref": "B-golden-0001", "seq": 4, "ct": 18, "wave": 1, "command": "Attack", "leader_slot": 1, "target_slot": 0, "sampled_base_ct": [13]},
    ]

    # Exact A-I damage segment matching C# formula (for cross-check)
    b = m.build_brackets(100.0, 0.0, True, 0.0, 1, 0.0, False, 0.0, 0.0, 0.0, 0.0, 1, 101, 0.0, 0.0, 0.0)
    theory = 4000 * b.product() * m.EXPECTED_ROLL
    seg1 = {
        "type": "damage_segment",
        "battle_ref": "B-golden-0001",
        "seq": 1, "ct": 2, "wave": 1, "hit_kind": "Normal",
        "attacker_is_player": True, "attacker_slot": 0, "attacker": "SupportA", "target": "DarkBoss",
        "damage": int(round(theory)),
        "battle_atk": 4000, "is_crit": True, "compatibility": 1, "rush": 1,
        "theory": theory,
        "brackets": {"A": b.A, "B": b.B, "C": b.C, "D": b.D, "E": b.E, "F": b.F, "G": b.G, "H": b.H, "I": b.I},
    }

    summary = {
        "type": "battle_summary",
        "battle_ref": "B-golden-0001",
        "result": "RETRY",
        "end_ct": 18,
        "max_ct": 60,
        "total_player_damage": int(round(theory)),
        "reconcile": {"segments": 1, "exact": 1, "residual_hp": 0, "enemy_hp_drop": int(round(theory))},
    }

    with open(path, "w", encoding="utf-8") as fh:
        for obj in [b_start, tick0, *actions, seg1, summary]:
            fh.write(json.dumps(obj, ensure_ascii=False) + "\n")


def test_golden_reconcile_and_beam_improvement() -> None:
    with tempfile.TemporaryDirectory(prefix="tskm_solver_test_") as tmp:
        jpath = os.path.join(tmp, "B-golden-0001.jsonl")
        build_golden_suboptimal_battle_jsonl(jpath)
        report = analyze_battle_file(jpath, objective="total_war", beam_width=24, max_decisions=20)

        rec = report["reconcile"]
        assert rec["checked_segments"] == 1
        assert rec["exact_matches"] == 1
        assert rec["max_cs_py_drift"] < 0.001, f"drift too high: {rec['max_cs_py_drift']}"

        act = report["actual_replay"]
        opt = report["optimal_strategy"]
        assert opt["total_war_score"] > act["total_war_score"], (
            f"Beam Search must beat suboptimal play: opt={opt['total_war_score']} act={act['total_war_score']}"
        )
        assert opt["total_damage"] > act["total_damage"]
        assert len(report["divergences"]) >= 1

        md = render_markdown_report(report)
        assert "B-golden-0001" in md and "Beam Search" in md

        # Also test fastest_clear objective
        fast = analyze_battle_file(jpath, objective="fastest_clear", beam_width=24, max_decisions=20)
        assert fast["optimal_strategy"]["result"] == "WIN", f"expected WIN, got {fast['optimal_strategy']['result']}"

        print(
            f"[PASS] test_golden_reconcile_and_beam_improvement "
            f"(drift={rec['max_cs_py_drift']*100:.4f}% act_tw={act['total_war_score']:.0f} opt_tw={opt['total_war_score']:.0f} gain={opt['score_gain']:+.0f})"
        )


def main() -> int:
    test_mechanics_parity()
    test_golden_reconcile_and_beam_improvement()
    print("SOLVER_TESTS: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
