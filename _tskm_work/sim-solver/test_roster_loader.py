#!/usr/bin/env python3
"""
Unit tests for roster_loader.py and skill_interpreter.py (WP-1 Tasks 1.1 & 1.2).
Strictly ASCII stdout for Windows GBK console safety.
"""

from __future__ import annotations

import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from engine import BattleState, SimUnit, build_state_from_roster
from roster_loader import load_roster_from_events, load_roster_from_file
from skill_interpreter import (
    audit_skill_effects,
    effect_value_scaled,
    resolve_ally_targets,
    validate_overrides_file,
)


class RosterLoaderAndSkillInterpreterTests(unittest.TestCase):
    def test_overrides_schema_validation(self) -> None:
        ov_path = os.path.join(HERE, "skills", "overrides.json")
        schema_path = os.path.normpath(os.path.join(HERE, "..", "..", "schemas", "skill_overrides.schema.json"))
        ok, errs = validate_overrides_file(ov_path, schema_path)
        self.assertTrue(ok, f"overrides.json failed validation: {errs}")

    def test_synthetic_multiwave_and_api_sync_roster(self) -> None:
        events = [
            {
                "type": "api_sync",
                "endpoint": "UnitList",
                "raw_json": json.dumps({"unit_list": [{"unit_id": 1001, "lv": 100}]}),
            },
            {
                "type": "battle_start",
                "battle_ref": "B-syn-wave",
                "stage_name": "MultiWaveTest",
                "time_limit_ct": 120,
                "rocket_start": "PERFECT",
                "rocket_start_advance": 10,
                "player_team_max_hp": 60000,
                "player_init_ex": 200,
                "wave_count": 2,
                "allies": [
                    {
                        "slot": i, "is_player": True, "unit_id": 1000 + i, "name": f"Ally{i+1}",
                        "attr": 4, "camp": 1, "role": 4 if i == 4 else 1, "atk": 5000 + i * 500,
                        "crit": 50, "min_wt": 10, "max_wt": 14, "init_min_wt": 12 + i,
                        "charge_wt": 9, "weight": 80 if i == 4 else 30, "ex_rate": 120,
                        "skills": [
                            {
                                "id": 500 + i, "name": "EX1", "cost_ex": 100,
                                "effects": [{"type": 300, "v1": 5000, "time": 20, "target": 3}],
                            },
                            {
                                "id": 900 + i, "name": "PassiveFast", "cost_ex": -1,
                                "effects": [
                                    {"type": 3005, "v1": 100 if i == 0 else 0, "time": 0, "target": 1},
                                    {"type": 3003, "v1": 3342, "time": 0, "target": 1},
                                ],
                            },
                        ],
                    }
                    for i in range(5)
                ],
                "sisters": [
                    {
                        "slot": 0, "is_player": True, "unit_id": 8001, "name": "Sister1", "init_sister_gauge": 50,
                        "skills": [{"id": 81, "name": "S1P", "cost_ex": -1, "effects": [{"type": 3001, "v1": 1500}]}],
                    },
                    {
                        "slot": 1, "is_player": True, "unit_id": 8002, "name": "Sister2", "init_sister_gauge": 25,
                        "skills": [{"id": 82, "name": "S2P", "cost_ex": -1, "effects": [{"type": 300, "v1": 2500}]}],
                    },
                ],
                "enemies": [
                    {"slot": 0, "is_player": False, "unit_key": "E1", "unit_id": 9001, "name": "MobA", "hp": 50000, "atk": 2000, "init_ex": 50},
                    {"slot": 1, "is_player": False, "unit_key": "E2", "unit_id": 9002, "name": "BossB", "hp": 200000, "atk": 4000, "init_ex": 100},
                ],
                "waves": [
                    {"wave": 1, "is_boss": False, "enemy_hp": 50000, "enemy_max_hp": 50000, "enemy_stun": 4, "enemy_keys": ["E1"]},
                    {"wave": 2, "is_boss": True, "enemy_hp": 200000, "enemy_max_hp": 200000, "enemy_stun": 8, "enemy_keys": ["E2"]},
                ],
            },
            {
                "type": "tick_snapshot",
                "ct": 0, "wave": 1, "phase": "AfterQTE",
                "player_team": {"hp": 60000, "max_hp": 60000, "ex": 200},
                "enemy_team": {"hp": 50000, "max_hp": 50000, "stun": 4, "max_stun": 4},
                "units": [
                    {"slot": 0, "is_player": True, "ct_pos": 2, "base_atk": 5000, "weight": 30, "base_ex_rate": 120},
                    {"slot": 0, "is_player": False, "ct_pos": 15, "base_atk": 2000, "weight": 30, "boss": False},
                ],
            },
        ]
        roster = load_roster_from_events(events)
        self.assertEqual(len(roster.allies), 5)
        self.assertEqual(len(roster.sisters), 2)
        self.assertEqual(len(roster.waves), 2)
        self.assertTrue(roster.allies[0].fastest_ct_lock)
        self.assertFalse(roster.allies[1].fastest_ct_lock)
        self.assertAlmostEqual(roster.allies[0].passive_adv_dmg_pct, 33.42, places=2)
        self.assertAlmostEqual(roster.sisters[0].stage2_base_atk_pct, 15.0, places=2)
        self.assertAlmostEqual(roster.sisters[1].stage4_battle_atk_pct, 25.0, places=2)
        self.assertEqual(roster.waves[0].enemy_team_max_hp, 50000)
        self.assertEqual(roster.waves[1].enemy_team_max_hp, 200000)
        self.assertTrue(roster.waves[1].is_boss)
        self.assertIn("UnitList", roster.api_sync_endpoints)

        st = build_state_from_roster(roster)
        self.assertEqual(len(st.pending_waves), 1)
        self.assertEqual(st.enemy_hp, 50000)

    def test_real_logs_load_and_audit_when_present(self) -> None:
        log_dir = r"D:\dmmplayer\Twinkle_StarKnightsX\BepInEx\plugins\TskAnalyzer\logs"
        sample = os.path.join(log_dir, "B-261129-183301-0003.jsonl")
        if not os.path.exists(sample):
            self.skipTest("live sample log not present")
        roster = load_roster_from_file(sample)
        self.assertEqual(len(roster.allies), 5)
        self.assertEqual(len(roster.sisters), 2)
        self.assertGreaterEqual(len(roster.waves), 1)
        self.assertGreater(roster.waves[0].enemy_team_max_hp, 0)
        st = build_state_from_roster(roster)
        unmodeled = audit_skill_effects(st.allies)
        # 229F team uses standard modeled types -> 0 unmodeled effects!
        self.assertEqual(len(unmodeled), 0, f"unexpected unmodeled effects in 229F: {unmodeled}")

    def test_effect_scale_and_target_resolution(self) -> None:
        # Plain integer vs 0.01% scaling
        self.assertEqual(effect_value_scaled(339, 60), 60.0)
        self.assertEqual(effect_value_scaled(705, 7), 7.0)
        self.assertEqual(effect_value_scaled(300, 30000), 300.0)
        self.assertEqual(effect_value_scaled(414, 5000), 50.0)

        allies = [
            SimUnit(slot=0, is_player=True, unit_id=1, name="A0", attr=4, camp=1, ct_pos=1),
            SimUnit(slot=1, is_player=True, unit_id=2, name="A1", attr=4, camp=2, ct_pos=5),
            SimUnit(slot=2, is_player=True, unit_id=3, name="A2", attr=5, camp=1, ct_pos=12),
        ]
        front = resolve_ally_targets(23, allies[1], allies)
        self.assertEqual([u.slot for u in front], [0])
        last = resolve_ally_targets(25, allies[0], allies)
        self.assertEqual([u.slot for u in last], [2])
        adj = resolve_ally_targets(56, allies[1], allies)
        self.assertEqual([u.slot for u in adj], [0, 2])
        by_attr = resolve_ally_targets(47, allies[0], allies, target_val=4)
        self.assertEqual([u.slot for u in by_attr], [0, 1])

    def test_damage_cut_915_x_925_multiplicative_and_rush_decay(self):
        from skill_interpreter import compute_damage_cut_pct
        from mechanics import build_brackets

        cuts = (
            (915, 60.0, 4, 2),   # 60% Cut vs non-Light (attr != 4)
            (925, 70.0, 100, -1),  # 70% Cut decaying 1% per Rush
        )
        # Non-Light at Rush 0: (1-0.60)*(1-0.70) = 0.12 -> 88% combined cut
        c_dark_r0 = compute_damage_cut_pct(cuts, attacker_attr=5, rush_before=0)
        self.assertAlmostEqual(c_dark_r0, 88.0, places=5)
        b0 = build_brackets(damage_cut_pct=c_dark_r0)
        self.assertAlmostEqual(b0.I, 0.12, places=5)

        # Light at Rush 0: 915 excluded -> only 70% cut (I = 0.30)
        c_light_r0 = compute_damage_cut_pct(cuts, attacker_attr=4, rush_before=0)
        self.assertAlmostEqual(c_light_r0, 70.0, places=5)

        # Non-Light at Rush 34: 60% x (70-34=36%) -> I = 0.40 * 0.64 = 0.256 -> 74.4% cut
        c_dark_r34 = compute_damage_cut_pct(cuts, attacker_attr=5, rush_before=34)
        self.assertAlmostEqual(c_dark_r34, 74.4, places=5)


if __name__ == "__main__":
    unittest.main()
