#!/usr/bin/env python3
"""
Mutation negative-control gate for TskAnalyzer (modeled after DpsMeter tests/negative_control.py).
Each entry mutates one exact production line in a temp copy of src/, compiles & runs BehaviorTests,
and verifies that the named test case goes RED. Strictly ASCII stdout for Windows GBK console safety.
"""

import os
import shutil
import subprocess
import sys
import tempfile

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
WORK_DIR = os.path.dirname(SCRIPT_DIR)
SRC_DIR = os.path.join(WORK_DIR, "src")
TESTS_PROJ = os.path.join(SCRIPT_DIR, "BehaviorTests", "BehaviorTests.csproj")

DOTNET_EXE = r"D:\dmmplayer\dotnet-sdk6\dotnet.exe"
if not os.path.exists(DOTNET_EXE):
    DOTNET_EXE = "dotnet"

MUTATIONS = [
    (
        "return_ct_floor",
        os.path.join("Policy", "CtTimelinePolicy.cs"),
        "public const int ReturnCtFloor = 5;",
        "public const int ReturnCtFloor = 3;",
        "ct.return_floor_5",
    ),
    (
        "pull_forward_min_1",
        os.path.join("Policy", "CtTimelinePolicy.cs"),
        "public const int PullForwardMinCt = 1;",
        "public const int PullForwardMinCt = 0;",
        "ct.pull_forward_min_1",
    ),
    (
        "def_role_weight",
        os.path.join("Policy", "CtTimelinePolicy.cs"),
        "public const int DefRoleWeight = 80;",
        "public const int DefRoleWeight = 30;",
        "ct.knockback_floor_and_elem",
    ),
    (
        "charging_2x_kb",
        os.path.join("Policy", "CtTimelinePolicy.cs"),
        "return targetIsCharging ? raw * 2 : raw;",
        "return raw;",
        "ct.knockback_charging_double",
    ),
    (
        "boss_stun_decay",
        os.path.join("Policy", "CtTimelinePolicy.cs"),
        "return idx switch { 0 => 20, 1 => 16, _ => 12 };",
        "return idx switch { 0 => 20, 1 => 20, _ => 20 };",
        "ct.stun_duration_decay",
    ),
    (
        "battle_atk_ceil",
        os.path.join("Policy", "DamageFormulaPolicy.cs"),
        "int ceiled = (int)Math.Ceiling(scaled - 1e-9);",
        "int ceiled = (int)Math.Floor(scaled);",
        "dmg.battle_atk_ceil_charge_flat",
    ),
    (
        "over_rush_300",
        os.path.join("Policy", "DamageFormulaPolicy.cs"),
        "pct += 134.0 * (overSteps / maxOverSteps);",
        "pct += 0.0 * (overSteps / maxOverSteps);",
        "dmg.over_rush_300",
    ),
    (
        "damage_cut_100_forces_1",
        os.path.join("Policy", "DamageFormulaPolicy.cs"),
        "if (brackets.I_DamageCutMult <= 1e-9) return 1;",
        "if (brackets.I_DamageCutMult <= 1e-9) return 0;",
        "dmg.cut_100_forces_1",
    ),
    (
        "ex_rate_buff_cap_300",
        os.path.join("Policy", "DamageFormulaPolicy.cs"),
        "public const int ExRateBuffCap = 300;",
        "public const int ExRateBuffCap = 999;",
        "dmg.ex_gain_with_300_skill_buff_cap",
    ),
    (
        "named_debuff_dedup",
        os.path.join("Policy", "BuffCatalogPolicy.cs"),
        "if (seenNamed.Add(b.SkillType))",
        "if (true)",
        "buff.named_debuffs_dedup_same_add_distinct",
    ),
    (
        "reconcile_residual_hp",
        os.path.join("Policy", "ReconcilePolicy.cs"),
        "s.ResidualHp = effectiveAbsorbed - s.TotalLoggedPlayerDamage;",
        "s.ResidualHp = 0;",
        "rec.hp_residual_detects_missed_hook",
    ),
    (
        "json_escape_quote",
        os.path.join("Output", "JsonText.cs"),
        "case '\"': sb.Append(\"\\\\\\\"\"); break;",
        "case '\"': sb.Append('\"'); break;",
        "json.escape_quotes_backslashes_newlines",
    ),
    (
        "hud_wrap_rows",
        os.path.join("Policy", "HudFormatPolicy.cs"),
        "if (VisualWidth(r.Text) <= lim)",
        "if (true)",
        "hud.wrap_rows_preserves_all_text_and_indents",
    ),
    (
        "predict_ex_charging_divisor",
        os.path.join("Policy", "DamageFormulaPolicy.cs"),
        "return (ComputeExGain(baseAndEquipExUp, skillExUpBuff, 3.0), 0);",
        "return (ComputeExGain(baseAndEquipExUp, skillExUpBuff, 3.75), 0);",
        "dmg.predict_next_hit_ex_gain_matches_live_log",
    ),
    (
        "net_dedup_battle_window",
        os.path.join("Policy", "NetworkDedupPolicy.cs"),
        "public const long BattleApiWindowMs = 300;",
        "public const long BattleApiWindowMs = 5000;",
        "net.dedup_battle_start_short_window_allows_retry",
    ),
    (
        "idle_poll_dirty_check",
        os.path.join("Runtime", "BattleSessionStore.cs"),
        "bool changed = emitJsonl || !TickSnapshotVisuallyEqual(_latestTick, snap);",
        "bool changed = true;",
        "session.idle_poll_snapshot_does_not_bump_version",
    ),
    (
        "dynamic_426_447_calc",
        os.path.join("Policy", "BuffCatalogPolicy.cs"),
        "return b.EffectiveValue > 0 ? b.EffectiveValue : b.Value1;",
        "return b.Value1;",
        "buff.dynamic_426_447_30007_matches_live_0005_log",
    ),
    (
        "scroll_clamp_guard",
        os.path.join("Policy", "HudFormatPolicy.cs"),
        "int maxScroll = Math.Max(0, totalRows - visibleRows);",
        "int maxScroll = totalRows;",
        "hud.scroll_clamp_prevents_scrolling_when_content_fits",
    ),
    (
        "ex_delta_overflow_sum",
        os.path.join("Runtime", "BattleSessionStore.cs"),
        "_totalExOverflow += rec.Overflow;",
        "_totalExOverflow += 0;",
        "session.ex_delta_tracks_exact_gain_spend_and_overflow",
    ),
    (
        "unison_enemy_divisor",
        os.path.join("Policy", "DamageFormulaPolicy.cs"),
        "int eff = (int)Math.Round((sumAtk * mod) / divisor);",
        "int eff = (int)Math.Round(sumAtk * mod);",
        "dmg.unison_effective_atk_divides_by_alive_enemies_and_party_mod",
    ),
    (
        "damage_cut_multiplicative",
        os.path.join("Policy", "BuffCatalogPolicy.cs"),
        "mult *= (1.0 - cutPct / 100.0);",
        "mult -= (cutPct / 100.0);",
        "buff.damage_cut_915_x_925_multiplicative_and_rush_decay",
    ),
]


