"""Unit tests for WP-5 unified per-CT dual tables, minimal edits, confidence gate, and exports."""

from __future__ import annotations

import csv
import os
import sys
import tempfile
import unittest

SOLVER_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SOLVER_DIR)

from beam_search import evaluate_plan_robustness, run_beam_search
from ct_table import (
    CtCell,
    CtRow,
    build_actual_ct_table,
    build_confidence_gate,
    build_ex2plus_timeline,
    build_optimal_ct_table,
    compute_minimal_edits,
    export_ct_table_csv,
    find_first_divergence,
    render_compact_chart,
    render_ct_table_markdown,
)
from engine import (
    ActionDecision,
    BattleState,
    SimEffect,
    SimSister,
    SimSkill,
    SimUnit,
    apply_player_decision,
    step_until_player_decision,
)
from html_report import render_html_report
from reconcile_replay import analyze_battle_file, render_markdown_report


def _make_sample_events() -> list[dict]:
    """Synthetic .jsonl event stream exercising multi-event beat folding, seq dedup, awakening, Sister, and Wave 2."""
    return [
        {
            "type": "battle_start",
            "battle_ref": "TEST-WP5-001",
            "stage_name": "WP5测试关卡",
            "time_limit_ct": 30,
            "player_init_ex": 400,
            "wave_count": 2,
            "allies": [
                {
                    "slot": 0,
                    "is_player": True,
                    "unit_id": 1001,
                    "name": "梨緒",
                    "attr": 3,
                    "camp": 1,
                    "role": 2,
                    "hp": 9000,
                    "atk": 4000,
                    "crit": 500,
                    "min_wt": 11,
                    "max_wt": 13,
                    "charge_wt": 12,
                    "weight": 30,
                    "ex_rate": 115,
                    "skills": [
                        {"id": -1, "sk_type": 1, "name": "常规EX1", "cost_ex": 90, "lv": 10, "effects": []},
                        {"id": -1, "sk_type": 1, "name": "常规EX2", "cost_ex": 180, "lv": 10, "effects": []},
                        {"id": 30010, "sk_type": 11, "name": "最速抽签", "cost_ex": -1, "lv": -1, "effects": [{"type": 3005, "v1": 10000}]},
                        {"id": 10013, "sk_type": 8, "name": "觉醒EX2", "cost_ex": 90, "lv": 10, "effects": []},
                    ],
                },
                {
                    "slot": 1,
                    "is_player": True,
                    "unit_id": 1002,
                    "name": "悪戯",
                    "attr": 5,
                    "camp": 2,
                    "role": 4,
                    "hp": 9000,
                    "atk": 3000,
                    "crit": 500,
                    "min_wt": 12,
                    "max_wt": 16,
                    "charge_wt": 10,
                    "weight": 30,
                    "ex_rate": 200,
                    "skills": [
                        {"id": -1, "sk_type": 1, "name": "辅助EX1", "cost_ex": 80, "lv": 10, "effects": []},
                        {"id": -1, "sk_type": 1, "name": "辅助EX2", "cost_ex": 170, "lv": 10, "effects": []},
                        {"id": 10023, "sk_type": 8, "name": "觉醒辅助EX2", "cost_ex": 170, "lv": 10, "effects": []},
                    ],
                },
                {"slot": 2, "is_player": True, "unit_id": 1003, "name": "魔王", "attr": 5, "camp": 3, "role": 1, "hp": 10000, "atk": 5500, "crit": 1500, "min_wt": 16, "max_wt": 20, "charge_wt": 9, "weight": 30, "ex_rate": 150, "skills": []},
                {"slot": 3, "is_player": True, "unit_id": 1004, "name": "神光", "attr": 4, "camp": 2, "role": 1, "hp": 10000, "atk": 5600, "crit": 1500, "min_wt": 16, "max_wt": 20, "charge_wt": 9, "weight": 30, "ex_rate": 150, "skills": []},
                {"slot": 4, "is_player": True, "unit_id": 1005, "name": "極光", "attr": 4, "camp": 2, "role": 1, "hp": 10000, "atk": 5700, "crit": 1500, "min_wt": 16, "max_wt": 20, "charge_wt": 9, "weight": 30, "ex_rate": 150, "skills": []},
            ],
            "sisters": [{"slot": 0, "unit_id": 9001, "name": "ヴィーナス"}],
        },
        # Pre-beat snapshot at CT 2: S0 & S1 arrived; S2 at 1CT, S3 stunned(3), S4 charging(2CT)
        {
            "type": "tick_snapshot",
            "ct": 2,
            "wave": 1,
            "ally_ex": 400,
            "rush": 0,
            "units": [
                {"slot": 0, "is_player": True, "ct_pos": 0, "arrive": True, "min_wt": 11, "max_wt": 13, "buffs": []},
                {"slot": 1, "is_player": True, "ct_pos": 0, "arrive": True, "min_wt": 12, "max_wt": 16, "buffs": []},
                {"slot": 2, "is_player": True, "ct_pos": 1, "arrive": False, "min_wt": 16, "max_wt": 20, "buffs": []},
                {"slot": 3, "is_player": True, "ct_pos": 4, "stun": True, "stun_ct": 3, "min_wt": 16, "max_wt": 20, "buffs": []},
                {"slot": 4, "is_player": True, "ct_pos": 2, "charged": True, "min_wt": 16, "max_wt": 20, "buffs": []},
                {"slot": 0, "is_player": False, "lane": 0, "unit_id": 3001, "ct_pos": 10, "stun": False},
            ],
        },
        # Pre-turn Sister + Attack + 2x Ex2 (one base with misleading is_specific=True, one genuine awakening sk_type=8)
        {"type": "action_commit", "seq": 1, "ct": 2, "wave": 1, "is_player": True, "command": "Sister", "leader_slot": 0, "actor_name": "ヴィーナス"},
        {"type": "action_commit", "seq": 2, "ct": 2, "wave": 1, "is_player": True, "command": "Attack", "leader_slot": 0, "target_slot": 0, "actors": [0, 1], "player_ex_before": 400, "rush_before": 0},
        {"type": "ex_delta", "ct": 2, "wave": 1, "is_player": True, "before": 400, "delta": 35, "after": 400, "overflow": 35},
        {"type": "damage_segment", "ct": 2, "wave": 1, "attacker_is_player": True, "attacker_slot": 0, "attacker": "梨緒", "target_slot": 0, "hit_kind": "Normal", "damage": 10000, "rush": 1, "target_stunned": False, "brackets": {"A": 1}},
        # Base EX2 with is_specific=True in log (must NOT be mislabeled awakening!)
        {"type": "action_commit", "seq": 3, "ct": 2, "wave": 1, "is_player": True, "command": "Ex2", "leader_slot": 0, "target_slot": 0, "skill_id": -1, "is_specific": True, "actor_name": "梨緒:常规EX2", "actors": [0]},
        {"type": "damage_segment", "ct": 2, "wave": 1, "attacker_is_player": True, "attacker_slot": 0, "attacker": "梨緒", "target_slot": 0, "hit_kind": "Skill", "damage": 50000, "rush": 5, "target_stunned": True, "brackets": {"A": 2}},
        # Awakening EX2 for S1 with duplicate seq appending return_ct in slot order [6, 9]
        {"type": "action_commit", "seq": 4, "ct": 2, "wave": 1, "is_player": True, "command": "Ex2", "leader_slot": 1, "target_slot": 0, "skill_id": 10023, "is_specific": True, "actor_name": "悪戯:觉醒辅助EX2", "actors": [1], "return_ct": []},
        {"type": "action_commit", "seq": 4, "ct": 2, "wave": 1, "is_player": True, "command": "Ex2", "leader_slot": 1, "target_slot": 0, "skill_id": 10023, "is_specific": True, "actor_name": "悪戯:觉醒辅助EX2", "actors": [1], "return_ct": [6]},
        {"type": "action_commit", "seq": 4, "ct": 2, "wave": 1, "is_player": True, "command": "Ex2", "leader_slot": 1, "target_slot": 0, "skill_id": 10023, "is_specific": True, "actor_name": "悪戯:觉醒辅助EX2", "actors": [1], "return_ct": [6, 9]},
        {"type": "ex_delta", "ct": 2, "wave": 1, "is_player": True, "before": 400, "delta": -256, "after": 144, "overflow": 0},
        {"type": "damage_segment", "ct": 2, "wave": 1, "attacker_is_player": True, "attacker_slot": 0, "attacker": "梨緒", "target_slot": 0, "hit_kind": "Unison", "damage": 25000, "rush": 6, "target_stunned": True, "brackets": {"A": 1}},
        # Second beat on the exact same CT 2 (e.g. pulled/chained) to test sub-beat numbering 2.1 / 2.2
        {"type": "action_commit", "seq": 5, "ct": 2, "wave": 1, "is_player": True, "command": "Charge", "leader_slot": 2, "target_slot": 0, "actors": [2], "return_ct": [9], "player_ex_before": 144, "rush_before": 6},
        # Wave 2 beat at CT 5
        {"type": "action_commit", "seq": 6, "ct": 5, "wave": 2, "is_player": True, "command": "Attack", "leader_slot": 2, "target_slot": 0, "actors": [2], "return_ct": [5], "player_ex_before": 220, "rush_before": 6},
        {"type": "damage_segment", "ct": 5, "wave": 2, "attacker_is_player": True, "attacker_slot": 2, "attacker": "魔王", "target_slot": 0, "hit_kind": "Normal", "damage": 15000, "rush": 7, "target_stunned": False, "brackets": {"A": 1}},
    ]


