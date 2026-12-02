#!/usr/bin/env python3
"""
Unit & end-to-end Golden Battle JSONL tests for sim-solver:
  1. Verifies Python mechanics match C# CtTimelinePolicy & DamageFormulaPolicy 1:1.
  2. Verifies WP-1 Task 1.3 mechanics: multi-wave inheritance, DEF/Barrier Rush protection vs Overheal break,
     mid-Unison stun break, 3-tier stun decay, OverRush 300, deterministic return_ct replay, and fast clone isolation.
  3. Verifies Golden JSONL reconcile drift < 0.01% & calibration gate (total_dmg_rel_err < 1.0%, ct_mismatch == 0).
  4. Verifies Beam Search discovers a strictly higher-scoring strategy than suboptimal play.
Strictly ASCII stdout for Windows GBK console safety.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import mechanics as m
from engine import (
    ActionDecision,
    BattleState,
    SimBuff,
    SimEffect,
    SimSkill,
    SimUnit,
    WaveSpec,
    apply_player_decision,
    resolve_enemy_turn,
    step_until_player_decision,
)
from reconcile_replay import analyze_battle_file, render_markdown_report


def build_golden_suboptimal_battle_jsonl(path: str) -> None:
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
                "attr": 4, "role": 2, "atk": 4000, "crit": 100,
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
                "attr": 4, "role": 1, "atk": 8000, "crit": 100,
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

    actions = [
        {"type": "action_commit", "battle_ref": "B-golden-0001", "seq": 1, "ct": 2, "wave": 1, "command": "Attack", "leader_slot": 0, "target_slot": 0, "sampled_base_ct": [11], "return_ct": [11]},
        {"type": "action_commit", "battle_ref": "B-golden-0001", "seq": 2, "ct": 5, "wave": 1, "command": "Attack", "leader_slot": 1, "target_slot": 0, "sampled_base_ct": [13], "return_ct": [13]},
        {"type": "action_commit", "battle_ref": "B-golden-0001", "seq": 3, "ct": 13, "wave": 1, "command": "Attack", "leader_slot": 0, "target_slot": 0, "sampled_base_ct": [11], "return_ct": [11]},
        {"type": "action_commit", "battle_ref": "B-golden-0001", "seq": 4, "ct": 18, "wave": 1, "command": "Attack", "leader_slot": 1, "target_slot": 0, "sampled_base_ct": [13], "return_ct": [13]},
    ]

    # Exact 4-hit total damage for deterministic L1 calibration verification
    b1 = m.build_brackets(100.0, 0.0, True, 0.0, 1, 0.0, False, 0.0, 0.0, 0.0, 0.0, 1, 101, 0.0, 0.0, 0.0)
    b2 = m.build_brackets(100.0, 0.0, True, 0.0, 1, 0.0, False, 0.0, 0.0, 0.0, 0.0, 2, 101, 0.0, 0.0, 0.0)
    b3 = m.build_brackets(100.0, 0.0, True, 0.0, 1, 0.0, False, 0.0, 0.0, 0.0, 0.0, 3, 101, 0.0, 0.0, 0.0)
    b4 = m.build_brackets(100.0, 0.0, True, 0.0, 1, 0.0, False, 0.0, 0.0, 0.0, 0.0, 4, 101, 0.0, 0.0, 0.0)
    d1 = m.compute_damage(4000, b1, m.EXPECTED_ROLL)
    d2 = m.compute_damage(8000, b2, m.EXPECTED_ROLL)
    d3 = m.compute_damage(4000, b3, m.EXPECTED_ROLL)
    d4 = m.compute_damage(8000, b4, m.EXPECTED_ROLL)
    theory1 = 4000 * b1.product() * m.EXPECTED_ROLL
    total_dmg = d1 + d2 + d3 + d4

    seg1 = {
        "type": "damage_segment",
        "battle_ref": "B-golden-0001",
        "seq": 1, "ct": 2, "wave": 1, "hit_kind": "Normal",
        "attacker_is_player": True, "attacker_slot": 0, "attacker": "SupportA", "target": "DarkBoss",
        "damage": d1,
        "battle_atk": 4000, "is_crit": True, "compatibility": 1, "rush": 1,
        "theory": theory1,
        "brackets": {"A": b1.A, "B": b1.B, "C": b1.C, "D": b1.D, "E": b1.E, "F": b1.F, "G": b1.G, "H": b1.H, "I": b1.I},
    }

    summary = {
        "type": "battle_summary",
        "battle_ref": "B-golden-0001",
        "result": "RETRY",
        "end_ct": 18,
        "max_ct": 60,
        "total_player_damage": total_dmg,
        "reconcile": {"segments": 1, "exact": 1, "residual_hp": 0, "enemy_hp_drop": total_dmg},
    }

    with open(path, "w", encoding="utf-8") as fh:
        for obj in [b_start, tick0, *actions, seg1, summary]:
            fh.write(json.dumps(obj, ensure_ascii=False) + "\n")


class SolverMechanicsAndEngineTests(unittest.TestCase):
    def test_mechanics_parity(self) -> None:
        self.assertEqual(m.compute_return_ct(12, 80.0), 5)
        self.assertEqual(m.compute_return_ct(15, 25.0), 11)
        self.assertEqual(m.apply_pull_forward(5, 10, False), 1)
        self.assertEqual(m.apply_pull_forward(15, 8, True), 15)
        self.assertEqual(m.compute_charge_retreat_ct([12, 10, 7], 0.0), 9)
        self.assertEqual(m.compute_charge_retreat_ct([10, 8], 100.0), 1)
        self.assertEqual(m.compute_charge_retreat_ct([10], 100.0), 0)
        self.assertEqual(m.compute_knockback(5, 1, 80, 0.0), 2)
        self.assertEqual(m.compute_knockback(5, 0, 30, 0.0, True), 10)
        self.assertEqual(m.compute_unison_knockback(5, 1, 30, 0.0, 5), 2)
        self.assertEqual(m.compute_stun_duration_ct(True, 0), 20)
        self.assertEqual(m.compute_stun_duration_ct(True, 1), 16)
        self.assertEqual(m.compute_stun_duration_ct(True, 2), 12)
        self.assertEqual(m.compute_stun_duration_ct(False, 0), 25)
        self.assertEqual(m.compute_stun_duration_ct(False, 1), 20)
        self.assertEqual(m.compute_stun_duration_ct(False, 2), 15)
        self.assertEqual(m.compute_battle_atk(1001, 20.0, True, 50), 1752)
        self.assertAlmostEqual(m.compute_rush_multiplier(101, 101), 6.70, places=6)
        self.assertAlmostEqual(m.compute_rush_multiplier(300, 300), 8.04, places=6)
        self.assertEqual(m.compute_ex_gain(50, 500, 3.75), 120)
        self.assertAlmostEqual(m.compute_total_war_max_dmg_score(1_048_576), 200000.0, places=5)
        self.assertAlmostEqual(m.compute_total_war_overkill_score(1_048_576), 100000.0, places=5)

    def test_multi_wave_inheritance(self) -> None:
        ally = SimUnit(slot=0, is_player=True, unit_id=1, name="A", attr=4, base_atk=20000, crit_rate=100, min_wt=10, max_wt=10, ct_pos=0)
        e1 = SimUnit(slot=0, is_player=False, unit_id=901, name="W1Mob", attr=5, base_atk=1000, ct_pos=15)
        e2 = SimUnit(slot=0, is_player=False, unit_id=902, name="W2Boss", attr=5, base_atk=2000, ct_pos=18, is_boss=True)
        st = BattleState(
            ct=0, max_ct=60, wave=1, player_hp=42000, player_max_hp=50000,
            enemy_hp=10000, enemy_max_hp=10000, player_ex=180, enemy_ex=50,
            player_rush=10, allies=[ally], enemies=[e1],
            pending_waves=[WaveSpec(wave=2, is_boss=True, enemy_hp=500000, enemy_max_hp=500000, enemy_stun_gauge=8, enemy_base_ex=120, enemies=[e2])],
        )
        apply_player_decision(st, ActionDecision(ct=0, kind="ATTACK", leader_slot=0, target_slot=0))
        self.assertFalse(st.done, "battle must continue to Wave 2")
        self.assertEqual(st.wave, 2)
        self.assertEqual(st.player_hp, 42000)
        self.assertGreater(st.player_ex, 180)
        self.assertEqual(st.enemy_ex, 170, "enemy EX must accumulate prev_enemy_ex + new_wave_base_ex")
        self.assertEqual(st.allies[0].ct_pos, 10, "ally exact ct_pos preserved across wave")
        self.assertEqual(st.enemy_hp, 500000)

    def test_rush_protection_def_barrier_vs_overheal_break(self) -> None:
        # 1. DEF ally (role=4) protects Rush
        st_def = BattleState(
            player_hp=50000, player_max_hp=50000, player_rush=25,
            allies=[SimUnit(slot=0, is_player=True, unit_id=1, name="Tank", role=4, ct_pos=5, weight=80)],
            enemies=[SimUnit(slot=0, is_player=False, unit_id=9, name="E", base_atk=2000, ct_pos=0)],
        )
        resolve_enemy_turn(st_def)
        self.assertEqual(st_def.player_rush, 25, "DEF role must preserve Rush on hit")

        # 2. Non-DEF ally with full Barrier protects Rush
        st_bar = BattleState(
            player_hp=50000, player_max_hp=50000, player_barrier_hp=10000, player_rush=25,
            allies=[SimUnit(slot=0, is_player=True, unit_id=1, name="Dps", role=1, ct_pos=5)],
            enemies=[SimUnit(slot=0, is_player=False, unit_id=9, name="E", base_atk=2000, ct_pos=0)],
        )
        resolve_enemy_turn(st_bar)
        self.assertEqual(st_bar.player_rush, 25, "full barrier absorption must preserve Rush")
        self.assertLess(st_bar.player_barrier_hp, 10000)

        # 3. Non-DEF ally with Overheal STILL breaks Rush when hit
        st_oh = BattleState(
            player_hp=50000, player_max_hp=50000, player_overheal=10000, player_rush=25,
            allies=[SimUnit(slot=0, is_player=True, unit_id=1, name="Dps", role=1, ct_pos=5)],
            enemies=[SimUnit(slot=0, is_player=False, unit_id=9, name="E", base_atk=2000, ct_pos=0)],
        )
        resolve_enemy_turn(st_oh)
        self.assertEqual(st_oh.player_rush, 0, "Overheal damage must still break Rush")
        self.assertLess(st_oh.player_overheal, 10000)
        self.assertEqual(st_oh.player_hp, 50000, "Overheal absorbs HP loss before base HP")

    def test_mid_unison_stun_break_and_3tier_decay(self) -> None:
        a1 = SimUnit(slot=0, is_player=True, unit_id=1, name="Breaker", attr=4, role=4, base_atk=3000, crit_rate=0, ct_pos=0)
        a2 = SimUnit(slot=1, is_player=True, unit_id=2, name="Finisher", attr=4, role=1, base_atk=5000, crit_rate=0, ct_pos=0)
        boss = SimUnit(slot=0, is_player=False, unit_id=9, name="Boss", attr=5, base_atk=1000, ct_pos=15, is_boss=True)
        st = BattleState(
            enemy_hp=500000, enemy_max_hp=500000, enemy_stun_gauge=2, enemy_max_stun_gauge=4,
            allies=[a1, a2], enemies=[boss],
        )
        apply_player_decision(st, ActionDecision(ct=0, kind="ATTACK", leader_slot=0, target_slot=0))
        segs = st.history[-1].segments
        # Breaker normal hits non-stunned (D=1.0), reduces 2 stars (DEF) -> triggers Stun Break!
        # Finisher normal & Unison hit stunned (D=2.0)!
        self.assertEqual(segs[0].brackets["D"], 1.0)
        self.assertEqual(segs[1].brackets["D"], 2.0)
        self.assertEqual(segs[2].brackets["D"], 2.0)
        self.assertTrue(st.enemies[0].is_stun)
        self.assertEqual(st.enemies[0].stun_wt, 20, "1st boss stun must be 20 CT")
        self.assertEqual(st.enemies[0].stun_count, 1)

    def test_over_rush_300_cap_and_fast_clone_isolation(self) -> None:
        ally = SimUnit(
            slot=0, is_player=True, unit_id=1, name="Liebel", attr=4, base_atk=5000, ct_pos=0,
            buffs=[SimBuff(skill_type=30043, value=300.0, rem_ct=30)],
        )
        enemy = SimUnit(slot=0, is_player=False, unit_id=9, name="Boss", attr=5, base_atk=1000, ct_pos=15)
        st = BattleState(player_rush=299, enemy_hp=5_000_000, enemy_max_hp=5_000_000, allies=[ally], enemies=[enemy])
        self.assertEqual(st.over_rush_cap(), 300)

        cloned = st.clone()
        apply_player_decision(cloned, ActionDecision(ct=0, kind="ATTACK", leader_slot=0, target_slot=0))
        self.assertEqual(cloned.player_rush, 300)
        self.assertAlmostEqual(cloned.history[-1].segments[0].brackets["G"], 8.04, places=2)
        # Parent state untouched by clone mutation
        self.assertEqual(st.player_rush, 299)
        self.assertEqual(len(st.history), 0)

    def test_golden_reconcile_calibration_and_beam_improvement(self) -> None:
        with tempfile.TemporaryDirectory(prefix="tskm_solver_test_") as tmp:
            jpath = os.path.join(tmp, "B-golden-0001.jsonl")
            build_golden_suboptimal_battle_jsonl(jpath)
            report = analyze_battle_file(jpath, objective="total_war", beam_width=24, max_decisions=20)

            rec = report["reconcile"]
            cal = report["calibration"]
            self.assertEqual(rec["checked_segments"], 1)
            self.assertEqual(rec["exact_matches"], 1)
            self.assertLess(rec["max_cs_py_drift"], 0.001)
            self.assertEqual(cal["tier"], "L1")
            self.assertTrue(cal["l1_gate_pass"], f"L1 gate failed: {cal}")
            self.assertEqual(cal["ct_mismatch_count"], 0)
            self.assertLess(cal["total_dmg_rel_err"], 0.01)

            act = report["actual_replay"]
            opt = report["optimal_strategy"]
            self.assertGreater(opt["total_war_score"], act["total_war_score"])
            self.assertGreater(opt["total_damage"], act["total_damage"])
            self.assertGreaterEqual(len(report["divergences"]), 1)

            md = render_markdown_report(report)
            self.assertIn("B-golden-0001", md)
            self.assertIn("Beam Search", md)

            fast = analyze_battle_file(jpath, objective="fastest_clear", beam_width=24, max_decisions=20)
            self.assertEqual(fast["optimal_strategy"]["result"], "WIN")


if __name__ == "__main__":
    unittest.main()
