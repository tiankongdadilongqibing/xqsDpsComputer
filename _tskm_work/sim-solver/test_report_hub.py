"""Unit tests for Desktop Report Hub (Recent-5 exclusion, permanent favorites archival, and RETRY filtering)."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import unittest

TOOLS_DIR = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))
sys.path.insert(0, TOOLS_DIR)

from report_hub import ReportHubStore


def _write_fake_log(path: str, battle_ref: str, stage: str, dmg: int, result: str = "END", mtime: float | None = None) -> None:
    lines = [
        {"type": "battle_start", "battle_ref": battle_ref, "stage_name": stage},
    ]
    if dmg > 0:
        lines.append({"type": "action_commit", "is_player": True, "command": "Attack", "ct": 2})
        lines.append({"type": "damage_segment", "attacker_is_player": True, "damage": dmg, "ct": 2})
    lines.append({"type": "battle_summary", "battle_ref": battle_ref, "result": result, "total_player_damage": dmg})
    with open(path, "w", encoding="utf-8") as fh:
        for obj in lines:
            fh.write(json.dumps(obj, ensure_ascii=False) + "\n")
    if mtime is not None:
        os.utime(path, (mtime, mtime))


def _write_fake_report(reports_dir: str, stem: str, actual_dmg: int, opt_dmg: int) -> None:
    os.makedirs(reports_dir, exist_ok=True)
    with open(os.path.join(reports_dir, f"{stem}_total_war.html"), "w", encoding="utf-8") as fh:
        fh.write(f"<html><body>{stem}</body></html>")
    with open(os.path.join(reports_dir, f"{stem}_total_war.md"), "w", encoding="utf-8") as fh:
        fh.write(f"# {stem}\n")
    with open(os.path.join(reports_dir, f"{stem}_total_war.json"), "w", encoding="utf-8") as fh:
        json.dump(
            {
                "stage_name": "测试30CT",
                "ct_tables": {"actual_total_damage": actual_dmg},
                "actual_replay": {"total_damage": actual_dmg, "total_war_score": 1000.0},
                "optimal_strategy": {"total_damage": opt_dmg, "total_war_score": 1200.0},
                "plan_adjustment": {"applied": True, "title": "AI调优"},
            },
            fh,
            ensure_ascii=False,
        )
    with open(os.path.join(reports_dir, f"{stem}_total_war_actual_ct.csv"), "w", encoding="utf-8-sig") as fh:
        fh.write("Wave,CT\n1,2\n")


class ReportHubStoreTests(unittest.TestCase):
    def test_recent_5_filters_empty_retries_and_excludes_favorites_with_backfill(self):
        with tempfile.TemporaryDirectory() as td:
            logs_dir = os.path.join(td, "logs")
            reports_dir = os.path.join(td, "reports")
            plans_dir = os.path.join(td, "plans")
            os.makedirs(logs_dir)
            os.makedirs(reports_dir)
            os.makedirs(plans_dir)

            now = time.time()
            # Create 7 valid battles (oldest=0001 .. newest=0007) + 2 empty 0-dmg RETRY logs
            for i in range(1, 8):
                ref = f"B-261202-010000-000{i}"
                _write_fake_log(os.path.join(logs_dir, f"{ref}.jsonl"), ref, f"关卡{i}", dmg=1_000_000 * i, mtime=now + i * 10)
                _write_fake_report(reports_dir, ref, 1_000_000 * i, 1_500_000 * i)
            _write_fake_log(os.path.join(logs_dir, "B-261202-010000-0008.jsonl"), "B-261202-010000-0008", "空重开", dmg=0, result="RETRY", mtime=now + 80)
            _write_fake_log(os.path.join(logs_dir, "B-261202-010000-0009.jsonl"), "B-261202-010000-0009", "空重开2", dmg=0, result="RETRY", mtime=now + 90)

            store = ReportHubStore(logs_dir=logs_dir, reports_dir=reports_dir, plans_dir=plans_dir, code_watch_paths=[])

            # 1. Recent 5 must skip 0008 & 0009 (empty RETRY) and return 0007..0003
            recent = store.list_recent()
            self.assertEqual([e.battle_ref for e in recent], [f"B-261202-010000-000{i}" for i in (7, 6, 5, 4, 3)])

            # 2. Favorite 0007 (the newest battle) -> permanently archived, excluded from recent-5,
            #    and 0002 automatically backfills slot #5!
            fav_entry = store.add_favorite(recent[0], note="30CT 历史最高分")
            self.assertTrue(fav_entry.is_favorite)
            self.assertEqual(fav_entry.favorite_note, "30CT 历史最高分")
            self.assertTrue(os.path.isfile(fav_entry.html_path))
            self.assertIn("favorites", fav_entry.html_path)

            recent_after = store.list_recent()
            self.assertEqual([e.battle_ref for e in recent_after], [f"B-261202-010000-000{i}" for i in (6, 5, 4, 3, 2)])
            self.assertEqual([f.battle_ref for f in store.list_favorites()], ["B-261202-010000-0007"])

            # 3. Favorite 0006 as well -> recent-5 backfills with 0001; favorites holds BOTH 0006 & 0007
            store.add_favorite(recent_after[0], note="双神光参考轴")
            self.assertEqual([e.battle_ref for e in store.list_recent()], [f"B-261202-010000-000{i}" for i in (5, 4, 3, 2, 1)])
            self.assertEqual([f.battle_ref for f in store.list_favorites()], ["B-261202-010000-0006", "B-261202-010000-0007"])

            # 4. Permanence test: even if original log AND root reports are deleted + pruned,
            #    favorited reports remain 100% intact and openable!
            os.remove(os.path.join(logs_dir, "B-261202-010000-0007.jsonl"))
            store.prune_old_unfavorited_reports(keep_limit=5)
            favs_still = store.list_favorites()
            f7 = next(f for f in favs_still if f.battle_ref == "B-261202-010000-0007")
            self.assertTrue(os.path.isfile(f7.html_path))
            self.assertTrue(os.path.isfile(f7.json_path))
            self.assertTrue(os.path.isfile(f7.jsonl_path))
            self.assertEqual(f7.actual_damage, 7_000_000)
            self.assertEqual(f7.optimal_damage, 10_500_000)
            self.assertTrue(f7.has_ai_plan)

            # 5. Update note & remove favorite
            store.update_favorite_note("B-261202-010000-0007", "已更新备注")
            f7_upd = next(f for f in store.list_favorites() if f.battle_ref == "B-261202-010000-0007")
            self.assertEqual(f7_upd.favorite_note, "已更新备注")
            store.remove_favorite("B-261202-010000-0006")
            self.assertEqual([f.battle_ref for f in store.list_favorites()], ["B-261202-010000-0007"])
            # 0006 returns to recent-5 automatically!
            self.assertEqual(store.list_recent()[0].battle_ref, "B-261202-010000-0006")


if __name__ == "__main__":
    unittest.main()
