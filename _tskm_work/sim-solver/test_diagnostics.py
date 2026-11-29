#!/usr/bin/env python3
"""
Unit tests for WP-2 Task 2.1 (4 mistake detectors + 0 false-positive control)
and Task 2.2 (zero-CDN standalone HTML report generation).
Strictly ASCII stdout for Windows GBK console safety.
"""

from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from diagnostics import analyze_mistakes
from engine import (
    ActionDecision,
    BattleState,
    SimBuff,
    SimEffect,
    SimSkill,
    SimUnit,
    apply_player_decision,
    step_until_player_decision,
)
from html_report import render_html_report
from reconcile_replay import analyze_battle_file
from test_solver import build_golden_suboptimal_battle_jsonl


class DiagnosticsAndHtmlReportTests(unittest.TestCase):
    def test_1_detects_ex_overflow(self) -> None:
        ally = SimUnit(slot=0, is_player=True, unit_id=1, name="Charger", attr=4, base_atk=5000, ex_rate=150, ct_pos=0)
        enemy = SimUnit(slot=0, is_player=False, unit_id=9, name="Boss", attr=5, base_atk=1000, ct_pos=25)
        init = BattleState(player_ex=370, enemy_hp=500000, enemy_max_hp=500000, allies=[ally], enemies=[enemy])
        actual = init.clone()
        apply_player_decision(actual, ActionDecision(ct=0, kind="CHARGE", leader_slot=0, target_slot=0))
        mistakes = analyze_mistakes(init, actual)
        cats = [m["category"] for m in mistakes]
        self.assertIn("EX_OVERFLOW", cats)
        m = next(x for x in mistakes if x["category"] == "EX_OVERFLOW")
        self.assertGreater(m["detail"]["wasted_ex"], 0)
        self.assertGreater(m["damage_loss"], 0)
        self.assertGreater(m["score_loss"], 0)

    def test_2_detects_pre_burst_buff_expiry(self) -> None:
        # Ally has a huge +200% ATK buff with 3 CT remaining; acts at CT 5 -> expired at CT 3 (2 CT early!)
        nuke = SimSkill(skill_id=202, name="SuperNova", cost_ex=200, effects=[SimEffect(effect_type=100, v1=70000, target=2)])
        ally = SimUnit(
            slot=0, is_player=True, unit_id=1, name="Carry", attr=4, base_atk=8000, crit_rate=100, ct_pos=5,
            skills=[nuke, nuke],
            buffs=[SimBuff(skill_type=300, value=200.0, rem_ct=3)],
        )
        enemy = SimUnit(slot=0, is_player=False, unit_id=9, name="Boss", attr=5, base_atk=1000, ct_pos=25)
        init = BattleState(player_ex=250, enemy_hp=500000, enemy_max_hp=500000, allies=[ally], enemies=[enemy])
        # Use a dummy ally at CT 0 so the first step advances from CT 0 -> CT 5 and records buff expiry at CT 3
        helper = SimUnit(slot=1, is_player=True, unit_id=2, name="Helper", attr=4, base_atk=2000, ct_pos=0, min_wt=15, max_wt=15)
        init.allies.append(helper)

        actual = init.clone()
        step_until_player_decision(actual)
        apply_player_decision(actual, ActionDecision(ct=0, kind="ATTACK", leader_slot=1, target_slot=0))
        step_until_player_decision(actual)
        apply_player_decision(actual, ActionDecision(ct=actual.ct, kind="ATTACK", leader_slot=0, target_slot=0, ex_choices={0: 2}))

        mistakes = analyze_mistakes(init, actual)
        cats = [m["category"] for m in mistakes]
        self.assertIn("PRE_BURST_BUFF_EXPIRY", cats, f"expected PRE_BURST_BUFF_EXPIRY in {mistakes}")
        m = next(x for x in mistakes if x["category"] == "PRE_BURST_BUFF_EXPIRY")
        self.assertGreater(m["damage_loss"], 0)
        self.assertGreater(m["score_loss"], 0)

    def test_3_detects_unison_leader_order_mistake(self) -> None:
        # Slot 0: Fire (disadvantage 0.5x vs Water Boss) | Slot 1: Thunder (advantage 1.5x vs Water Boss) + DEF breaker!
        # Choosing Slot 0 as leader loses huge Unison attribute advantage AND delays stun break!
        fire_u = SimUnit(slot=0, is_player=True, unit_id=1, name="FireUnit", attr=1, role=1, base_atk=8000, crit_rate=0, ct_pos=0)
        thunder_u = SimUnit(slot=1, is_player=True, unit_id=2, name="ThunderDef", attr=3, role=4, base_atk=4000, crit_rate=0, ct_pos=0)
        water_boss = SimUnit(slot=0, is_player=False, unit_id=9, name="WaterBoss", attr=2, base_atk=1000, ct_pos=25, is_boss=True)
        init = BattleState(
            player_ex=100, enemy_hp=500000, enemy_max_hp=500000,
            enemy_stun_gauge=2, enemy_max_stun_gauge=4,
            allies=[fire_u, thunder_u], enemies=[water_boss],
        )
        actual = init.clone()
        apply_player_decision(actual, ActionDecision(ct=0, kind="ATTACK", leader_slot=0, target_slot=0))

        mistakes = analyze_mistakes(init, actual)
        cats = [m["category"] for m in mistakes]
        self.assertIn("UNISON_LEADER_ORDER", cats, f"expected UNISON_LEADER_ORDER in {mistakes}")
        m = next(x for x in mistakes if x["category"] == "UNISON_LEADER_ORDER")
        self.assertEqual(m["detail"]["better_leader"], "ThunderDef")
        self.assertGreater(m["damage_loss"], 0)
        self.assertGreater(m["score_loss"], 0)

    def test_4_detects_1ct_loop_break(self) -> None:
        # Puller at 0 CT has affordable EX1 (pull 5 CT) while Partner is sitting at 5 CT floor.
        # Skipping pull EX1 leaves Partner at 5 CT instead of bridging 5 CT -> 1 CT!
        pull_sk = SimSkill(skill_id=101, name="PullAll", cost_ex=100, effects=[SimEffect(effect_type=705, v1=5, target=3)])
        puller = SimUnit(slot=0, is_player=True, unit_id=1, name="Puller", attr=4, base_atk=4000, ct_pos=0, min_wt=12, max_wt=12, skills=[pull_sk])
        partner = SimUnit(slot=1, is_player=True, unit_id=2, name="Partner", attr=4, base_atk=6000, ct_pos=5, min_wt=12, max_wt=12)
        enemy = SimUnit(slot=0, is_player=False, unit_id=9, name="Boss", attr=5, base_atk=1000, ct_pos=25)
        init = BattleState(player_ex=150, enemy_hp=500000, enemy_max_hp=500000, allies=[puller, partner], enemies=[enemy])

        actual = init.clone()
        apply_player_decision(actual, ActionDecision(ct=0, kind="ATTACK", leader_slot=0, target_slot=0, ex_choices={0: 0}))

        mistakes = analyze_mistakes(init, actual)
        cats = [m["category"] for m in mistakes]
        self.assertIn("LOOP_1CT_BREAK", cats, f"expected LOOP_1CT_BREAK in {mistakes}")
        m = next(x for x in mistakes if x["category"] == "LOOP_1CT_BREAK")
        self.assertEqual(m["detail"]["pulled_next_ct"], 1)
        self.assertGreater(m["damage_loss"], 0)

    def test_5_zero_false_positives_on_clean_optimal_play(self) -> None:
        # Optimal leader (Thunder vs Water), low EX (no overflow), no expired buffs, pull skill used -> 0 mistakes!
        pull_sk = SimSkill(skill_id=101, name="PullAll", cost_ex=100, effects=[SimEffect(effect_type=705, v1=5, target=3)])
        thunder_u = SimUnit(slot=0, is_player=True, unit_id=1, name="Thunder", attr=3, role=4, base_atk=6000, ct_pos=0, skills=[pull_sk])
        fire_u = SimUnit(slot=1, is_player=True, unit_id=2, name="Fire", attr=1, role=1, base_atk=6000, ct_pos=0)
        partner = SimUnit(slot=2, is_player=True, unit_id=3, name="Partner", attr=3, role=1, base_atk=5000, ct_pos=5)
        water_boss = SimUnit(slot=0, is_player=False, unit_id=9, name="WaterBoss", attr=2, base_atk=1000, ct_pos=25, is_boss=True)
        init = BattleState(
            player_ex=150, enemy_hp=500000, enemy_max_hp=500000,
            enemy_stun_gauge=2, enemy_max_stun_gauge=4,
            allies=[thunder_u, fire_u, partner], enemies=[water_boss],
        )
        actual = init.clone()
        apply_player_decision(actual, ActionDecision(ct=0, kind="ATTACK", leader_slot=0, target_slot=0, ex_choices={0: 1, 1: 0}))

        mistakes = analyze_mistakes(init, actual)
        self.assertEqual(mistakes, [], f"expected 0 false positives on clean play, got: {mistakes}")

    def test_6_html_report_zero_cdn_and_valid_embedded_json(self) -> None:
        with tempfile.TemporaryDirectory(prefix="tskm_html_test_") as tmp:
            jpath = os.path.join(tmp, "B-golden-0001.jsonl")
            build_golden_suboptimal_battle_jsonl(jpath)
            report = analyze_battle_file(jpath, objective="total_war", beam_width=16, max_decisions=15)
            html_text = render_html_report(report)

            self.assertIn("<!DOCTYPE html>", html_text)
            self.assertIn("track-actual", html_text)
            self.assertIn("track-optimal", html_text)
            self.assertIn("node-inspector", html_text)
            # Zero external CDN links!
            self.assertIsNone(re.search(r'<(script|link|img)[^>]+https?://', html_text, re.IGNORECASE))
            # Embedded JSON parses cleanly
            m_json = re.search(r'<script id="report-data" type="application/json">(.*?)</script>', html_text, re.DOTALL)
            self.assertIsNotNone(m_json)
            parsed = json.loads(m_json.group(1).replace("<\\/", "</"))
            self.assertEqual(parsed["battle_ref"], "B-golden-0001")


if __name__ == "__main__":
    unittest.main()