def run_tests(src_root: str, nuget_cfg: str) -> tuple[int, str]:
    env = os.environ.copy()
    build_cmd = [
        DOTNET_EXE,
        "build",
        TESTS_PROJ,
        "-c",
        "Release",
        "--nologo",
        "-v",
        "q",
        f"/p:SrcRoot={src_root}",
    ]
    if nuget_cfg and os.path.exists(nuget_cfg):
        build_cmd.append(f"/p:RestoreConfigFile={nuget_cfg}")
    pb = subprocess.run(build_cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", env=env)
    if pb.returncode != 0:
        return pb.returncode, (pb.stdout or "") + "\n" + (pb.stderr or "")
    dll = os.path.join(os.path.dirname(TESTS_PROJ), "bin", "Release", "net6.0", "BehaviorTests.dll")
    pr = subprocess.run([DOTNET_EXE, dll, "--quiet"], capture_output=True, text=True, encoding="utf-8", errors="replace", env=env)
    return pr.returncode, (pr.stdout or "") + "\n" + (pr.stderr or "")


def main() -> int:
    nuget_cfg = os.environ.get("TSKM_NUGET_CONFIG", "")
    # 1. Baseline must be GREEN
    rc, out = run_tests(SRC_DIR, nuget_cfg)
    if rc != 0:
        print("[FAIL] baseline BehaviorTests failed!")
        print(out)
        return 1
    print("[OK] baseline BehaviorTests GREEN")

    passed = 0
    failed = 0

    for name, rel_path, target, repl, expected_red in MUTATIONS:
        tmp = tempfile.mkdtemp(prefix=f"tskm_mut_{name}_")
        try:
            mut_src = os.path.join(tmp, "src")
            shutil.copytree(
                SRC_DIR,
                mut_src,
                ignore=shutil.ignore_patterns("bin", "obj", ".vs"),
            )
            fpath = os.path.join(mut_src, rel_path)
            with open(fpath, "r", encoding="utf-8") as fh:
                content = fh.read()
            if target not in content:
                print(f"[FAIL] {name}: target snippet not found in {rel_path}")
                failed += 1
                continue
            with open(fpath, "w", encoding="utf-8") as fh:
                fh.write(content.replace(target, repl, 1))

            rc_m, out_m = run_tests(mut_src, nuget_cfg)
            if rc_m == 0:
                print(f"[FAIL] {name}: mutation survived (expected {expected_red} to fail)")
                failed += 1
            elif f"FAIL: {expected_red}:" not in out_m:
                print(f"[FAIL] {name}: failed, but named case '{expected_red}' did not trip")
                print(out_m[:600])
                failed += 1
            else:
                print(f"[PASS] {name} -> tripped {expected_red}")
                passed += 1
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    print(f"NEGATIVE_CONTROL: passed={passed} failed={failed} total={len(MUTATIONS)}")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