def _make_mini_battle_state() -> BattleState:
    """Small deterministic 3-unit BattleState for minimal edits, pin-until-ct, force-min-ct, and safe mode tests."""
    ex1_pull = SimSkill(
        skill_id=101,
        name="PullEX1",
        cost_ex=100,
        effects=[
            SimEffect(effect_type=100, v1=12000, target=2),
            SimEffect(effect_type=705, v1=4, target=3),
        ],
    )
    ex2_nuke = SimSkill(
        skill_id=102,
        name="NukeEX2",
        cost_ex=200,
        effects=[
            SimEffect(effect_type=300, v1=5000, time=15, target=3),
            SimEffect(effect_type=100, v1=45000, target=2),
        ],
    )
    u0 = SimUnit(
        slot=0, is_player=True, unit_id=1, name="水辅助", attr=2, camp=1, role=4,
        base_atk=2500, crit_rate=100.0, min_wt=10, max_wt=14, charge_wt=10, weight=30, ex_rate=180,
        ct_pos=0, skills=[ex1_pull, ex2_nuke],
    )
    u1 = SimUnit(
        slot=1, is_player=True, unit_id=2, name="火主C", attr=1, camp=1, role=1,
        base_atk=7000, crit_rate=100.0, min_wt=12, max_wt=16, charge_wt=9, weight=30, ex_rate=150,
        ct_pos=0, skills=[ex1_pull, ex2_nuke],
    )
    u2 = SimUnit(
        slot=2, is_player=True, unit_id=3, name="雷副C", attr=3, camp=1, role=1,
        base_atk=4500, crit_rate=100.0, min_wt=11, max_wt=15, charge_wt=9, weight=30, ex_rate=160,
        ct_pos=3, skills=[ex1_pull, ex2_nuke],
    )
    # Water boss: Fire (attr=1) is resisted (-), Thunder (attr=3) is advantage (1.5x)!
    # Wait: let's make boss attr=4 (Light) and u1 attr=5 (Dark) for 1.5x advantage when u1 is leader!
    e0 = SimUnit(
        slot=0, is_player=False, unit_id=900, name="Boss", attr=4, camp=3, role=0,
        base_atk=1500, crit_rate=10.0, min_wt=15, max_wt=15, charge_wt=10, weight=100, ex_rate=50,
        is_boss=True, ct_pos=15,
    )
    u1.attr = 5  # Dark -> 1.5x vs Light Boss!
    sis = SimSister(
        slot=0, unit_id=800, name="光修女", gauge_now=200, gauge_max=200,
        skills=[SimSkill(skill_id=801, name="圣杯", cost_ex=0, effects=[SimEffect(effect_type=713, v1=100, target=1), SimEffect(effect_type=300, v1=8000, time=5, target=3)])],
    )
    return BattleState(
        ct=0, max_ct=12, wave=1,
        enemy_hp=50_000_000, enemy_max_hp=50_000_000, infinite_hp=True,
        player_ex=300, allies=[u0, u1, u2], enemies=[e0], sisters=[sis],
    )


