#!/usr/bin/env python3
"""
Unit tests for team-agnostic EX Overflow & Marginal EX ROI Auditor (ex_audit.py).
Strictly ASCII stdout for Windows GBK console safety.
"""

from __future__ import annotations

import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from ex_audit import audit_ex_allocation
from engine import (
    ActionDecision,
    BattleState,
    SimEffect,
    SimSister,
    SimSkill,
    SimUnit,
    apply_player_decision,
)
from skill_interpreter import compute_dynamic_effect_pct, unit_matches_bitmask


class ExAuditTests(unittest.TestCase):
    def test_exact_ex_delta_overflow_and_same_turn_swap_detection(self) -> None:
        events = [
            {
                "type": "battle_start",
                "battle_ref": "B-exaudit-1",
                "time_limit_ct": 30,
                "allies": [
                    {
                        "slot": 0, "unit_id": 1001, "name": "Support",
                        "skills": [{"id": 11, "name": "SmallBuff", "cost_ex": 180, "effects": [{"type": 300, "v1": 5000, "time": 20, "target": 3}]}],
                    },
                    {
                        "slot": 1, "unit_id": 1002, "name": "Carry",
                        "skills": [{"id": 22, "name": "BigNuke", "cost_ex": 180, "effects": [{"type": 100, "v1": 90000, "target": 2}]}],
                    },
                ],
            },
            # Exact hook ex_delta: 350 + 120 -> 400 (overflow=70)
            {"type": "ex_delta", "seq": 1, "ct": 10, "wave": 1, "is_player": True, "before": 350, "delta": 120, "after": 400, "max_ex": 400, "overflow": 70},
            {"type": "ex_delta", "seq": 2, "ct": 10, "wave": 1, "is_player": True, "before": 400, "delta": -180, "after": 220, "max_ex": 400, "overflow": 0},
            # CT 20: Carry casts BigNuke -> 500,000,000 dmg (sets team high-ROI benchmark)
            {"type": "action_commit", "seq": 1, "ct": 20, "command": "Attack", "actors": [0, 1], "player_ex_before": 220},
            {"type": "action_commit", "seq": 2, "ct": 20, "command": "Ex2", "actor_unit_id": 1002, "actor_name": "Carry:BigNuke", "skill_id": 22, "actual_ex_cost": 180, "player_ex_before": 220},
            {"type": "damage_segment", "ct": 20, "attacker_is_player": True, "attacker_unit_id": 1002, "hit_kind": "Skill", "damage": 500_000_000},
            # CT 29 (endgame, 1 CT left): Support casts SmallBuff instead of Carry casting BigNuke (avail_ex shows BigNuke ready!)
            {
                "type": "action_commit", "seq": 3, "ct": 29, "command": "Attack", "actors": [0, 1], "player_ex_before": 200,
                "avail_ex": [
                    {"slot": 0, "uid": 1001, "ex": 2, "sid": 11, "name": "SmallBuff", "cost": 180, "cd": 0},
                    {"slot": 1, "uid": 1002, "ex": 2, "sid": 22, "name": "BigNuke", "cost": 180, "cd": 0},
                ],
            },
            {"type": "action_commit", "seq": 4, "ct": 29, "command": "Ex2", "actor_unit_id": 1001, "actor_name": "Support:SmallBuff", "skill_id": 11, "actual_ex_cost": 180, "player_ex_before": 200},
            {"type": "damage_segment", "ct": 29, "attacker_is_player": True, "attacker_unit_id": 1001, "hit_kind": "Skill", "damage": 5_000_000},
            {"type": "battle_summary", "end_ct": 30},
        ]
        res = audit_ex_allocation(events)
        ovf = res["overflow"]
        self.assertEqual(ovf["mode"], "exact_hook")
        self.assertEqual(ovf["total_ex_overflow"], 70)
        self.assertEqual(ovf["overflow_count"], 1)
        self.assertGreaterEqual(len(res["low_roi_findings"]), 1)
        self.assertEqual(res["low_roi_findings"][0]["ct"], 29)
        self.assertEqual(res["low_roi_findings"][0]["cast_skill"], "Support:SmallBuff")

    def test_audit_on_real_0005_log_when_present(self) -> None:
        sample = r"D:\dmmplayer\Twinkle_StarKnightsX\BepInEx\plugins\TskAnalyzer\logs\B-261129-232004-0005.jsonl"
        if not os.path.exists(sample):
            self.skipTest("live 0005 log not present")
        with open(sample, "r", encoding="utf-8") as fh:
            ev = [json.loads(line) for line in fh]
        res = audit_ex_allocation(ev)
        self.assertGreater(res["overflow"]["total_ex_overflow"], 0)
        self.assertGreaterEqual(len(res["skill_roi_ranking"]), 5)
        self.assertGreaterEqual(len(res["low_roi_findings"]), 1)

    def test_generic_item4_overwrite_stack_subrace_and_sister(self) -> None:
        # Generic unit with OverWrite (703), Stack gain (746) + 447 scaling, 426 bitmask w/ SubRace=377, and SimSister
        u0 = SimUnit(
            slot=0,
            is_player=True,
            unit_id=9001,
            name="GenericHero",
            camp=2,          # God (bit 2)
            sub_races=[1],   # SubRace=377 -> also Human (bit 1)
            base_atk=10000,
            ct_pos=0,
            skills=[
                SimSkill(
                    skill_id=101,
                    name="BaseEX1",
                    cost_ex=100,
                    effects=[
                        SimEffect(effect_type=703, target=1, v1=1, time=15),
                        SimEffect(effect_type=746, target=1, v1=3, time=0),
                    ],
                ),
                SimSkill(
                    skill_id=102,
                    name="BaseEX2",
                    cost_ex=200,
                    effects=[SimEffect(effect_type=100, target=2, v1=20000)],
                ),
            ],
            specific_skills=[
                SimSkill(
                    skill_id=201,
                    name="SpecEX1",
                    cost_ex=100,
                    effects=[SimEffect(effect_type=447, target=2, v1=2000, v2=500, v3=6000, time=20)],
                ),
                SimSkill(
                    skill_id=202,
                    name="SpecEX2",
                    cost_ex=200,
                    effects=[SimEffect(effect_type=100, target=2, v1=80000)],
                ),
            ],
        )
        enemy = SimUnit(slot=0, is_player=False, unit_id=8001, name="Boss", base_atk=1000, ct_pos=15)
        sister = SimSister(
            slot=0,
            unit_id=7001,
            name="GenericSister",
            gauge_now=180,
            gauge_max=200,
            skills=[SimSkill(skill_id=701, name="SisterAtk", cost_ex=0, effects=[SimEffect(effect_type=300, target=3, v1=12000, time=25)])],
        )

        # Bitmask check: camp=2 (God, bit 2) + sub_race=1 (Human, bit 1) matches camp-mode(2) bitmask=1 (Human)
        self.assertTrue(unit_matches_bitmask(2, 1, u0.attr, u0.camp, u0.sub_races))
        self.assertTrue(unit_matches_bitmask(2, 2, u0.attr, u0.camp, u0.sub_races))
        self.assertFalse(unit_matches_bitmask(2, 4, u0.attr, u0.camp, u0.sub_races))

        # Before awakening -> active_ex_skills() returns BaseEX1/BaseEX2
        self.assertEqual([s.skill_id for s in u0.active_ex_skills()], [101, 102])

        state = BattleState(
            ct=0,
            max_ct=30,
            player_ex=400,
            enemy_hp=1_000_000_000,
            enemy_max_hp=1_000_000_000,
            allies=[u0],
            enemies=[enemy],
            sisters=[sister],
        )
        # Cast BaseEX1 -> triggers 703 (OverWrite -> is_awakening=True) + 746 (stack_level += 3) + Sister auto-trigger (+20 gauge -> >=200)
        dec1 = ActionDecision(ct=0, kind="ATTACK", leader_slot=0, target_slot=0, ex_choices={0: 1})
        apply_player_decision(state, dec1)
        self.assertTrue(u0.is_awakening)
        self.assertEqual(u0.stack_level, 3)
        self.assertEqual([s.skill_id for s in u0.active_ex_skills()], [201, 202])
        self.assertEqual(sister.uses, 1)
        self.assertGreaterEqual(u0.atk_pct_sum(), 120.0)

        # Dynamic 447 scaling: v1=2000 (20%) + v2=500 (5%) * stack_level(3) = 35% (capped at v3=6000=60%)
        pct_447 = compute_dynamic_effect_pct(447, 2000, 500, 6000, [u0], caster_stack_level=u0.stack_level)
        self.assertAlmostEqual(pct_447, 35.0, places=3)

        # Dynamic 426 scaling: v1=1000 (10%) * count(matching camp-mode=2, Human bitmask=1) = 10% for 1 matching unit, 20% for 2
        u1 = SimUnit(slot=1, is_player=True, unit_id=9002, name="HumanAlly", camp=1, base_atk=5000, ct_pos=5)
        pct_426 = compute_dynamic_effect_pct(426, 1000, 2, 1, [u0, u1])
        self.assertAlmostEqual(pct_426, 20.0, places=3)

    def test_infinite_hp_unison_wait_and_initial_buff_hydration(self) -> None:
        from engine import build_state_from_roster, step_until_player_decision
        from roster_loader import load_roster_from_events

        # 1. UNISON_WAIT holds P0 (ct=1) until P1 (ct=4) arrives, logging wait_start_ct=1
        p0 = SimUnit(slot=0, is_player=True, unit_id=1, name="Fast", base_atk=4000, ct_pos=1)
        p1 = SimUnit(slot=1, is_player=True, unit_id=2, name="Mid", base_atk=4000, ct_pos=4)
        en = SimUnit(slot=0, is_player=False, unit_id=99, name="Dummy", base_atk=100, ct_pos=25)
        st = BattleState(ct=0, max_ct=30, enemy_hp=5000, enemy_max_hp=5000, infinite_hp=True, allies=[p0, p1], enemies=[en])
        step_until_player_decision(st)
        self.assertEqual(st.ct, 1)
        self.assertEqual([u.slot for u in st.arrived_allies()], [0])
        apply_player_decision(st, ActionDecision(ct=1, kind="UNISON_WAIT", leader_slot=0, target_slot=0))
        self.assertEqual(st.ct, 4)
        self.assertEqual(st.history[0].ct, 1)
        self.assertEqual([u.slot for u in st.arrived_allies()], [0, 1])

        # 2. infinite_hp does not terminate with WIN when damage exceeds enemy_max_hp
        apply_player_decision(st, ActionDecision(ct=4, kind="ATTACK", leader_slot=0, target_slot=0))
        self.assertGreater(st.total_player_damage, 5000)
        self.assertFalse(st.done)
        self.assertEqual(st.enemy_hp, 1)

        # 3. AfterQTE initial_buffs hydration reproduces exact battle_atk
        events = [
            {
                "type": "battle_start",
                "battle_ref": "B-hydrate-1",
                "time_limit_ct": 30,
                "allies": [{"slot": 0, "unit_id": 1001, "name": "Hero", "atk": 4062, "skills": []}],
                "enemies": [{"slot": 0, "unit_id": 9001, "name": "Boss", "hp": 1_000_000_000, "atk": 100}],
            },
            {
                "type": "tick_snapshot",
                "ct": 0,
                "phase": "AfterQTE",
                "player_team": {"ex": 400, "max_hp": 50000},
                "enemy_team": {"hp": 1_000_000_000, "max_hp": 1_000_000_000},
                "units": [
                    {
                        "slot": 0,
                        "is_player": True,
                        "ct_pos": 1,
                        "base_atk": 4062,
                        "battle_atk": 16898,
                        "buffs": [
                            {"type": 300, "val": 1600, "rem_ct": 9999},
                            {"type": 300, "val": 10000, "rem_ct": 9999},
                            {"type": 300, "val": 10000, "rem_ct": 9999},
                            {"type": 30009, "val": 10000, "rem_ct": 9999},
                        ],
                    }
                ],
            },
            {"type": "battle_summary", "result": "END", "total_player_damage": 2_000_000_000},
        ]
        roster = load_roster_from_events(events)
        self.assertTrue(roster.infinite_hp)
        st2 = build_state_from_roster(roster)
        self.assertTrue(st2.infinite_hp)
        self.assertEqual(st2.allies[0].battle_atk(), 16898)

    def test_negative_one_skill_id_matches_ex2_by_name_not_ex1(self) -> None:
        # Regression: base EX1 & EX2 both carry id=-1 in battle_start; EX2 must match by skill_name, never EX1!
        events = [
            {
                "type": "battle_start",
                "battle_ref": "B-neg1-id",
                "time_limit_ct": 30,
                "allies": [
                    {
                        "slot": 0,
                        "unit_id": 1091001,
                        "name": "Rio",
                        "skills": [
                            {"id": -1, "name": "Impulse", "cost_ex": 90, "effects": [{"type": 100, "v1": 20000, "target": 2}]},
                            {"id": -1, "name": "Lightning", "cost_ex": 180, "effects": [{"type": 414, "v1": 5000, "time": 20, "target": 2}]},
                        ],
                    }
                ],
            },
            {"type": "action_commit", "seq": 1, "ct": 5, "command": "Attack", "actors": [0], "player_ex_before": 200},
            {"type": "action_commit", "seq": 2, "ct": 5, "command": "Ex2", "actor_unit_id": 1091001, "actor_name": "Rio:Lightning", "skill_id": -1, "actual_ex_cost": 180, "player_ex_before": 200},
            {"type": "damage_segment", "ct": 10, "attacker_is_player": True, "attacker_unit_id": 1091001, "hit_kind": "Skill", "damage": 1_000_000_000},
            {"type": "battle_summary", "end_ct": 30},
        ]
        res = audit_ex_allocation(events)
        entry = res["cast_ledger"][0]
        self.assertEqual(entry["skill_name"], "Lightning")
        # Must credit 414 Target (+50% independent F bracket) marginal buff damage > 0!
        self.assertGreater(entry["buff_marginal_dmg"], 100_000_000)

    def test_unmodeled_alert_and_tt_robustness_upgrades(self) -> None:
        from beam_search import evaluate_plan_robustness, run_beam_search
        from html_report import render_html_report
        from reconcile_replay import render_markdown_report
        from skill_interpreter import audit_skill_effects

        # 1. Unknown effect_type on specific_skills is caught and surfaces in both MD & HTML banners
        u0 = SimUnit(
            slot=0, is_player=True, unit_id=3001, name="NewLimited", base_atk=5000, ct_pos=3, min_wt=11, max_wt=15,
            skills=[SimSkill(skill_id=301, name="BaseAtk", cost_ex=90, effects=[SimEffect(effect_type=100, v1=25000, target=2)])],
            specific_skills=[SimSkill(skill_id=302, name="FutureSpec", cost_ex=180, effects=[SimEffect(effect_type=99999, v1=5000, target=3)])],
        )
        en = SimUnit(slot=0, is_player=False, unit_id=9001, name="Boss", base_atk=500, ct_pos=15)
        unmod = audit_skill_effects([u0, en])
        self.assertEqual(len(unmod), 1)
        self.assertEqual(unmod[0].effect_type, 99999)

        # 2. Beam Search best-score TT & multi-seed baseCT robustness assessment
        st = BattleState(ct=0, max_ct=30, player_ex=300, enemy_hp=500000, enemy_max_hp=500000, allies=[u0], enemies=[en])
        bres = run_beam_search(st, objective="max_damage", beam_width=8, max_decisions=6)
        self.assertGreater(bres.explored_nodes, 1)
        rob = evaluate_plan_robustness(st, [h.decision for h in bres.best_state.history], objective="max_damage", trials=8)
        self.assertEqual(rob["trials"], 8)
        self.assertFalse(rob["all_fastest_locked"])
        self.assertGreaterEqual(rob["dmg_p90"], rob["dmg_p50"])
        self.assertGreaterEqual(rob["dmg_p50"], rob["dmg_p10"])

        # 3. Markdown & HTML explicitly render the unmodeled warning banner and robustness stats
        fake_report = {
            "file": "t.jsonl", "battle_ref": "B-test", "stage_name": "Test", "objective": "total_war",
            "reconcile": {"total_segments": 1, "exact_matches": 1, "approx_matches": 0, "unexplained": 0, "max_cs_py_drift": 0.0, "cs_residual_hp": 0},
            "calibration": {"tier": "L2", "l1_gate_pass": False, "total_dmg_rel_err": 0.0, "ct_mismatch_count": 0, "ex_mismatch_count": 0, "unmodeled_effects": [
                {"unit": "NewLimited", "skill_id": 302, "skill": "FutureSpec", "effect_type": 99999, "v1": 5000, "target": 3}
            ]},
            "actual_replay": {"result": "WIN", "end_ct": 10, "remaining_ct": 20, "total_damage": 1000, "max_turn_damage": 1000, "overkill": 0, "max_rush": 2, "total_war_score": 100.0, "timeline": []},
            "optimal_strategy": {"result": "WIN", "beam_width": 8, "explored_nodes": bres.explored_nodes, "tt_pruned": bres.tt_pruned, "robustness": rob, "end_ct": 10, "remaining_ct": 20, "total_damage": 1200, "max_turn_damage": 1200, "overkill": 0, "max_rush": 3, "total_war_score": 120.0, "score_gain": 20.0, "damage_gain": 200, "timeline": []},
            "divergences": [], "mistakes": [], "ex_audit": {},
        }
        md = render_markdown_report(fake_report)
        self.assertIn("[!WARNING]", md)
        self.assertIn("99999", md)
        self.assertIn("稳健率", md)
        html_doc = render_html_report(fake_report)
        self.assertIn("unmodeled-banner", html_doc)
        self.assertIn("99999", html_doc)
        self.assertIn("推荐轴鲁棒性", html_doc)

    def test_wp4_task45_awakening_801_apply_type_and_bitmask_targets(self) -> None:
        from engine import build_state_from_roster
        from roster_loader import load_roster_from_events
        from skill_interpreter import resolve_ally_targets

        events = [
            {
                "type": "battle_start",
                "battle_ref": "B-wp4-45",
                "time_limit_ct": 180,
                "enemy_team_max_hp": 700_000,
                "allies": [
                    {
                        "slot": 0, "unit_id": 1001, "name": "SupA", "attr": 5, "camp": 2, "role": 4, "atk": 2000,
                        "skills": [
                            {"id": -1, "spec_id": -1, "sk_type": 1, "lv": 10, "cost_ex": 90, "name": "Pull",
                             "effects": [{"type": 705, "v1": 3, "target": 23}]},
                            {"id": -1, "spec_id": -1, "sk_type": 1, "lv": 10, "cost_ex": 170, "name": "SupBuff",
                             "effects": [
                                 {"type": 380, "v1": 1800, "v2": 200, "v3": 30000, "time": 30, "target": 50, "target_val": 0, "target_val2": 3},
                                 {"type": 302, "v1": 1000, "time": 25, "target": 3},
                                 {"type": 707, "v1": 2500, "time": 25, "target": 3, "apply_type": 39},
                             ]},
                            {"id": -1, "sk_type": 3, "cost_ex": -1, "effects": [{"type": 801, "v1": 150}]},
                        ],
                    },
                    {
                        "slot": 1, "unit_id": 1002, "name": "CarryB", "attr": 4, "camp": 2, "role": 1, "atk": 5000, "crit": 100,
                        "skills": [
                            {"id": -1, "spec_id": -1, "sk_type": 1, "lv": 10, "cost_ex": 90, "name": "B1", "effects": [{"type": 100, "v1": 10000, "target": 2}]},
                            {"id": -1, "spec_id": -1, "sk_type": 1, "lv": 10, "cost_ex": 180, "name": "B2",
                             "effects": [
                                 {"type": 300, "v1": 30000, "time": 30, "target": 3, "apply_type": 37, "apply_v1": 2, "apply_v2": 2},
                                 {"type": 300, "v1": 30000, "time": 30, "target": 3, "apply_type": 37, "apply_v1": 3, "apply_v2": 2},
                                 {"type": 100, "v1": 20000, "target": 2},
                             ]},
                            {"id": -1, "sk_type": 3, "cost_ex": -1, "effects": [{"type": 801, "v1": 150}]},
                            {"id": 10023, "spec_id": -1, "sk_type": 8, "lv": 10, "cost_ex": 180, "name": "AwakB",
                             "effects": [{"type": 119, "v1": 240000, "v2": 20000, "target": 2}]},
                            {"id": 10024, "spec_id": -1, "sk_type": 8, "lv": 1, "cost_ex": 180, "name": "AwakEntry",
                             "effects": [{"type": 30006, "v1": 0, "time": 15, "target": 1}]},
                            {"id": 10025, "spec_id": -1, "sk_type": 8, "lv": 1, "cost_ex": 180, "name": "AwakExit",
                             "effects": [{"type": 716, "v1": 378, "target": 1}]},
                        ],
                    },
                ],
                "enemies": [{"slot": 0, "unit_id": 9001, "name": "Mob", "attr": 5, "hp": 700_000, "atk": 500}],
            },
            {
                "type": "tick_snapshot", "ct": 0, "phase": "AfterQTE",
                "player_team": {"hp": 50000, "max_hp": 50000, "ex": 400},
                "enemy_team": {"hp": 700_000, "max_hp": 700_000, "stun": 8, "max_stun": 8},
                "units": [
                    {"slot": 0, "is_player": True, "ct_pos": 0, "base_atk": 2000, "buffs": [{"type": 377, "val": 1, "rem_ct": 9999}]},
                    {"slot": 1, "is_player": True, "ct_pos": 4, "base_atk": 5000, "spec_g": 2, "spec_max": 10, "buffs": []},
                    {"slot": 0, "is_player": False, "ct_pos": 15, "base_atk": 500, "buffs": []},
                ],
            },
            {"type": "battle_summary", "result": "END", "total_player_damage": 1_250_000},
        ]
        roster = load_roster_from_events(events)
        self.assertFalse(roster.infinite_hp, "180CT 700k stage with Overkill must NOT be misclassified as infinite_hp")
        st = build_state_from_roster(roster)
        sup, carry = st.allies[0], st.allies[1]
        self.assertEqual(len(sup.skills), 2)
        self.assertEqual(len(carry.skills), 2)
        self.assertEqual(len(carry.specific_skills), 1)
        self.assertEqual(len(carry.awakening_triggers), 1, "716-only exit skill must not be in awakening_triggers")
        self.assertAlmostEqual(sup.skill_power_mult, 1.5, places=4)

        front = resolve_ally_targets(23, sup, st.allies)
        self.assertEqual([u.slot for u in front], [1])
        bm_tgts = resolve_ally_targets(50, sup, st.allies, target_val=0, target_val2=3)
        self.assertEqual([u.slot for u in bm_tgts], [0, 1])

        apply_player_decision(st, ActionDecision(ct=0, kind="ATTACK", leader_slot=0, target_slot=0, ex_choices={0: 2}))
        self.assertAlmostEqual(carry.atk_pct_sum(), 450.0, places=3)
        self.assertAlmostEqual(carry.ct_reduction_pct(), 25.0, places=3)

        carry.ct_pos = 0
        st.player_ex = 400
        apply_player_decision(st, ActionDecision(ct=1, kind="ATTACK", leader_slot=1, target_slot=0, ex_choices={1: 2}))
        self.assertAlmostEqual(carry.atk_pct_sum(), 450.0 + 375.0, places=2)


if __name__ == "__main__":
    unittest.main()