class CtTableTests(unittest.TestCase):
    def test_actual_beat_folding_zero_damage_drift_and_sub_beats(self):
        events = _make_sample_events()
        unit_names, rows = build_actual_ct_table(events)

        self.assertEqual(unit_names, ["梨緒", "悪戯", "魔王", "神光", "極光"])
        self.assertEqual(len(rows), 3)

        # Zero damage drift against raw player damage_segments
        raw_total = sum(e["damage"] for e in events if e.get("type") == "damage_segment" and e.get("attacker_is_player", True))
        table_total = sum(r.turn_damage for r in rows)
        self.assertEqual(table_total, raw_total)
        self.assertEqual(table_total, 100000)

        # Sub-beat numbering on CT 2 (2.1 and 2.2) + Wave 2 at CT 5
        self.assertEqual(rows[0].ct_label, "2.1")
        self.assertEqual(rows[1].ct_label, "2.2")
        self.assertEqual(rows[2].ct_label, "5")
        self.assertEqual(rows[2].wave, 2)

        r0 = rows[0]
        self.assertEqual(r0.sisters, ["ヴィーナス"])
        self.assertEqual(r0.ex_before, 400)
        self.assertEqual(r0.ex_after, 144)
        self.assertEqual(r0.ex_overflow, 35)
        self.assertEqual(r0.rush_before, 0)
        self.assertEqual(r0.rush_after, 6)
        self.assertTrue(r0.stun_broken)

        # S0: leader, base EX2 (NOT awakening despite is_specific=True!), locked via 3005
        c0 = r0.cells[0]
        self.assertTrue(c0.acted and c0.is_leader)
        self.assertEqual(c0.action_kind, "EX2")
        self.assertFalse(c0.is_awakening_skill)
        self.assertEqual(c0.return_ct, 6)
        self.assertTrue(c0.is_ct_locked)
        self.assertIn("[L] EX2", c0.display)
        self.assertIn("🔒", c0.display)

        # S1: genuine sk_type==8 awakening EX2 -> has lightning bolt, random range (12..16)
        c1 = r0.cells[1]
        self.assertTrue(c1.acted and not c1.is_leader)
        self.assertTrue(c1.is_awakening_skill)
        self.assertEqual(c1.return_ct, 9)
        self.assertFalse(c1.is_ct_locked)
        self.assertIn("EX2⚡", c1.display)
        self.assertIn("~", c1.display)

        # Idle cells S2/S3/S4 populated from tick_snapshot
        self.assertEqual(r0.cells[2].display, "在 1CT")
        self.assertEqual(r0.cells[3].display, "眩晕(3)")
        self.assertEqual(r0.cells[4].display, "蓄力(2CT)")

        # Markdown & compact chart include Wave 2 separator
        md = render_ct_table_markdown(rows, unit_names, highlight_ct=2)
        self.assertIn("=== Wave 2 ===", md)
        self.assertIn("★破晕", md)
        self.assertIn("⚠+35", md)
        compact = render_compact_chart(rows)
        self.assertIn("=== Wave 2 ===", compact)
        self.assertIn("Sister: ヴィーナス", compact)

    def test_confidence_gate_and_first_divergence(self):
        g_hi = build_confidence_gate({"total_dmg_rel_err": 0.004, "ct_mismatch_count": 0, "unmodeled_effects": []})
        self.assertEqual(g_hi.level, "high")
        g_mid = build_confidence_gate({"total_dmg_rel_err": 0.032, "ct_mismatch_count": 0, "unmodeled_effects": []})
        self.assertEqual(g_mid.level, "medium")
        g_lo = build_confidence_gate({"total_dmg_rel_err": 0.08, "ct_mismatch_count": 0, "unmodeled_effects": []})
        self.assertEqual(g_lo.level, "low")
        g_unm = build_confidence_gate({"total_dmg_rel_err": 0.001, "ct_mismatch_count": 0, "unmodeled_effects": [{"effect_type": 999}]})
        self.assertEqual(g_unm.level, "low")

        # First divergence detection
        def _mk_row(ct: int, ldr: int, ex0: str) -> CtRow:
            return CtRow(
                step=1, wave=1, ct=ct, sub_beat=0, ct_label=str(ct), kind="ATTACK",
                leader_slot=ldr, actor_slots=[0, 1],
                cells=[
                    CtCell(slot=0, unit_name="A", acted=True, is_leader=(ldr == 0), action_kind=ex0),
                    CtCell(slot=1, unit_name="B", acted=True, is_leader=(ldr == 1), action_kind="EX2"),
                ],
                sisters=[], target_slot=0, target_label="T1",
                ex_before=300, ex_after=100, ex_overflow=0, rush_before=0, rush_after=5, turn_damage=1000,
            )

        div = find_first_divergence([_mk_row(2, 0, "EX1")], [_mk_row(2, 1, "EX2")])
        self.assertIsNotNone(div)
        self.assertEqual(div.ct, 2)
        self.assertIn("改由 B 做队长", div.reason)
        self.assertIn("改放 EX2", div.reason)

    def test_minimal_edits_pin_until_ct_force_min_ct_and_safe_mode(self):
        init = _make_mini_battle_state()
        # Suboptimal actual decision: S0 leads with Normal+Normal (wastes S1 Dark advantage & EX2 nuke!)
        actual_decs = [
            ActionDecision(ct=0, kind="ATTACK", leader_slot=0, target_slot=0, ex_choices={0: 0, 1: 0}),
            ActionDecision(ct=3, kind="ATTACK", leader_slot=2, target_slot=0, ex_choices={2: 0}),
        ]
        act_replay = init.clone()
        step_until_player_decision(act_replay)
        for d in actual_decs:
            if act_replay.done:
                break
            apply_player_decision(act_replay, d, record_details=True)
            step_until_player_decision(act_replay)

        edits = compute_minimal_edits(
            initial_state=init,
            actual_decisions=actual_decs,
            actual_replay=act_replay,
            objective="total_war",
            top_k=3,
        )
        self.assertGreaterEqual(len(edits), 1)
        self.assertGreater(edits[0].damage_gain, 0)

        # Pin until CT 0: first decision must match actual_decs[0] exactly
        res_pin = run_beam_search(
            init,
            objective="total_war",
            beam_width=8,
            max_decisions=10,
            seed_decisions=actual_decs,
            pin_until_ct=0,
        )
        # With pin_until_ct=1, step 0 (ct=0) is locked to actual_decs[0] (leader=0, Normal+Normal)
        res_pin1 = run_beam_search(
            init,
            objective="total_war",
            beam_width=8,
            max_decisions=10,
            seed_decisions=actual_decs,
            pin_until_ct=1,
        )
        self.assertGreaterEqual(len(res_pin1.best_state.history), 1)
        self.assertEqual(res_pin1.best_state.history[0].decision.leader_slot, 0)
        self.assertEqual(res_pin1.best_state.history[0].decision.ex_choices, {0: 0, 1: 0})
        # Optimal table from detailed replay includes Sister and 3 unit cells
        unames, opt_rows = build_optimal_ct_table(res_pin.best_state)
        self.assertEqual(len(unames), 3)
        self.assertGreaterEqual(len(opt_rows), 1)
        self.assertIn("光修女", opt_rows[0].sisters)

        # Safe mode & robustness highest_risk_ct
        res_safe = run_beam_search(init, objective="total_war", beam_width=8, max_decisions=8, mode="safe")
        rob = evaluate_plan_robustness(init, [h.decision for h in res_safe.best_state.history], trials=10)
        self.assertEqual(rob["trials"], 10)
        self.assertIn("passed_trials", rob)
        self.assertIn("highest_risk_ct", rob)

    def test_golden_fixture_full_pipeline_csv_and_html_offline(self):
        golden = os.path.normpath(os.path.join(SOLVER_DIR, "..", "tests", "fixtures", "golden_multiwave_strict.jsonl"))
        self.assertTrue(os.path.exists(golden), f"missing golden fixture: {golden}")
        report = analyze_battle_file(golden, objective="total_war", beam_width=8, force_min_ct=True)
        ct_tables = report["ct_tables"]
        self.assertEqual(ct_tables["confidence_gate"]["level"], "high")
        self.assertTrue(ct_tables["force_min_ct"])
        # All acted cells in optimal table under force_min_ct must be locked
        for r in ct_tables["optimal_rows"]:
            for c in r["cells"]:
                if c["acted"] and c["return_ct"]:
                    self.assertTrue(c["is_ct_locked"])

        md = render_markdown_report(report)
        self.assertIn("表 A：我方 5 角色逐 CT 实战操作表", md)
        self.assertIn("表 B：我方 5 角色逐 CT 最优建议表", md)
        self.assertIn("极简手抄版", md)

        html_out = render_html_report(report)
        self.assertNotIn("http://", html_out)
        self.assertNotIn("https://", html_out)
        self.assertIn("btn-layout-side", html_out)
        self.assertIn("chk-expand-empty", html_out)
        self.assertIn("btn-copy-compact", html_out)

        # Verify UTF-8 with BOM CSV export
        with tempfile.TemporaryDirectory() as td:
            csv_path = os.path.join(td, "test_actual.csv")
            from reconcile_replay import _rows_from_dicts
            export_ct_table_csv(_rows_from_dicts(ct_tables["actual_rows"]), ct_tables["unit_names"], csv_path)
            with open(csv_path, "rb") as bf:
                self.assertTrue(bf.read(3) == b"\xef\xbb\xbf")
            with open(csv_path, "r", encoding="utf-8-sig", newline="") as tf:
                parsed = list(csv.reader(tf))
            self.assertGreaterEqual(len(parsed), 2)
            self.assertEqual(parsed[0][0], "Wave")

    def test_ai_plan_adjustment_and_side_by_side_sync(self):
        import json
        from plan_adjuster import apply_plan_adjustments

        init = _make_mini_battle_state()
        actual_decs = [
            ActionDecision(ct=0, kind="ATTACK", leader_slot=0, target_slot=0, ex_choices={0: 0, 1: 0}),
            ActionDecision(ct=3, kind="ATTACK", leader_slot=2, target_slot=0, ex_choices={2: 0}),
        ]
        beam_res = run_beam_search(init, objective="total_war", beam_width=8, max_decisions=6)
        plan_spec = {
            "base": "actual",
            "author": "AI Analyst",
            "title": "测试AI调优",
            "summary": "改由暗主C做队长并释放EX2",
            "edits": [
                {"step": 1, "ct": 0, "leader_slot": 1, "ex_choices": {"1": 2}, "reason": "火/暗主C切队长并开EX2"}
            ],
        }
        adj_state, meta = apply_plan_adjustments(plan_spec, init, actual_decs, beam_res.best_state)
        self.assertTrue(meta["applied"])
        self.assertEqual(meta["adjusted_cts"], [0])
        self.assertEqual(adj_state.history[0].decision.leader_slot, 1)
        self.assertEqual(adj_state.history[0].decision.ex_choices.get(1), 2)

        # End-to-end --plan on golden fixture + HTML side-by-side sync & AI banner
        golden = os.path.normpath(os.path.join(SOLVER_DIR, "..", "tests", "fixtures", "golden_multiwave_strict.jsonl"))
        with tempfile.TemporaryDirectory() as td:
            plan_file = os.path.join(td, "custom_plan.json")
            with open(plan_file, "w", encoding="utf-8") as fh:
                json.dump(
                    {
                        "base": "beam",
                        "author": "AI Analyst",
                        "title": "Golden AI 调优",
                        "summary": "保留主轴并补充说明",
                        "edits": [{"step": 1, "reason": "首拍确认"}],
                    },
                    fh,
                    ensure_ascii=False,
                )
            rep = analyze_battle_file(golden, objective="total_war", beam_width=8, plan_path=plan_file)
            self.assertIsNotNone(rep.get("plan_adjustment"))
            self.assertTrue(rep["plan_adjustment"]["applied"])
            md = render_markdown_report(rep)
            self.assertIn("AI 调优最终版", md)
            html_out = render_html_report(rep)
            self.assertIn("syncSideBySideRowHeights", html_out)
            self.assertIn("ai-plan-box", html_out)
            self.assertIn("Golden AI 调优", html_out)

    def test_ex2plus_spec_gauge_tracking_timeline_and_rendering(self):
        # Synthetic battle testing:
        #   - S0 (EX-only gauge max=2, spec_max_uses=1 -> retires to 0/0 after 1 EX2+ cast)
        #   - S1 (party EX-count gauge max=6 -> gains ex1*1 + ex2*2 across party casts)
        ex1 = SimSkill(skill_id=201, name="BaseEX1", cost_ex=100, effects=[SimEffect(effect_type=100, v1=10000, target=2)])
        ex2 = SimSkill(skill_id=202, name="BaseEX2", cost_ex=180, effects=[SimEffect(effect_type=100, v1=20000, target=2)])
        ex2_plus = SimSkill(skill_id=203, name="AwakeEX2+", cost_ex=90, effects=[SimEffect(effect_type=100, v1=40000, target=2)])

        u0 = SimUnit(
            slot=0, is_player=True, unit_id=10, name="限次觉醒角", attr=3, camp=1, role=4,
            base_atk=4000, crit_rate=100.0, min_wt=5, max_wt=5, charge_wt=5, weight=30, ex_rate=250,
            ct_pos=0, skills=[ex1, ex2], specific_skills=[ex2_plus],
            spec_gauge_max=2, spec_ex_only=True, spec_max_uses=1,
        )
        u1 = SimUnit(
            slot=1, is_player=True, unit_id=11, name="全队充能角", attr=4, camp=2, role=1,
            base_atk=5000, crit_rate=100.0, min_wt=5, max_wt=5, charge_wt=5, weight=30, ex_rate=250,
            ct_pos=0, skills=[ex1, ex2], specific_skills=[ex2_plus],
            spec_gauge_max=6, spec_ex_only=False, spec_max_uses=0,
        )
        e0 = SimUnit(
            slot=0, is_player=False, unit_id=900, name="Boss", attr=1, camp=3, role=0,
            base_atk=1000, crit_rate=0.0, min_wt=30, max_wt=30, charge_wt=10, weight=100, ex_rate=50,
            is_boss=True, ct_pos=30,
        )
        st = BattleState(
            ct=0, max_ct=25, wave=1, enemy_hp=999_999_999, enemy_max_hp=999_999_999, infinite_hp=True,
            player_ex=400, allies=[u0, u1], enemies=[e0],
        )

        # Beat 1 (CT 0): S0 EX1 (+1 personal), S1 EX2 (+2 party) -> S0=1/2, S1=3/6
        # Beat 2 (CT 5): S0 EX1 (+1 -> 2/2 enters EX2+!), S1 EX2 (+2 -> 6/6 enters EX2+!)
        # Beat 3 (CT 10): S0 casts EX2+ (retires to 0/0!), S1 holds EX2+ (casts Normal -> unspent!)
        decs = [
            ActionDecision(ct=0, kind="ATTACK", leader_slot=0, target_slot=0, ex_choices={0: 1, 1: 2}),
            ActionDecision(ct=5, kind="ATTACK", leader_slot=0, target_slot=0, ex_choices={0: 1, 1: 2}),
            ActionDecision(ct=10, kind="ATTACK", leader_slot=0, target_slot=0, ex_choices={0: 2, 1: 0}),
            ActionDecision(ct=15, kind="ATTACK", leader_slot=0, target_slot=0, ex_choices={0: 1, 1: 0}),
        ]
        step_until_player_decision(st)
        for d in decs:
            if st.done:
                break
            apply_player_decision(st, d, record_details=True)
            step_until_player_decision(st)

        unames, rows = build_optimal_ct_table(st)
        self.assertEqual(len(rows), 4)
        # Beat 3 (CT 10): BOTH units enter EX2+; S0 immediately casts AwakeEX2+, S1 holds EX2+
        self.assertTrue(rows[2].cells[0].entered_ex2plus)
        self.assertTrue(rows[2].cells[0].is_awakening_skill)
        self.assertIn("★进EX2+", rows[2].cells[0].display)
        self.assertTrue(rows[2].cells[1].entered_ex2plus)
        self.assertFalse(rows[2].cells[1].is_awakening_skill)
        self.assertEqual(rows[2].ex2plus_entered_names, ["限次觉醒角", "全队充能角"])

        # Beat 4 (CT 15): S0 retired (spec_gauge_max==0, not ready); S1 still holding EX2+ ready!
        self.assertEqual(rows[3].cells[0].spec_gauge_max, 0)
        self.assertFalse(rows[3].cells[0].is_ex2plus_ready)
        self.assertFalse(rows[3].cells[1].entered_ex2plus)
        self.assertTrue(rows[3].cells[1].is_ex2plus_ready)
        self.assertIn("⚡就绪", rows[3].cells[1].display)

        tl = build_ex2plus_timeline(rows, unames, max_ct=25)
        self.assertEqual(tl["total_entries"], 2)
        self.assertEqual(tl["total_casts"], 1)
        self.assertEqual(tl["total_unspent"], 1)
        self.assertEqual(tl["per_unit"][0]["summary"], "CT10进→CT10放")
        self.assertEqual(tl["per_unit"][1]["summary"], "CT10进→未释放")

        # Verify Markdown & HTML rendering of EX2+ section
        fake_report = {
            "file": "ex2_test.jsonl",
            "battle_ref": "TEST-EX2-001",
            "stage_name": "EX2+测试",
            "objective": "total_war",
            "mode": "greedy",
            "pin_until_ct": 0,
            "force_min_ct": False,
            "reconcile": {"total_segments": 1, "exact_matches": 1, "approx_matches": 0, "unexplained": 0, "max_cs_py_drift": 0.0, "cs_residual_hp": 0},
            "calibration": {"tier": "L1", "total_dmg_rel_err": 0.0, "ct_mismatch_count": 0, "ex_mismatch_count": 0, "unmodeled_effects": [], "l1_gate_pass": True},
            "actual_replay": {"result": "TIME_LIMIT", "steps": 4, "end_ct": 20, "remaining_ct": 5, "total_damage": 1000, "max_turn_damage": 500, "max_single_hit": 500, "overkill": 0, "max_rush": 10, "total_ex_overflow": 0, "total_war_score": 100.0, "timeline": []},
            "optimal_strategy": {"result": "TIME_LIMIT", "steps": 4, "explored_nodes": 1, "tt_pruned": 0, "beam_width": 8, "robustness": None, "truncated_at_ct": None, "end_ct": 20, "remaining_ct": 5, "total_damage": 1000, "max_turn_damage": 500, "max_single_hit": 500, "overkill": 0, "max_rush": 10, "total_ex_overflow": 0, "total_war_score": 100.0, "score_gain": 0.0, "damage_gain": 0, "timeline": []},
            "ct_tables": {
                "unit_names": unames,
                "max_ct": 25,
                "actual_total_damage": 1000,
                "optimal_total_damage": 1000,
                "actual_rows": [r.to_dict() for r in rows],
                "optimal_rows": [r.to_dict() for r in rows],
                "first_divergence": None,
                "confidence_gate": build_confidence_gate({"total_dmg_rel_err": 0.0, "ct_mismatch_count": 0, "unmodeled_effects": []}).to_dict(),
                "minimal_edits": [],
                "ex2plus_timeline": {"actual": tl, "optimal": tl},
                "compact_optimal_text": render_compact_chart(rows),
            },
            "divergences": [],
            "mistakes": [],
        }
        md = render_markdown_report(fake_report)
        self.assertIn("1B-2. EX2+（觉醒/特化技）进入与释放周期对照", md)
        self.assertIn("CT10进→CT10放", md)
        self.assertIn("CT10进→未释放", md)
        html_out = render_html_report(fake_report)
        self.assertIn("ex2plus-timeline-box", html_out)
        self.assertIn("★进EX2+", html_out)
        self.assertNotIn("http://", html_out)
        self.assertNotIn("https://", html_out)

    def test_live_0015_ex2plus_18_of_18_exact_parity(self):
        log_0015 = os.path.normpath(
            os.path.join(SOLVER_DIR, "..", "..", "BepInEx", "plugins", "TskAnalyzer", "logs", "B-261130-010800-0015.jsonl")
        )
        if not os.path.exists(log_0015):
            self.skipTest("local 0015 log not present")
        from engine import build_state_from_roster, extract_recorded_ct_streams
        from reconcile_replay import extract_actual_decisions, load_jsonl, replay_actual_timeline
        from roster_loader import load_roster_from_events

        evs = load_jsonl(log_0015)
        unames, act_rows = build_actual_ct_table(evs)
        init = build_state_from_roster(load_roster_from_events(evs))
        pb, pr, er = extract_recorded_ct_streams(evs)
        decs = extract_actual_decisions(evs)
        sim = replay_actual_timeline(init, decs, pb, "avg", pr, er)
        _, sim_rows = build_optimal_ct_table(sim, unit_names_override=unames)

        tl_act = build_ex2plus_timeline(act_rows, unames, max_ct=30)
        tl_sim = build_ex2plus_timeline(sim_rows, unames, max_ct=30)
        self.assertEqual(tl_act["total_entries"], 18)
        self.assertEqual(tl_sim["total_entries"], 18)
        for au, su in zip(tl_act["per_unit"], tl_sim["per_unit"]):
            self.assertEqual(au["enter_cts"], su["enter_cts"], f"mismatch for {au['unit_name']}")
            self.assertEqual(au["cast_cts"], su["cast_cts"], f"cast mismatch for {au['unit_name']}")

    def test_review_fixes_5ct_lock_safe_budget_and_tail_mismatch(self):
        import logging

        # 1. Non-3005 unit with reduced CT range 5~7 rolling lucky 5 must NOT be mislabeled locked!
        events_lucky5 = [
            {
                "type": "battle_start",
                "battle_ref": "TEST-LUCKY5",
                "time_limit_ct": 20,
                "player_init_ex": 200,
                "allies": [
                    {
                        "slot": 0, "is_player": True, "unit_id": 2001, "name": "随机5至7",
                        "attr": 1, "camp": 1, "role": 1, "hp": 5000, "atk": 3000, "crit": 500,
                        "min_wt": 10, "max_wt": 14, "charge_wt": 10, "weight": 30, "ex_rate": 150,
                        "skills": [],
                    },
                    {
                        "slot": 1, "is_player": True, "unit_id": 2002, "name": "真锁定5",
                        "attr": 1, "camp": 1, "role": 1, "hp": 5000, "atk": 3000, "crit": 500,
                        "min_wt": 10, "max_wt": 14, "charge_wt": 10, "weight": 30, "ex_rate": 150,
                        "skills": [],
                    },
                ],
            },
            {
                "type": "tick_snapshot", "ct": 1, "wave": 1, "ally_ex": 200, "rush": 0,
                "units": [
                    # S0 has 50% CT reduction -> range 5~7 (NOT locked even when rolling 5!)
                    {"slot": 0, "is_player": True, "ct_pos": 0, "arrive": True, "min_wt": 5, "max_wt": 7, "buffs": [{"type": 302, "val": 5000, "rem_ct": 10}]},
                    # S1 has 70% CT reduction -> range 5~5 (genuinely locked at 5!)
                    {"slot": 1, "is_player": True, "ct_pos": 0, "arrive": True, "min_wt": 5, "max_wt": 5, "buffs": [{"type": 302, "val": 7000, "rem_ct": 10}]},
                ],
            },
            {"type": "action_commit", "seq": 1, "ct": 1, "wave": 1, "is_player": True, "command": "Attack", "leader_slot": 0, "target_slot": 0, "actors": [0, 1], "return_ct": [5, 5], "player_ex_before": 200},
        ]
        _, rows_l5 = build_actual_ct_table(events_lucky5)
        self.assertEqual(len(rows_l5), 1)
        c0, c1 = rows_l5[0].cells[0], rows_l5[0].cells[1]
        self.assertEqual(c0.return_ct, 5)
        self.assertFalse(c0.is_ct_locked)
        self.assertNotIn("🔒", c0.display)
        self.assertIn("5~7", c0.display)
        self.assertTrue(c1.is_ct_locked)
        self.assertIn("🔒", c1.display)

        # 2. mode="safe" with time_budget_ms runs reduced rerank when budget remains, and logs warning when exhausted
        init = _make_mini_battle_state()
        res_safe_budget = run_beam_search(init, objective="total_war", beam_width=6, max_decisions=6, mode="safe", time_budget_ms=2000.0)
        self.assertIn(res_safe_budget.safe_rerank_status, ("applied_reduced", "single_candidate"))

        with self.assertLogs("beam_search", level=logging.WARNING) as cm:
            res_safe_tiny = run_beam_search(init, objective="total_war", beam_width=12, max_decisions=10, mode="safe", time_budget_ms=5.0)
        self.assertEqual(res_safe_tiny.safe_rerank_status, "skipped_budget")
        self.assertTrue(any("time_budget_ms" in msg for msg in cm.output))

        # 3. compute_minimal_edits records tail EX degradation when an early EX upgrade starves a later EX beat
        st_ex = _make_mini_battle_state()
        st_ex.sisters = []
        st_ex.player_ex = 150
        for u in st_ex.allies:
            u.ex_rate = 100
        # Actual: CT0 S1 Normal (150+26+26=202), CT3 S2 EX2 (202+26=228>=200, fires!).
        # Editing CT0 S1 Normal -> EX2 (200 EX) gives higher damage (Dark 1.5x 7000 ATK), but leaves 2+26=28 EX -> starves CT3 S2 EX2!
        decs_starve = [
            ActionDecision(ct=0, kind="ATTACK", leader_slot=1, target_slot=0, ex_choices={0: 0, 1: 0}),
            ActionDecision(ct=3, kind="ATTACK", leader_slot=2, target_slot=0, ex_choices={2: 2}),
        ]
        rep_starve = st_ex.clone()
        step_until_player_decision(rep_starve)
        for d in decs_starve:
            if rep_starve.done:
                break
            apply_player_decision(rep_starve, d, record_details=True)
            step_until_player_decision(rep_starve)

        edits = compute_minimal_edits(st_ex, decs_starve, rep_starve, objective="total_war", top_k=3)
        ex_edits = [e for e in edits if e.edit_type == "EX_CHANGE" and e.ct == 0]
        self.assertTrue(ex_edits, "expected CT0 EX_CHANGE minimal edit")
        self.assertGreaterEqual(ex_edits[0].tail_skipped_ex_steps, 1)
        self.assertIn(3, ex_edits[0].tail_affected_cts)
        self.assertIn("EX 降级/跳过", ex_edits[0].tail_warning)

    def test_multi_copy_enemy_slots_414_20ct_mark_expiry_and_716_cleanup(self):
        from engine import build_state_from_roster
        from roster_loader import load_roster_from_events

        # Multi-copy enemy wave (3 copies of same unit_key) must receive distinct slots 0, 1, 2
        # so single-target 20CT 414 marks apply per-target and expire independently!
        events = [
            {
                "type": "battle_start",
                "battle_ref": "TEST-MULTI-ENEMY-414",
                "time_limit_ct": 30,
                "player_init_ex": 400,
                "allies": [
                    {
                        "slot": 0, "is_player": True, "unit_id": 1001, "name": "标记手",
                        "attr": 3, "camp": 1, "role": 2, "hp": 9000, "atk": 4000, "crit": 1500,
                        "min_wt": 5, "max_wt": 5, "charge_wt": 5, "weight": 30, "ex_rate": 200,
                        "skills": [
                            {"id": -1, "sk_type": 1, "name": "EX1", "cost_ex": 90, "lv": 10, "effects": [{"type": 100, "v1": 10000, "target": 2}]},
                            {"id": -1, "sk_type": 1, "name": "MarkEX2", "cost_ex": 180, "lv": 10, "effects": [
                                {"type": 414, "v1": 5000, "time": 20, "target": 2},
                                {"type": 100, "v1": 15000, "target": 2},
                            ]},
                            {"id": 90013, "sk_type": 8, "name": "SpecEX2+", "cost_ex": 90, "lv": 10, "effects": [{"type": 100, "v1": 25000, "target": 4}]},
                            {"id": 90014, "sk_type": 8, "name": "AwakeBuff", "cost_ex": 0, "lv": 1, "effects": [{"type": 378, "v1": 30000, "time": 9999, "target": 1}]},
                            {"id": 90015, "sk_type": 8, "name": "AwakeExit", "cost_ex": 0, "lv": 1, "effects": [{"type": 716, "v1": 378, "time": -1, "target": 1}]},
                        ],
                    }
                ],
                "enemies": [
                    {"slot": 0, "is_player": False, "unit_id": 5001, "unit_key": "BOSS_COPY", "name": "分身Boss", "attr": 1, "hp": 100000000, "atk": 500, "min_wt": 30, "max_wt": 30, "weight": 100, "skills": []}
                ],
                "waves": [
                    {"wave": 1, "is_boss": True, "enemy_hp": 100000000, "enemy_max_hp": 100000000, "enemy_stun": 10, "enemy_keys": ["BOSS_COPY", "BOSS_COPY", "BOSS_COPY"]}
                ],
            }
        ]
        roster = load_roster_from_events(events)
        st = build_state_from_roster(roster)
        self.assertEqual([e.slot for e in st.enemies], [0, 1, 2])
        # Basis-point crit=1500 -> 15.0% (not 100%!)
        self.assertAlmostEqual(st.allies[0].crit_rate_total(), 15.0, places=2)

        # Apply 414 mark to E1 (slot 1) only -> E1 gets 50% named debuff while E0 & E2 remain 0%
        st.allies[0].ct_pos = 0
        apply_player_decision(st, ActionDecision(ct=0, kind="ATTACK", leader_slot=0, target_slot=1, ex_choices={0: 2}), record_details=True)
        self.assertEqual(st.enemies[0].named_debuff_pct(), 0.0)
        self.assertEqual(st.enemies[1].named_debuff_pct(), 50.0)
        self.assertEqual(st.enemies[2].named_debuff_pct(), 0.0)

        # After 20 ticks, E1's 20CT 414 mark expires back to 0%
        for _ in range(20):
            st.enemies[1].tick_buffs()
        self.assertEqual(st.enemies[1].named_debuff_pct(), 0.0)

        # Awakening 716 exit cleanup removes 378 buff when SpecEX2+ is cast
        u0 = st.allies[0]
        u0.is_awakening = True
        u0.add_buff(378, 300.0, 9999)
        self.assertTrue(u0.has_transform())
        u0.ct_pos = 0
        st.player_ex = 400
        apply_player_decision(st, ActionDecision(ct=5, kind="ATTACK", leader_slot=0, target_slot=0, ex_choices={0: 2}), record_details=True)
        self.assertFalse(u0.is_awakening)
        self.assertFalse(u0.has_transform())

        # Universal continuous expected crit works even when base crit_rate <= 100 (e.g. 0% base + 50% buff -> B=1.25)
        u_low = SimUnit(slot=0, is_player=True, unit_id=99, name="ZeroCritBase", attr=1, camp=1, role=1, base_atk=5000, crit_rate=0, ct_pos=0)
        u_low.add_buff(301, 50.0, 10)
        e_dummy = SimUnit(slot=0, is_player=False, unit_id=900, name="Dummy", attr=1, camp=3, role=0, base_atk=100, ct_pos=20)
        st_c = BattleState(ct=0, max_ct=10, wave=1, enemy_hp=1_000_000, enemy_max_hp=1_000_000, allies=[u_low], enemies=[e_dummy])
        apply_player_decision(st_c, ActionDecision(ct=0, kind="ATTACK", leader_slot=0, target_slot=0, ex_choices={0: 0}), record_details=True)
        self.assertAlmostEqual(st_c.history[0].segments[0].brackets["B"], 1.25, places=3)


if __name__ == "__main__":
    unittest.main()
