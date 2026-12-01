using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;
using TskAnalyzer;
using TskAnalyzer.Model;
using TskAnalyzer.Output;
using TskAnalyzer.Policy;
using TskAnalyzer.Runtime;

namespace BehaviorTests;

internal static class Program
{
    private const int ExpectedCases = 74;

    private static int _passed;
    private static int _failed;
    private static readonly List<string> Failures = new List<string>();
    private static bool _quiet;

    private static int Main(string[] args)
    {
        _quiet = args.Any(a => a == "--quiet" || a == "-q");

        RunCtTimelineTests();
        RunDamageFormulaTests();
        RunBuffCatalogTests();
        RunReconcileTests();
        RunJsonlTests();
        RunSessionAndHudTests();

        int total = _passed + _failed;
        if (total != ExpectedCases)
        {
            _failed++;
            Failures.Add($"expected_case_count: expected {ExpectedCases} got {total}");
        }

        if (_failed > 0)
        {
            foreach (var f in Failures) Console.WriteLine("FAIL: " + f);
            Console.WriteLine($"RESULT: FAIL passed={_passed} failed={_failed} total={total}");
            return 1;
        }

        Console.WriteLine($"RESULT: PASS cases={_passed}/{ExpectedCases}");
        return 0;
    }

    private static void Case(string name, Action body)
    {
        try
        {
            body();
            _passed++;
            if (!_quiet) Console.WriteLine("PASS: " + name);
        }
        catch (Exception ex)
        {
            _failed++;
            Failures.Add($"{name}: {ex.Message}");
        }
    }

    private static void Eq<T>(T expected, T actual, string msg = "")
    {
        if (!EqualityComparer<T>.Default.Equals(expected, actual))
            throw new Exception($"{msg} expected={expected} actual={actual}");
    }

    private static void Near(double expected, double actual, double tol, string msg = "")
    {
        if (Math.Abs(expected - actual) > tol)
            throw new Exception($"{msg} expected={expected} actual={actual} tol={tol}");
    }

    private static void True(bool cond, string msg = "")
    {
        if (!cond) throw new Exception("assertion false: " + msg);
    }

    private static void RunCtTimelineTests()
    {
        Case("ct.return_floor_5", () =>
        {
            Eq(5, CtTimelinePolicy.ComputeReturnCt(12, 80.0), "80% reduction must floor at 5 CT");
            Eq(5, CtTimelinePolicy.ComputeReturnCt(6, 50.0));
        });

        Case("ct.return_floor_rounding", () =>
        {
            // floor(15 * (100 - 25) / 100) = floor(11.25) = 11
            Eq(11, CtTimelinePolicy.ComputeReturnCt(15, 25.0));
            // floor(17 * 0.7) = floor(11.9) = 11
            Eq(11, CtTimelinePolicy.ComputeReturnCt(17, 30.0));
        });

        Case("ct.pull_forward_min_1", () =>
        {
            Eq(1, CtTimelinePolicy.ApplyPullForward(5, 10, isStunned: false), "cannot pull to 0 CT");
            Eq(1, CtTimelinePolicy.ApplyPullForward(1, 5, isStunned: false));
            Eq(3, CtTimelinePolicy.ApplyPullForward(10, 7, isStunned: false));
        });

        Case("ct.pull_forward_stunned_immune", () =>
        {
            Eq(15, CtTimelinePolicy.ApplyPullForward(15, 8, isStunned: true));
        });

        Case("ct.clamp_0_to_30", () =>
        {
            Eq(0, CtTimelinePolicy.ClampTrackCt(-5));
            Eq(30, CtTimelinePolicy.ClampTrackCt(45));
            Eq(30, CtTimelinePolicy.ApplyForcedPushBack(25, 10));
        });

        Case("ct.rocket_start_advances", () =>
        {
            Eq(10, CtTimelinePolicy.RocketStartAdvance(3)); // PERFECT
            Eq(6, CtTimelinePolicy.RocketStartAdvance(2));  // GOOD
            Eq(3, CtTimelinePolicy.RocketStartAdvance(1));  // OK
            Eq("PERFECT", CtTimelinePolicy.RocketStartLabel(3));
        });

        Case("ct.charge_retreat_solo_vs_unison", () =>
        {
            Eq(12, CtTimelinePolicy.DefaultChargeCtForRole("SPD"));
            Eq(7, CtTimelinePolicy.DefaultChargeCtForRole("DEF"));
            // Unison avg of [12, 10, 7] = floor(29/3) = 9
            Eq(9, CtTimelinePolicy.ComputeChargeRetreatCt(new[] { 12, 10, 7 }, 0.0));
            // Unison charge floor = 1 CT even with 100% reduction
            Eq(1, CtTimelinePolicy.ComputeChargeRetreatCt(new[] { 10, 8 }, 100.0));
            // Solo charge floor = 0 CT with 100% reduction
            Eq(0, CtTimelinePolicy.ComputeChargeRetreatCt(new[] { 10 }, 100.0));
        });

        Case("ct.knockback_floor_and_elem", () =>
        {
            // Normal attack (5), neutral, weight 30 -> floor(5*30/30) = 5
            Eq(5, CtTimelinePolicy.ComputeKnockback(5, 0, 30, 0.0));
            // Advantage (+2) -> floor(7*30/30) = 7
            Eq(7, CtTimelinePolicy.ComputeKnockback(5, 1, 30, 0.0));
            // Disadvantage (-2) -> floor(3*30/30) = 3
            Eq(3, CtTimelinePolicy.ComputeKnockback(5, 2, 30, 0.0));
            // DEF weight 80 -> floor(7*30/80) = floor(2.625) = 2
            Eq(2, CtTimelinePolicy.ComputeKnockback(5, 1, CtTimelinePolicy.DefRoleWeight, 0.0));
        });

        Case("ct.knockback_charging_double", () =>
        {
            Eq(10, CtTimelinePolicy.ComputeKnockback(5, 0, 30, 0.0, targetIsCharging: true));
        });

        Case("ct.unison_knockback_enemy_count_mod", () =>
        {
            // 5 unison, advantage (+2), weight 30 -> single=7; 5 enemies mod=0.2 -> ceil(1.4)=2
            Eq(2, CtTimelinePolicy.ComputeUnisonKnockback(5, 1, 30, 0.0, 5));
            // 2 enemies mod=0.7 -> ceil(4.9)=5
            Eq(5, CtTimelinePolicy.ComputeUnisonKnockback(5, 1, 30, 0.0, 2));
        });

        Case("ct.stun_duration_decay", () =>
        {
            Eq(25, CtTimelinePolicy.ComputeStunDurationCt(false, 0));
            Eq(20, CtTimelinePolicy.ComputeStunDurationCt(false, 1));
            Eq(15, CtTimelinePolicy.ComputeStunDurationCt(false, 2));
            Eq(15, CtTimelinePolicy.ComputeStunDurationCt(false, 5));
            Eq(20, CtTimelinePolicy.ComputeStunDurationCt(true, 0));
            Eq(16, CtTimelinePolicy.ComputeStunDurationCt(true, 1));
            Eq(12, CtTimelinePolicy.ComputeStunDurationCt(true, 2));
            Eq(12, CtTimelinePolicy.ComputeStunDurationCt(true, 9));
        });
    }

    private static void RunDamageFormulaTests()
    {
        Case("dmg.pre_sortie_atk_weapon_match_ceil", () =>
        {
            // Weapon 333 * 1.5 = 499.5 -> ceil = 500
            int atk = DamageFormulaPolicy.ComputePreSortieAtk(
                rawBaseAtkA1: 1000,
                lovePercent: 10.0,
                abilityAtkPercent: 5.5, // ceil(55) = 55
                enchantAndSuperPercent: 0.0,
                sisterBaseAtkPercent: 0.0,
                weaponAtk: 333,
                weaponMatchesAttackKind: true,
                otherEquipAtk: 100);
            Eq(1000 + 100 + 55 + 500 + 100, atk);
        });

        Case("dmg.battle_atk_ceil_charge_flat", () =>
        {
            // 1001 * (1 + (20 + 50)/100) = 1701.7 -> ceil = 1702, + 50 flat = 1752
            Eq(1752, DamageFormulaPolicy.ComputeBattleAtk(1001, 20.0, isCharging: true, flatAtkBonus: 50));
        });

        Case("dmg.rush_standard_101", () =>
        {
            Near(1.0, DamageFormulaPolicy.ComputeRushMultiplier(0), 1e-9);
            Near(1.0, DamageFormulaPolicy.ComputeRushMultiplier(1), 1e-9);
            // Rush 2: +1% -> 1.01
            Near(1.01, DamageFormulaPolicy.ComputeRushMultiplier(2), 1e-9);
            // Rush 10: 2..9 (+8%) + 10 (+2%) = +10% -> 1.10
            Near(1.10, DamageFormulaPolicy.ComputeRushMultiplier(10), 1e-9);
            // Rush 101: +570% -> 6.70x
            Near(6.70, DamageFormulaPolicy.ComputeRushMultiplier(101, 101), 1e-6);
            // Capped at 101 without OverRush
            Near(6.70, DamageFormulaPolicy.ComputeRushMultiplier(250, 101), 1e-6);
        });

        Case("dmg.over_rush_300", () =>
        {
            Near(8.04, DamageFormulaPolicy.ComputeRushMultiplier(300, 300), 1e-6);
            Near(8.04, DamageFormulaPolicy.ComputeRushMultiplier(400, 300), 1e-6);
        });

        Case("dmg.brackets_a_to_i_product", () =>
        {
            var b = DamageFormulaPolicy.BuildBrackets(
                skillBasePercent: 400,
                accessoryExBonusPercent: 50,  // A = 4.5
                isCritical: true,
                critDamageBuffPercent: 50,    // B = 2.0
                compatibility: 1,
                advantageDamageBuffPercent: 0,// C = 1.5
                targetIsStunned: true,
                stunDamageBuffPercent: 0,     // D = 2.0
                dmgTakenUpPercent: 60,
                dmgTakenDownPercent: 10,      // E = 1.5
                namedDebuffPercentSum: 70,    // F = 1.7 (Target 50 + Stigmata 20)
                rushCount: 101,
                rushCap: 101,                 // G = 6.7
                extraRushPercent: 0,
                eventBoostPercent: 0,         // H = 1.0
                damageCutPercent: 0);         // I = 1.0
            Near(4.5 * 2.0 * 1.5 * 2.0 * 1.5 * 1.7 * 6.7, b.Product(), 1e-4);
            long dmg = DamageFormulaPolicy.ComputeDamage(10000, b, roll: 1.0);
            Eq((long)Math.Floor(10000 * b.Product() + 1e-9), dmg);
        });

        Case("dmg.cut_100_forces_1", () =>
        {
            var b = DamageFormulaPolicy.BuildBrackets(
                500, 0, true, 0, 1, 0, true, 0, 200, 0, 50, 101, 101, 0, 0, damageCutPercent: 100);
            Eq(1L, DamageFormulaPolicy.ComputeDamage(50000, b, 1.0));
        });

        Case("dmg.rumble_ignores_cut", () =>
        {
            var b = DamageFormulaPolicy.BuildBrackets(
                100, 0, false, 0, 0, 0, false, 0, 0, 0, 0, 1, 101, 0, 0, damageCutPercent: 100, ignoreDamageCut: true);
            Eq(10000L, DamageFormulaPolicy.ComputeDamage(10000, b, 1.0));
        });

        Case("dmg.unison_and_rumble_party_mods", () =>
        {
            Near(1.1, DamageFormulaPolicy.UnisonPartySizeMultiplier(2), 1e-9);
            Near(1.5, DamageFormulaPolicy.UnisonPartySizeMultiplier(5), 1e-9);
            Near(2.0, DamageFormulaPolicy.RumblePartySizeMultiplier(1), 1e-9);
            Near(2.6, DamageFormulaPolicy.RumblePartySizeMultiplier(4), 1e-9);
            Eq(200, DamageFormulaPolicy.ComputeUnisonExGain(5));
        });

        Case("dmg.ex_gain_with_300_skill_buff_cap", () =>
        {
            // Normal divisor=3.75: base=50, skill=500 -> capped skill=300 => (100+350)/3.75 = 120
            Eq(120, DamageFormulaPolicy.ComputeExGain(50, 500, 3.75));
            // Charge divisor=1.5: base=0, skill=0 => ceil(100/1.5) = 67
            Eq(67, DamageFormulaPolicy.ComputeExGain(0, 0, 1.5));
        });

        Case("dmg.total_war_score_formula", () =>
        {
            // 4^10 = 1,048,576 -> log4 = 10 -> MaxDamageScore = 200,000; OverkillScore = 100,000
            Near(200000.0, DamageFormulaPolicy.ComputeTotalWarMaxDamageScore(1_048_576), 1e-6);
            Near(100000.0, DamageFormulaPolicy.ComputeTotalWarOverkillScore(1_048_576), 1e-6);
            Near(0.0, DamageFormulaPolicy.ComputeTotalWarOverkillScore(0), 1e-9);
        });
    }

    private static void RunBuffCatalogTests()
    {
        Case("buff.uncapped_over_999_atk", () =>
        {
            // Real TSK SkillValue1 uses 0.01% units (80000 = +800%, 60000 = +600%, 50000 = +500%)
            var buffs = new List<BuffSnapshot>
            {
                new BuffSnapshot { SkillType = 300, Value1 = 80000, RemainingCt = 20 },
                new BuffSnapshot { SkillType = 320, Value1 = 60000, RemainingCt = 15 },
                new BuffSnapshot { SkillType = 360, Value1 = 50000, RemainingCt = 10 },
            };
            var s = BuffCatalogPolicy.SummarizeUnitBuffs(buffs);
            Near(1900.0, s.AtkPct, 1e-9, "must not cap at +999%");
        });

        Case("buff.named_debuffs_dedup_same_add_distinct", () =>
        {
            var buffs = new List<BuffSnapshot>
            {
                new BuffSnapshot { SkillType = 414, Value1 = 5000 }, // Target +50%
                new BuffSnapshot { SkillType = 414, Value1 = 5000 }, // duplicate Target must not stack
                new BuffSnapshot { SkillType = 425, Value1 = 2000 }, // Stigmata +20%
                new BuffSnapshot { SkillType = 429, Value1 = 2000 }, // ExtremelyCold +20%
            };
            var s = BuffCatalogPolicy.SummarizeUnitBuffs(buffs);
            Near(90.0, s.NamedDebuffPct, 1e-9);
        });

        Case("buff.over_rush_detection", () =>
        {
            var buffs = new List<BuffSnapshot> { new BuffSnapshot { SkillType = 30043, Value1 = 300 } };
            True(BuffCatalogPolicy.SummarizeUnitBuffs(buffs).HasOverRush);
        });

        Case("buff.ct_reduction_and_delay", () =>
        {
            var buffs = new List<BuffSnapshot>
            {
                new BuffSnapshot { SkillType = 302, Value1 = 3000 }, // SpdUp 30%
                new BuffSnapshot { SkillType = 402, Value1 = 1000 }, // SpdDown 10%
            };
            Near(20.0, BuffCatalogPolicy.SummarizeUnitBuffs(buffs).CtRedPct, 1e-9);
        });

        Case("buff.dmg_taken_up_vs_down", () =>
        {
            var buffs = new List<BuffSnapshot>
            {
                new BuffSnapshot { SkillType = 404, Value1 = 5000 }, // +50%
                new BuffSnapshot { SkillType = 304, Value1 = 2000 }, // -20%
            };
            Near(30.0, BuffCatalogPolicy.SummarizeUnitBuffs(buffs).DmgTakenPct, 1e-9);
        });

        Case("buff.adv_and_stun_dmg_bonuses", () =>
        {
            var buffs = new List<BuffSnapshot>
            {
                new BuffSnapshot { SkillType = 2000, Value1 = 5000 },  // +50% advantage dmg
                new BuffSnapshot { SkillType = 3003, Value1 = 3342 },  // +33.42% enchant advantage dmg
                new BuffSnapshot { SkillType = 3004, Value1 = 2500 },  // +25% stun dmg
                new BuffSnapshot { SkillType = 30006, Value1 = 100 },  // Deity flag (not % dmg)
            };
            var s = BuffCatalogPolicy.SummarizeUnitBuffs(buffs);
            Near(83.42, s.AdvDmgPct, 1e-6);
            Near(25.0, s.StunDmgPct, 1e-6);
        });
    }

    private static void RunReconcileTests()
    {
        Case("rec.exact_segment_within_roll", () =>
        {
            var seg = new DamageSegmentRecord
            {
                AttackerIsPlayer = true,
                BattleAtk = 10000,
                Damage = 10050,
                Brackets = new DamageBrackets(), // product = 1.0
            };
            ReconcilePolicy.EvaluateSegment(seg);
            Near(10050.0, seg.TheoreticalDamage, 1e-6);
            True(seg.RelativeError <= ReconcilePolicy.ExactTolerance);
        });

        Case("rec.hp_residual_zero_when_matched", () =>
        {
            var segs = new List<DamageSegmentRecord>
            {
                new DamageSegmentRecord { AttackerIsPlayer = true, BattleAtk = 5000, Damage = 5000, Brackets = new DamageBrackets() },
                new DamageSegmentRecord { AttackerIsPlayer = true, BattleAtk = 3000, Damage = 3000, Brackets = new DamageBrackets() },
            };
            foreach (var s in segs) ReconcilePolicy.EvaluateSegment(s);
            var sum = ReconcilePolicy.Summarize(segs, 10000, 2000, 0, 0, 5000, 5000, 0);
            Eq(0L, sum.ResidualHp);
            Eq(2, sum.ExactMatches);
            Eq(0, sum.UnexplainedSegments);
        });

        Case("rec.hp_residual_detects_missed_hook", () =>
        {
            var segs = new List<DamageSegmentRecord>
            {
                new DamageSegmentRecord { AttackerIsPlayer = true, BattleAtk = 5000, Damage = 5000, Brackets = new DamageBrackets() },
            };
            foreach (var s in segs) ReconcilePolicy.EvaluateSegment(s);
            // Enemy lost 8000 HP, we only logged 5000 -> residual must be +3000
            var sum = ReconcilePolicy.Summarize(segs, 10000, 2000, 0, 0, 5000, 5000, 0);
            Eq(3000L, sum.ResidualHp);
        });

        Case("rec.overkill_on_kill_not_negative_residual", () =>
        {
            var segs = new List<DamageSegmentRecord>
            {
                new DamageSegmentRecord { AttackerIsPlayer = true, BattleAtk = 20000, Damage = 25000, Brackets = new DamageBrackets() },
            };
            var sum = ReconcilePolicy.Summarize(segs, 10000, 0, 0, 0, 5000, 5000, 0);
            Eq(0L, sum.ResidualHp);
        });

        Case("rec.unexplained_segment_flagged", () =>
        {
            var seg = new DamageSegmentRecord
            {
                AttackerIsPlayer = true,
                BattleAtk = 10000,
                Damage = 35000,
                Brackets = new DamageBrackets(),
            };
            ReconcilePolicy.EvaluateSegment(seg);
            var sum = ReconcilePolicy.Summarize(new[] { seg }, 50000, 15000, 0, 0, 5000, 5000, 0);
            Eq(1, sum.UnexplainedSegments);
        });
    }

    private static void RunJsonlTests()
    {
        Case("json.escape_quotes_backslashes_newlines", () =>
        {
            string raw = "A\"B\\C\nD\rE\tF";
            string esc = JsonText.Q(raw);
            using var doc = JsonDocument.Parse("{\"v\":" + esc + "}");
            Eq(raw, doc.RootElement.GetProperty("v").GetString());
        });

        Case("json.serialize_api_sync_valid", () =>
        {
            string line = JsonlSerializer.SerializeApiSync("BattleStart", "{\"code\":1000}", "B-test-0001");
            using var doc = JsonDocument.Parse(line);
            Eq("api_sync", doc.RootElement.GetProperty("type").GetString());
            Eq("BattleStart", doc.RootElement.GetProperty("endpoint").GetString());
        });

        Case("json.serialize_battle_start_valid", () =>
        {
            var info = new BattleStartInfo
            {
                BattleRef = "B-test-0001",
                StageName = "総力戦 \"Boss\"\\1",
                TimeLimitCt = 180,
                RocketStart = "PERFECT",
                RocketStartAdvance = 10,
                PlayerTeamMaxHp = 50000,
                EnemyTeamMaxHp = 1000000,
                Allies = new List<UnitInitialInfo> { new UnitInitialInfo { SlotIndex = 0, IsPlayer = true, UnitId = 101, Name = "ヴィーナス", Attack = 5000, MinWt = 11, MaxWt = 14 } },
            };
            string line = JsonlSerializer.SerializeBattleStart(info);
            using var doc = JsonDocument.Parse(line);
            Eq("battle_start", doc.RootElement.GetProperty("type").GetString());
            Eq("PERFECT", doc.RootElement.GetProperty("rocket_start").GetString());
            Eq("ヴィーナス", doc.RootElement.GetProperty("allies")[0].GetProperty("name").GetString());
        });

        Case("json.serialize_tick_snapshot_valid", () =>
        {
            var snap = new TickSnapshot
            {
                Ct = 12, MaxCt = 180, Wave = 1, Phase = "Move", OverRushCap = 300,
                PlayerTeam = new TeamSnapshot { Hp = 40000, MaxHp = 50000, ExGauge = 250, MaxExGauge = 400, RushCount = 45 },
                EnemyTeam = new TeamSnapshot { Hp = 800000, MaxHp = 1000000, StunGauge = 3, MaxStunGauge = 8 },
                Units = new List<UnitSnapshot>
                {
                    new UnitSnapshot
                    {
                        SlotIndex = 0, IsPlayer = true, UnitId = 101, Name = "光リィベル", BattleAtk = 25000, CtPos = 5,
                        Buffs = new List<BuffSnapshot> { new BuffSnapshot { EffectId = 1, SkillType = 30043, TypeName = "OverRush(300)", Value1 = 300, RemainingCt = 30 } }
                    }
                }
            };
            string line = JsonlSerializer.SerializeTickSnapshot("B-test-0001", snap);
            using var doc = JsonDocument.Parse(line);
            Eq("tick_snapshot", doc.RootElement.GetProperty("type").GetString());
            Eq(300, doc.RootElement.GetProperty("over_rush_cap").GetInt32());
            Eq(30, doc.RootElement.GetProperty("units")[0].GetProperty("buffs")[0].GetProperty("rem_ct").GetInt32());
        });

        Case("json.serialize_action_commit_valid", () =>
        {
            var a = new ActionCommitRecord
            {
                Seq = 1, Ct = 12, Wave = 1, CommandKind = "Attack", LeaderSlot = 0, TargetSlot = 2,
                ActorSlots = new List<int> { 0, 2 }, SampledBaseCt = new List<int> { 12, 14 }, ReturnCt = new List<int> { 6, 7 },
            };
            string line = JsonlSerializer.SerializeActionCommit("B-test-0001", a);
            using var doc = JsonDocument.Parse(line);
            Eq("action_commit", doc.RootElement.GetProperty("type").GetString());
            Eq(12, doc.RootElement.GetProperty("sampled_base_ct")[0].GetInt32());
        });

        Case("json.serialize_damage_segment_and_summary_valid", () =>
        {
            var d = new DamageSegmentRecord
            {
                Seq = 1, Ct = 15, Wave = 1, HitKind = "Skill", AttackerIsPlayer = true,
                AttackerName = "ヴィーナス", TargetName = "Boss", Damage = 1234567, BattleAtk = 15000,
                IsCritical = true, Compatibility = 1, RushCount = 80,
                Brackets = DamageFormulaPolicy.BuildBrackets(400, 0, true, 50, 1, 0, true, 0, 50, 0, 50, 80, 101, 0, 0, 0),
            };
            ReconcilePolicy.EvaluateSegment(d);
            using var doc1 = JsonDocument.Parse(JsonlSerializer.SerializeDamageSegment("B-test-0001", d));
            Eq("damage_segment", doc1.RootElement.GetProperty("type").GetString());
            Eq(1234567L, doc1.RootElement.GetProperty("damage").GetInt64());

            var sum = new BattleSummaryInfo
            {
                BattleRef = "B-test-0001", Result = "WIN", EndCt = 90, MaxCt = 180, RemainingCt = 90,
                MaxRush = 101, MaxSingleHitDamage = 1234567, OverkillDamage = 500000,
                DegradedHooks = new List<string> { "OptionalHook" },
            };
            using var doc2 = JsonDocument.Parse(JsonlSerializer.SerializeBattleSummary(sum));
            Eq("battle_summary", doc2.RootElement.GetProperty("type").GetString());
            Eq("WIN", doc2.RootElement.GetProperty("result").GetString());
        });

        Case("json.async_writer_flushes_on_dispose", () =>
        {
            string tmpDir = Path.Combine(Path.GetTempPath(), "tskm_test_" + Guid.NewGuid().ToString("N"));
            try
            {
                using (var w = new AsyncJsonlWriter(tmpDir))
                {
                    w.Enqueue("B-tmp-0001", "{\"type\":\"battle_start\"}");
                    w.Enqueue("B-tmp-0001", "{\"type\":\"battle_summary\"}");
                }
                string file = Path.Combine(tmpDir, "B-tmp-0001.jsonl");
                True(File.Exists(file), "jsonl file must exist after dispose");
                var lines = File.ReadAllLines(file);
                Eq(2, lines.Length);
            }
            finally
            {
                try { Directory.Delete(tmpDir, true); } catch { }
            }
        });
    }

    private static void RunSessionAndHudTests()
    {
        Case("session.battle_ref_monotonic", () =>
        {
            var alloc = new BattleRefAllocator("261129-170000");
            Eq("B-261129-170000-0001", alloc.Next());
            Eq("B-261129-170000-0002", alloc.Next());
        });

        Case("session.full_lifecycle_emits_all_jsonl_types", () =>
        {
            var emitted = new List<(string Ref, string Line)>();
            var store = new BattleSessionStore(new BattleRefAllocator("test"), (r, l) => emitted.Add((r, l)));

            string bref = store.BeginBattle(new BattleStartInfo { StageName = "TestStage", TimeLimitCt = 180, PlayerTeamMaxHp = 30000, EnemyTeamMaxHp = 100000 });
            store.RecordRocketStart(3);
            store.RecordTickSnapshot(new TickSnapshot
            {
                Ct = 10, MaxCt = 180, Wave = 1, Phase = "Move",
                PlayerTeam = new TeamSnapshot { Hp = 30000, MaxHp = 30000, ExGauge = 200, MaxExGauge = 400, RushCount = 10 },
                EnemyTeam = new TeamSnapshot { Hp = 100000, MaxHp = 100000, StunGauge = 5, MaxStunGauge = 5 },
            });
            store.RecordActionCommit(new ActionCommitRecord { Ct = 10, CommandKind = "Attack", LeaderSlot = 0, ActorUnitId = 1, ActorName = "Venus" });
            store.RecordSampledReturnCt(0, 12, 6);
            store.RecordDamageSegment(new DamageSegmentRecord
            {
                Ct = 10, HitKind = "Normal", AttackerIsPlayer = true, AttackerSlot = 0, AttackerUnitId = 1, AttackerName = "Venus",
                TargetName = "Boss", Damage = 100000, BattleAtk = 10000, TargetTeamHpBefore = 100000, TargetTeamHpAfter = 0,
                Brackets = DamageFormulaPolicy.BuildBrackets(1000, 0, false, 0, 0, 0, false, 0, 0, 0, 0, 1, 101, 0, 0, 0),
            });
            store.RecordTickSnapshot(new TickSnapshot
            {
                Ct = 10, MaxCt = 180, Wave = 1, Phase = "End",
                PlayerTeam = new TeamSnapshot { Hp = 30000, MaxHp = 30000, ExGauge = 240, MaxExGauge = 400, RushCount = 11 },
                EnemyTeam = new TeamSnapshot { Hp = 0, MaxHp = 100000 },
            });
            var sum = store.EndBattle("WIN");

            Eq(bref, sum.BattleRef);
            Eq("WIN", sum.Result);
            Eq(100000L, sum.TotalPlayerDamage);
            Eq(0L, sum.Reconcile.ResidualHp);
            True(emitted.Any(e => e.Line.Contains("\"type\":\"battle_start\"")));
            True(emitted.Any(e => e.Line.Contains("\"type\":\"tick_snapshot\"")));
            True(emitted.Any(e => e.Line.Contains("\"type\":\"action_commit\"")));
            True(emitted.Any(e => e.Line.Contains("\"type\":\"damage_segment\"")));
            True(emitted.Any(e => e.Line.Contains("\"type\":\"battle_summary\"")));
        });

        Case("session.retry_closes_previous_battle_without_loss", () =>
        {
            var emitted = new List<(string Ref, string Line)>();
            var store = new BattleSessionStore(new BattleRefAllocator("retry"), (r, l) => emitted.Add((r, l)));

            string b1 = store.BeginBattle(new BattleStartInfo { StageName = "Raid", EnemyTeamMaxHp = 500000 });
            store.RecordDamageSegment(new DamageSegmentRecord { Ct = 5, AttackerIsPlayer = true, Damage = 50000, BattleAtk = 50000 });
            string b2 = store.BeginBattle(new BattleStartInfo { StageName = "Raid", EnemyTeamMaxHp = 500000 });

            True(b1 != b2, "retry must allocate a new battle ref");
            True(emitted.Any(e => e.Ref == b1 && e.Line.Contains("\"result\":\"RETRY\"")), "previous run must close as RETRY");
        });

        Case("session.degraded_hook_propagates_to_summary_and_hud", () =>
        {
            var store = new BattleSessionStore(new BattleRefAllocator("deg"));
            store.RegisterDegradedHook("TSKBattleNote.MissingHook");
            store.BeginBattle(new BattleStartInfo { StageName = "S1" });
            var ui = store.GetUiSnapshot();
            Eq(1, ui.Degraded.Count);
            var rows = HudFormatPolicy.BuildRows(HudViewMode.Timeline, ui.BattleRef, ui.StageName, ui.InBattle, true, ui.Snap, ui.Stats, ui.Recent, ui.Summary, ui.Degraded);
            True(rows.Any(r => r.Tone == HudRowTone.Warn && r.Text.Contains("TSKBattleNote.MissingHook")));
        });

        Case("hud.formats_all_four_views_cleanly", () =>
        {
            var snap = new TickSnapshot
            {
                Ct = 25, MaxCt = 180, Wave = 1, OverRushCap = 300,
                PlayerTeam = new TeamSnapshot { Hp = 45000, MaxHp = 50000, ExGauge = 310, MaxExGauge = 400, RushCount = 120 },
                EnemyTeam = new TeamSnapshot { Hp = 200000, MaxHp = 500000, WeakIsWarning = true, WeakGaugeValue = 300 },
                Units = new List<UnitSnapshot>
                {
                    new UnitSnapshot
                    {
                        SlotIndex = 0, IsPlayer = true, Name = "Venus", BattleAtk = 32000, CtPos = 25, MinWt = 11, MaxWt = 14, Weight = 30,
                        Buffs = new List<BuffSnapshot> { new BuffSnapshot { SkillType = 300, TypeName = "ATK+", Value1 = 1200, RemainingCt = 18 } }
                    },
                    new UnitSnapshot { SlotIndex = 0, IsPlayer = false, Name = "Boss", BattleAtk = 8000, CtPos = 8, IsBoss = true, IsStun = true, StunWt = 16 }
                }
            };
            var stats = new List<UnitAggregateStats> { new UnitAggregateStats { IsPlayer = true, SlotIndex = 0, Name = "Venus", TotalDamage = 300000, MaxHit = 150000, HitCount = 4, CritCount = 4 } };
            var segs = new List<DamageSegmentRecord> { new DamageSegmentRecord { Ct = 20, HitKind = "Skill", AttackerIsPlayer = true, AttackerName = "Venus", TargetName = "Boss", Damage = 150000, IsCritical = true, BattleAtk = 32000 } };
            var sum = new BattleSummaryInfo { BattleRef = "B-hud-0001", Result = "IN_PROGRESS", EndCt = 25, MaxCt = 180, RemainingCt = 155, TotalPlayerDamage = 300000 };

            foreach (HudViewMode mode in Enum.GetValues(typeof(HudViewMode)))
            {
                var rows = HudFormatPolicy.BuildRows(mode, "B-hud-0001", "Stage", true, true, snap, stats, segs, sum, null);
                True(rows.Count >= 5, $"view {mode} should emit rows");
            }
        });

        Case("hud.offscreen_ct_format", () =>
        {
            Eq("24CT(+2)", HudFormatPolicy.FormatCtPos(24, false, 0));
            Eq("24CT(+2)[晕25]", HudFormatPolicy.FormatCtPos(24, true, 25));
            Eq("12CT", HudFormatPolicy.FormatCtPos(12, false, 0));
        });

        Case("hud.format_num_scales", () =>
        {
            Eq("999", HudFormatPolicy.FormatNum(999));
            Eq("15.0k", HudFormatPolicy.FormatNum(15000));
            Eq("2.50M", HudFormatPolicy.FormatNum(2500000));
            Eq("1.20B", HudFormatPolicy.FormatNum(1200000000));
        });

        Case("session.has_activity_and_time_limit_update", () =>
        {
            var emitted = new List<string>();
            var store = new BattleSessionStore(new BattleRefAllocator("act"), (_, l) => emitted.Add(l));
            store.BeginBattle(new BattleStartInfo { StageName = "30CT", TimeLimitCt = 180 });
            True(!store.HasActivity, "fresh battle before CT 1 must not report activity");
            store.UpdateTimeLimitCt(30);
            True(emitted.Any(l => l.Contains("\"time_limit_ct\":30")));
            store.RecordTickSnapshot(new TickSnapshot { Ct = 1, MaxCt = 30, Wave = 1 });
            True(store.HasActivity, "CT > 0 must mark battle active");
        });

        Case("session.heartbeat_counts_hooks", () =>
        {
            var store = new BattleSessionStore(new BattleRefAllocator("hb"));
            store.BeginBattle(new BattleStartInfo { StageName = "HB" });
            store.RecordHookHit("dmgSkill");
            store.RecordHookHit("dmgSkill");
            store.RecordHookHit("move");
            Eq("dmgSkill=2 move=1", store.FormatHeartbeat());
        });

        Case("hud.visual_width_cjk_vs_ascii", () =>
        {
            Eq(5, HudFormatPolicy.VisualWidth("ATK+1"));
            Eq(8, HudFormatPolicy.VisualWidth("暴击伤害"));
            Eq(8, HudFormatPolicy.VisualWidth("暴伤+50%"));
        });

        Case("hud.wrap_rows_preserves_all_text_and_indents", () =>
        {
            string longBuff = "[我1] ヴィーナス《神光》 (Buff数:14) ATK+1250% 暴率+100% 暴伤+450% CT-35% 易伤+120% 异名+70% [OverRush]";
            var wrapped = HudFormatPolicy.WrapRows(new[] { new HudRow(longBuff, HudRowTone.Ally) }, maxCols: 44);
            True(wrapped.Count >= 3, "long buff line must wrap into multiple lines");
            foreach (var r in wrapped)
            {
                True(HudFormatPolicy.VisualWidth(r.Text) <= 44, $"wrapped line exceeds maxCols: {r.Text}");
                Eq(HudRowTone.Ally, r.Tone);
            }
            True(wrapped[1].Text.StartsWith("  "), "continuation line must be indented");
            string joined = string.Concat(wrapped.Select(x => x.Text.Replace(" ", "")));
            True(joined.Contains("[OverRush]"), "no trailing text may be lost after wrapping");
            True(joined.Contains("ATK+1250%"), "no mid-line text may be lost");
        });

        Case("hud.dynamic_panel_width_expands_and_clamps", () =>
        {
            var shortRows = new[] { new HudRow("Short", HudRowTone.Header) };
            float wShort = HudFormatPolicy.ComputePanelWidthPx(shortRows, minWidth: 460f, maxWidth: 920f);
            Near(460f, wShort, 1e-3, "short text clamps to minWidth");

            var medRows = new[] { new HudRow(new string('A', 95), HudRowTone.Ally) };
            float wMed = HudFormatPolicy.ComputePanelWidthPx(medRows, minWidth: 460f, maxWidth: 920f);
            True(wMed > 650f && wMed < 920f, $"medium text must expand background panel: {wMed}");

            var hugeRows = new[] { new HudRow(new string('B', 200), HudRowTone.Ally) };
            float wHuge = HudFormatPolicy.ComputePanelWidthPx(hugeRows, minWidth: 460f, maxWidth: 920f);
            Near(920f, wHuge, 1e-3, "huge text clamps to maxWidth so wrapping kicks in");
        });

        Case("dmg.predict_next_hit_ex_gain_matches_live_log", () =>
        {
            // Verified against real 190F log (B-261129-185607-0016.jsonl):
            // Rio (ex_rate=115) -> Normal +58, Charge +144, Charged Attack +72
            var rio = DamageFormulaPolicy.PredictNextHitExGain(115, 0, isCharging: false);
            Eq(58, rio.NextAttackEx);
            Eq(144, rio.NextChargeEx);
            var rioChg = DamageFormulaPolicy.PredictNextHitExGain(115, 0, isCharging: true);
            Eq(72, rioChg.NextAttackEx);
            Eq(0, rioChg.NextChargeEx);

            // Nezemain (ex_rate=252) -> Normal +94, Fiona (168) -> +72, Meruel (154) -> +68
            Eq(94, DamageFormulaPolicy.PredictNextHitExGain(252, 0, false).NextAttackEx);
            Eq(72, DamageFormulaPolicy.PredictNextHitExGain(168, 0, false).NextAttackEx);
            Eq(68, DamageFormulaPolicy.PredictNextHitExGain(154, 0, false).NextAttackEx);

            // Skill buff +60 (Fiona EX1) -> Rio 115+60=175 => ceil(275/3.75) = 74
            Eq(74, DamageFormulaPolicy.PredictNextHitExGain(115, 60, false).NextAttackEx);
            // Skill buff cap 300: 115 + min(300, 500) = 415 => ceil(515/3.0) = 172
            Eq(172, DamageFormulaPolicy.PredictNextHitExGain(115, 500, true).NextAttackEx);
        });

        Case("hud.timeline_displays_next_hit_ex_prediction", () =>
        {
            var snap = new TickSnapshot
            {
                Ct = 5, MaxCt = 180, Wave = 1,
                PlayerTeam = new TeamSnapshot { Hp = 50000, MaxHp = 50000, ExGauge = 200, MaxExGauge = 400 },
                EnemyTeam = new TeamSnapshot { Hp = 100000, MaxHp = 100000 },
                Units = new List<UnitSnapshot>
                {
                    new UnitSnapshot { SlotIndex = 0, IsPlayer = true, Name = "梨緒", BattleAtk = 4000, BaseExRate = 115, CtPos = 2, IsCharge = false },
                    new UnitSnapshot { SlotIndex = 1, IsPlayer = true, Name = "フィオナ", BattleAtk = 5000, BaseExRate = 168, CtPos = 4, IsCharge = true,
                        Buffs = new List<BuffSnapshot> { new BuffSnapshot { SkillType = 339, Value1 = 60, RemainingCt = 20 } } },
                }
            };
            var rows = HudFormatPolicy.BuildRows(HudViewMode.Timeline, "B-ex-1", "S1", true, false, snap, null, null, null, null);
            True(rows.Any(r => r.Text.Contains("下击EX:+58/蓄+144")), "normal ally must show normal/charge EX prediction");
            // Fiona charging with 168 + 60 = 228 -> ceil(328/3.0) = 110
            True(rows.Any(r => r.Text.Contains("下击EX:+110(蓄力)")), "charging ally must show charged attack EX prediction");
        });

        Case("build.version_matches_directory_build_props", () =>
        {
            True(!string.IsNullOrEmpty(BuildInfo.Version), "BuildInfo.Version must be generated from Directory.Build.props");
            string dir = AppContext.BaseDirectory;
            string propsPath = null;
            for (int i = 0; i < 8 && !string.IsNullOrEmpty(dir); i++)
            {
                string cand = Path.Combine(dir, "_tskm_work", "Directory.Build.props");
                if (File.Exists(cand)) { propsPath = cand; break; }
                dir = Directory.GetParent(dir)?.FullName;
            }
            True(propsPath != null, "Directory.Build.props must be discoverable");
            string text = File.ReadAllText(propsPath);
            True(text.Contains($"<TskVersion>{BuildInfo.Version}</TskVersion>"), $"BuildInfo.Version={BuildInfo.Version} must match Directory.Build.props");
        });

        Case("dmg.hook_arg_range_validation_and_anomaly_count", () =>
        {
            True(DamageFormulaPolicy.ValidateDamageHookArgs(12345, 500, 15, out string okReason));
            Eq("", okReason);
            True(!DamageFormulaPolicy.ValidateDamageHookArgs(-10, 500, 15, out string negDmg));
            True(negDmg.Contains("damage="));
            // Negative rawRate (e.g. -69) is valid on enemies with PassiveDamageDownRush (925)
            True(DamageFormulaPolicy.ValidateDamageHookArgs(778, -69, 6, out string cutOk));
            Eq("", cutOk);
            True(!DamageFormulaPolicy.ValidateDamageHookArgs(100, -5000, 15, out string negRate));
            True(negRate.Contains("rawRate="));
            True(!DamageFormulaPolicy.ValidateDamageHookArgs(100, 100, 1050, out string badCt));
            True(badCt.Contains("ct="));

            var store = new BattleSessionStore(new BattleRefAllocator("anom"));
            store.BeginBattle(new BattleStartInfo { StageName = "Anom" });
            Eq(0, store.HookAnomalyCount);
            store.RecordHookAnomaly("DamageHooks.Skill", badCt);
            Eq(1, store.HookAnomalyCount);
            True(store.FormatHeartbeat().Contains("anomaly=1"));
        });

        Case("net.dedup_battle_start_short_window_allows_retry", () =>
        {
            var dedup = new NetworkDedupPolicy();
            string payload1 = "{\"battle_seed\":111,\"stage\":1}";
            string payload2 = "{\"battle_seed\":222,\"stage\":1}";

            // First call accepted, 2ms XOR burst duplicate rejected, 350ms retry accepted
            True(dedup.ShouldAccept("BattleStart", payload1, 1000), "first BattleStart must pass");
            True(!dedup.ShouldAccept("BattleStart", payload1, 1002), "2ms burst duplicate must be filtered");
            True(dedup.ShouldAccept("BattleStart", payload1, 1450), "450ms retry with same payload must pass");
            // Different battle_seed passes immediately even at +5ms
            True(dedup.ShouldAccept("BattleStart", payload2, 1455), "different seed must pass immediately");
        });

        Case("net.dedup_read_api_1500ms_window", () =>
        {
            var dedup = new NetworkDedupPolicy();
            string payload = "{\"units\":[1,2,3]}";
            True(dedup.ShouldAccept("UnitList", payload, 1000), "first UnitList must pass");
            True(!dedup.ShouldAccept("UnitList", payload, 1500), "500ms duplicate UnitList must be filtered");
            True(!dedup.ShouldAccept("UnitList", payload, 2400), "1400ms duplicate UnitList must be filtered");
            True(dedup.ShouldAccept("UnitList", payload, 2600), "1600ms later UnitList must pass");
        });

        Case("session.idle_poll_snapshot_does_not_bump_version", () =>
        {
            var store = new BattleSessionStore(new BattleRefAllocator("idle"));
            store.BeginBattle(new BattleStartInfo { StageName = "Idle" });
            TickSnapshot MakeSnap(int ex) => new TickSnapshot
            {
                Ct = 10, MaxCt = 180, Wave = 1, OverRushCap = 101,
                PlayerTeam = new TeamSnapshot { Hp = 50000, MaxHp = 50000, ExGauge = ex, MaxExGauge = 400, RushCount = 5 },
                EnemyTeam = new TeamSnapshot { Hp = 100000, MaxHp = 100000 },
                Units = new List<UnitSnapshot>
                {
                    new UnitSnapshot
                    {
                        SlotIndex = 0, IsPlayer = true, UnitId = 1001, Name = "A", CtPos = 3, Hp = 10000, BattleAtk = 5000, BaseExRate = 120,
                        Buffs = new List<BuffSnapshot> { new BuffSnapshot { SkillType = 300, Value1 = 5000, RemainingCt = 12 } }
                    }
                }
            };

            store.RecordTickSnapshot(MakeSnap(200), emitJsonl: false);
            int v1 = store.Version;
            store.RecordTickSnapshot(MakeSnap(200), emitJsonl: false);
            Eq(v1, store.Version, "identical idle poll snapshot must not bump Version");
            store.RecordTickSnapshot(MakeSnap(240), emitJsonl: false);
            True(store.Version > v1, "changed snapshot must bump Version");
        });

        Case("schema.mechanics_constants_match_csharp_policies", () =>
        {
            string dir = AppContext.BaseDirectory;
            string jsonPath = null;
            for (int i = 0; i < 8 && !string.IsNullOrEmpty(dir); i++)
            {
                string cand = Path.Combine(dir, "schemas", "mechanics_constants.json");
                if (File.Exists(cand)) { jsonPath = cand; break; }
                dir = Directory.GetParent(dir)?.FullName;
            }
            True(jsonPath != null, "schemas/mechanics_constants.json must be discoverable from workspace");
            using var doc = JsonDocument.Parse(File.ReadAllText(jsonPath));
            var root = doc.RootElement;

            var rush = root.GetProperty("rush");
            Eq(rush.GetProperty("standard_cap").GetInt32(), DamageFormulaPolicy.StandardRushCap);
            Eq(rush.GetProperty("over_rush_cap").GetInt32(), DamageFormulaPolicy.OverRushCap);
            Near(rush.GetProperty("standard_max_mult").GetDouble(), DamageFormulaPolicy.ComputeRushMultiplier(101, 101), 1e-6);
            Near(rush.GetProperty("over_rush_max_mult").GetDouble(), DamageFormulaPolicy.ComputeRushMultiplier(300, 300), 1e-6);

            var ct = root.GetProperty("ct");
            Eq(ct.GetProperty("visible_track_max").GetInt32(), CtTimelinePolicy.VisibleTrackMaxCt);
            Eq(ct.GetProperty("hard_track_max").GetInt32(), CtTimelinePolicy.HardTrackMaxCt);
            Eq(ct.GetProperty("return_ct_floor").GetInt32(), CtTimelinePolicy.ReturnCtFloor);
            Eq(ct.GetProperty("pull_forward_min").GetInt32(), CtTimelinePolicy.PullForwardMinCt);
            Eq(ct.GetProperty("unison_charge_min").GetInt32(), CtTimelinePolicy.UnisonChargeMinCt);
            Eq(ct.GetProperty("rumble_winner_retreat").GetInt32(), CtTimelinePolicy.RumbleWinnerRetreatCt);
            var chg = ct.GetProperty("charge_base_ct");
            foreach (var role in new[] { "SPD", "SUP", "ATK", "HEAL", "DEF" })
                Eq(chg.GetProperty(role).GetInt32(), CtTimelinePolicy.DefaultChargeCtForRole(role), $"charge_base_ct[{role}]");

            var kb = root.GetProperty("knockback");
            Eq(kb.GetProperty("normal_attack_base_kb").GetInt32(), CtTimelinePolicy.NormalAttackBaseKb);
            Eq(kb.GetProperty("default_ally_weight").GetInt32(), CtTimelinePolicy.DefaultAllyWeight);
            Eq(kb.GetProperty("def_role_weight").GetInt32(), CtTimelinePolicy.DefRoleWeight);

            var ex = root.GetProperty("ex");
            Eq(ex.GetProperty("gauge_cap").GetInt32(), DamageFormulaPolicy.ExGaugeCap);
            Eq(ex.GetProperty("rate_buff_cap").GetInt32(), DamageFormulaPolicy.ExRateBuffCap);
            Eq(ex.GetProperty("unison_per_unit").GetInt32() * 3, DamageFormulaPolicy.ComputeUnisonExGain(3));

            var stun = root.GetProperty("stun_decay");
            var mobArr = stun.GetProperty("mob");
            var bossArr = stun.GetProperty("boss");
            for (int i = 0; i < 3; i++)
            {
                Eq(mobArr[i].GetInt32(), CtTimelinePolicy.ComputeStunDurationCt(false, i), $"mob stun[{i}]");
                Eq(bossArr[i].GetInt32(), CtTimelinePolicy.ComputeStunDurationCt(true, i), $"boss stun[{i}]");
            }
        });

        Case("ct.infer_sampled_base_ct_handles_reduction_and_bounds", () =>
        {
            // No reduction: finalReturnCt=13 in [11,15] -> 13
            Eq(13, CtTimelinePolicy.InferSampledBaseCt(13, 0.0, 11, 15));
            // 20% CT reduction: base 14 -> floor(14*0.8)=11, so return=11 infers 14 (first match in [11,16])
            int inferred = CtTimelinePolicy.InferSampledBaseCt(11, 20.0, 11, 16);
            Eq(11, CtTimelinePolicy.ComputeReturnCt(inferred, 20.0), "inferred base must reproduce return CT");
            True(inferred >= 11 && inferred <= 16, "inferred base must stay within [minWt,maxWt]");
        });

        Case("session.enemy_deploy_does_not_corrupt_player_return_ct", () =>
        {
            var emitted = new List<string>();
            var store = new BattleSessionStore(new BattleRefAllocator("edep"), (_, l) => emitted.Add(l));
            store.BeginBattle(new BattleStartInfo { StageName = "EDep" });
            store.RecordActionCommit(new ActionCommitRecord { Ct = 5, Wave = 1, IsPlayer = true, CommandKind = "Attack", LeaderSlot = 0, ActorUnitId = 1001, ActorName = "Ally" });
            store.RecordActionCommit(new ActionCommitRecord { Ct = 5, Wave = 1, IsPlayer = false, CommandKind = "EnemyDeploy", LeaderSlot = 0, ActorUnitId = 9001, ActorName = "Mob", SampledBaseCt = new List<int> { 12 }, ReturnCt = new List<int> { 12 } });
            store.RecordSampledReturnCt(0, 14, 11);
            True(emitted.Any(l => l.Contains("\"command\":\"EnemyDeploy\"") && l.Contains("\"is_player\":false")));
            True(emitted.Any(l => l.Contains("\"command\":\"Attack\"") && l.Contains("\"sampled_base_ct\":[14]") && l.Contains("\"return_ct\":[11]")));
        });

        Case("advisor.disabled_by_default_makes_zero_requests", () =>
        {
            using var client = new LocalAdvisorClient(enabled: false, port: 28972, onHintReceived: _ => { });
            True(!client.IsEnabled);
            bool queued = client.TryRequestAdvice("B-adv-0", new TickSnapshot { Ct = 5, Wave = 1 });
            True(!queued, "disabled advisor client must not queue requests");
            Eq(0, client.RequestsAttempted);
        });

        Case("advisor.parses_hint_line_and_handles_offline_silently", () =>
        {
            string sample = "{\"status\":\"ok\",\"hint_line\":\"[\\u5efa\\u8bae] EX2(Slot2) -> Unison +18.4%\"}";
            Eq("[建议] EX2(Slot2) -> Unison +18.4%", LocalAdvisorClient.ExtractHintLine(sample));
            True(LocalAdvisorClient.ExtractHintLine("{\"status\":\"error\"}") == null);

            // Offline closed port must return null cleanly without throwing
            string res = LocalAdvisorClient.PostAdviseRaw("{\"ct\":1}", port: 1, timeoutMs: 80);
            True(res == null, "offline sidecar must silently return null");
        });

        Case("hud.renders_readonly_advisor_hint_when_present", () =>
        {
            var store = new BattleSessionStore(new BattleRefAllocator("advhud"));
            store.BeginBattle(new BattleStartInfo { StageName = "AdvStage" });
            int v0 = store.Version;
            store.SetLiveAdvisorHint("[建议] ATTACK+Carry:EX2 (+18.4%)");
            True(store.Version > v0, "new advisor hint must bump Version");
            int v1 = store.Version;
            store.SetLiveAdvisorHint("[建议] ATTACK+Carry:EX2 (+18.4%)");
            Eq(v1, store.Version, "identical advisor hint must not bump Version");

            var snap = new TickSnapshot { Ct = 10, MaxCt = 180, Wave = 1 };
            var rows = HudFormatPolicy.BuildRows(HudViewMode.Timeline, "B-adv-1", "S", true, true, snap, null, null, null, null, store.LiveAdvisorHint);
            True(rows.Any(r => r.Tone == HudRowTone.Highlight && r.Text.Contains("ATTACK+Carry:EX2")));
        });

        Case("buff.dynamic_426_447_30007_matches_live_0005_log", () =>
        {
            // Verified against real B-261129-232004-0005.jsonl CT=28 Unison (actual_EF=24.55..24.64 vs 16.40*1.50=24.60):
            // 426 DmgUpAllyRateBit (v1=600, v2=2, v3=5 Human|Demon) x 5 allies = 3000 (30%) per stack
            int eff426 = BuffCatalogPolicy.ComputeDynamicEffectiveValue(426, 600, 2, 5, 0, matchingAllyCount: 5, casterExplosionLv: 0);
            Eq(3000, eff426);
            // 447 DmgUpExplosionLv (v1=3000, v2=500, v3=8000): Lv0 -> 3000 (30%), Lv10 -> 8000 (80% cap)
            Eq(3000, BuffCatalogPolicy.ComputeDynamicEffectiveValue(447, 3000, 500, 8000, 0, 0, casterExplosionLv: 0));
            Eq(8000, BuffCatalogPolicy.ComputeDynamicEffectiveValue(447, 3000, 500, 8000, 0, 0, casterExplosionLv: 10));
            // SubRace=377 (Human=1) matches bitmask 5 (Human|Demon)
            True(BuffCatalogPolicy.UnitMatchesBitmask(2, 5, attrType: 4, camp: 2, subRaces: new[] { 1 }));
            True(!BuffCatalogPolicy.UnitMatchesBitmask(2, 5, attrType: 4, camp: 2, subRaces: null));

            var enemyBuffs = new List<BuffSnapshot>();
            for (int i = 0; i < 3; i++) enemyBuffs.Add(new BuffSnapshot { SkillType = 404, Value1 = 8000, RemainingCt = 19 });
            for (int i = 0; i < 22; i++) enemyBuffs.Add(new BuffSnapshot { SkillType = 426, Value1 = 600, EffectiveValue = 3000, RemainingCt = 19 });
            for (int i = 0; i < 8; i++) enemyBuffs.Add(new BuffSnapshot { SkillType = 447, Value1 = 3000, EffectiveValue = 8000, RemainingCt = 19 });
            enemyBuffs.Add(new BuffSnapshot { SkillType = 414, Value1 = 5000, RemainingCt = 19 });

            var (_, _, _, _, dmgTakenPct, namedPct, _, _, _) = BuffCatalogPolicy.SummarizeUnitBuffs(enemyBuffs);
            Near(1540.0, dmgTakenPct, 1e-6, "3*80 + 22*30 + 8*80 = 1540% -> E=16.40");
            Near(50.0, namedPct, 1e-6, "Target = +50% -> F=1.50");
            var br = DamageFormulaPolicy.BuildBrackets(100, 0, false, 0, 0, 0, false, 0, dmgTakenPct, 0, namedPct, 1, 101, 0, 0, 0);
            Near(24.60, br.E_DmgTakenMult * br.F_NamedDebuffMult, 1e-4);
        });

        Case("hud.buffs_view_shows_enemy_countdowns_first_and_groups_stacks", () =>
        {
            var snap = new TickSnapshot
            {
                Ct = 15, MaxCt = 30, Wave = 1,
                PlayerTeam = new TeamSnapshot { Hp = 50000, MaxHp = 50000, ExGauge = 200, MaxExGauge = 400 },
                EnemyTeam = new TeamSnapshot { Hp = 500000, MaxHp = 500000 },
                Units = new List<UnitSnapshot>
                {
                    new UnitSnapshot
                    {
                        SlotIndex = 0, IsPlayer = true, Name = "Ally1",
                        Buffs = new List<BuffSnapshot> { new BuffSnapshot { SkillType = 300, TypeName = "ATK+", Category = BuffCatalogPolicy.CatAtk, Value1 = 30000, RemainingCt = 20 } }
                    },
                    new UnitSnapshot
                    {
                        SlotIndex = 0, IsPlayer = false, Name = "BossEnemy",
                        Buffs = new List<BuffSnapshot>
                        {
                            new BuffSnapshot { SkillType = 426, TypeName = "友方数易伤", Category = BuffCatalogPolicy.CatDmgTaken, Value1 = 600, EffectiveValue = 3000, RemainingCt = 12 },
                            new BuffSnapshot { SkillType = 426, TypeName = "友方数易伤", Category = BuffCatalogPolicy.CatDmgTaken, Value1 = 600, EffectiveValue = 3000, RemainingCt = 12 },
                            new BuffSnapshot { SkillType = 414, TypeName = "標的(+50%)", Category = BuffCatalogPolicy.CatNamedDebuff, Value1 = 5000, RemainingCt = 8 },
                        }
                    }
                }
            };
            var rows = HudFormatPolicy.BuildRows(HudViewMode.Buffs, "B-buff-1", "30CT", true, true, snap, null, null, null, null);
            int enemyIdx = rows.FindIndex(r => r.Text.Contains("[敌1] BossEnemy"));
            int allyIdx = rows.FindIndex(r => r.Text.Contains("[我1] Ally1"));
            True(enemyIdx >= 0 && allyIdx > enemyIdx, "enemy buffs must render ABOVE ally buffs so they are never cut off");
            True(rows.Any(r => r.Text.Contains("易伤+60%") && r.Text.Contains("异名+50%")), "enemy header must show accurate effective vulnerability");
            True(rows.Any(r => r.Text.Contains("30%×2=60%") && r.Text.Contains("余12CT")), "duplicate enemy debuff stacks must collapse with count");
            True(rows.Any(r => r.Text.Contains("標的(+50%)") && r.Text.Contains("余8CT")), "enemy debuff countdown must be visible");
        });

        Case("hud.scroll_clamp_prevents_scrolling_when_content_fits", () =>
        {
            Eq(0, HudFormatPolicy.ClampScrollRow(10, totalRows: 15, visibleRows: 25), "must clamp to 0 when all rows fit");
            Eq(0, HudFormatPolicy.ClampScrollRow(-5, totalRows: 40, visibleRows: 20), "negative scroll clamps to 0");
            Eq(20, HudFormatPolicy.ClampScrollRow(99, totalRows: 40, visibleRows: 20), "max scroll keeps last page full");
            Eq(8, HudFormatPolicy.ClampScrollRow(8, totalRows: 40, visibleRows: 20));
        });

        Case("hud.mouse_wheel_hit_test_restricts_to_panel_rect", () =>
        {
            // Screen 1280x720, panel 560x300 at top-right (margin 12): X in [708, 1268], Y in [408, 708]
            True(HudFormatPolicy.IsPointInsideTopRightPanel(900, 600, 1280, 720, 560, 300), "cursor inside panel");
            True(!HudFormatPolicy.IsPointInsideTopRightPanel(400, 360, 1280, 720, 560, 300), "cursor in game center must NOT scroll HUD");
            True(!HudFormatPolicy.IsPointInsideTopRightPanel(900, 100, 1280, 720, 560, 300), "cursor in bottom command bar must NOT scroll HUD");
        });

        Case("session.ex_delta_tracks_exact_gain_spend_and_overflow", () =>
        {
            var emitted = new List<string>();
            var store = new BattleSessionStore(new BattleRefAllocator("exd"), (_, l) => emitted.Add(l));
            store.BeginBattle(new BattleStartInfo { StageName = "30CT" });
            store.RecordExDelta(new ExDeltaRecord { Ct = 5, Wave = 1, IsPlayer = true, Before = 350, Delta = 120, After = 400, MaxGauge = 400, Overflow = 70 });
            store.RecordExDelta(new ExDeltaRecord { Ct = 5, Wave = 1, IsPlayer = true, Before = 400, Delta = -180, After = 220, MaxGauge = 400, Overflow = 0 });
            store.RecordExDelta(new ExDeltaRecord { Ct = 6, Wave = 1, IsPlayer = false, Before = 390, Delta = 50, After = 400, MaxGauge = 400, Overflow = 40 });
            var sum = store.EndBattle("WIN");
            Eq(120, sum.TotalExGained);
            Eq(180, sum.TotalExSpent);
            Eq(70, sum.TotalExOverflow);
            Eq(1, sum.ExOverflowCount);
            True(emitted.Any(l => l.Contains("\"type\":\"ex_delta\"") && l.Contains("\"overflow\":70")));
            True(emitted.Any(l => l.Contains("\"ex_overflow\":70")));
        });

        Case("hud.displays_ex_overflow_in_top_strip_and_summary", () =>
        {
            var snap = new TickSnapshot
            {
                Ct = 14, MaxCt = 30, Wave = 1,
                PlayerTeam = new TeamSnapshot { Hp = 50000, MaxHp = 50000, ExGauge = 400, MaxExGauge = 400, RushCount = 112 },
                EnemyTeam = new TeamSnapshot { Hp = 1000000, MaxHp = 1000000 },
            };
            var sum = new BattleSummaryInfo
            {
                BattleRef = "B-ovf-1", Result = "IN_PROGRESS", EndCt = 14, MaxCt = 30,
                TotalExGained = 900, TotalExSpent = 720, TotalExOverflow = 145, ExOverflowCount = 3,
            };
            var f5 = HudFormatPolicy.BuildRows(HudViewMode.Timeline, "B-ovf-1", "30CT", true, true, snap, null, null, sum, null);
            True(f5.Any(r => r.Text.Contains("(溢145)")), "F5 top strip must show live EX overflow");
            var f8 = HudFormatPolicy.BuildRows(HudViewMode.Summary, "B-ovf-1", "30CT", true, true, snap, null, null, sum, null);
            True(f8.Any(r => r.Tone == HudRowTone.Warn && r.Text.Contains("溢出浪费:145 (3次)")), "F8 summary must show EX overflow breakdown");
        });

        Case("dmg.unison_effective_atk_divides_by_alive_enemies_and_party_mod", () =>
        {
            // Verified against live 0003 CT 6 (2-unit Unison vs 4 alive enemies):
            // (75600 + 11950) * 1.1 / 4 = 24076 -> * 1.06 * 0.99 * 1.005 = 25392 (within ~2% of live 24522)
            int eff2v4 = DamageFormulaPolicy.ComputeUnisonEffectiveAtk(new[] { 75600, 11950 }, aliveEnemyCount: 4);
            Eq(24076, eff2v4, "2-unit Unison must scale by 1.1 and divide by 4 alive enemies");

            // Verified against live 0015 CT 2 (2-unit Unison [35056, 19833] vs 5 alive enemies):
            // (35056 + 19833) * 1.1 / 5 = 12075.58 -> 12076 (exact match to live batk=12076!)
            int eff2v5 = DamageFormulaPolicy.ComputeUnisonEffectiveAtk(new[] { 35056, 19833 }, aliveEnemyCount: 5);
            Eq(12076, eff2v5, "live 0015 CT 2 Unison effective ATK must equal 12076");

            // 5-unit Full Unison vs 5 alive enemies: sum * 1.5 / 5
            int eff5v5 = DamageFormulaPolicy.ComputeUnisonEffectiveAtk(new[] { 100000, 100000, 100000, 100000, 100000 }, aliveEnemyCount: 5);
            Eq(150000, eff5v5);
        });

        Case("dmg.advantage_bracket_includes_sister_2000_and_keeps_rush_cap_101_without_30043", () =>
        {
            // Sister advantage damage buff (type 2000, +50%) turns Weak C=1.5 into C=2.0 (verified on 0003 seq 6-8: 49028 / 24522 = 2.00x)
            var buffs = new List<BuffSnapshot>
            {
                new BuffSnapshot { SkillType = 2000, Value1 = 5000, RemainingCt = 9999 },
            };
            var (_, _, _, _, _, _, advPct, _, hasOverRush) = BuffCatalogPolicy.SummarizeUnitBuffs(buffs);
            Near(50.0, advPct, 1e-6, "type 2000 must contribute +50% to AdvDmgPct");
            True(!hasOverRush, "without 30043 buff, HasOverRush must stay false");

            var br = DamageFormulaPolicy.BuildBrackets(
                skillBasePercent: 100.0, accessoryExBonusPercent: 0.0, isCritical: false, critDamageBuffPercent: 0.0,
                compatibility: 1, advantageDamageBuffPercent: advPct, targetIsStunned: false, stunDamageBuffPercent: 0.0,
                dmgTakenUpPercent: 0.0, dmgTakenDownPercent: 0.0, namedDebuffPercentSum: 0.0,
                rushCount: 305, rushCap: hasOverRush ? DamageFormulaPolicy.OverRushCap : DamageFormulaPolicy.StandardRushCap,
                extraRushPercent: 0.0, eventBoostPercent: 0.0, damageCutPercent: 0.0);
            Near(2.0, br.C_AttrMult, 1e-6, "C bracket must be 1.5 + 0.5 = 2.0");
            // Live 0015 verification: even at Rush=305, without 30043 G remains capped at 6.70x
            Near(6.70, br.G_RushMult, 1e-6, "G bracket must stay capped at 6.70x without OverRush 30043");
        });

        Case("buff.damage_cut_915_x_925_multiplicative_and_rush_decay", () =>
        {
            // Verified on live B-261129-185607-0014.jsonl enemy passives:
            //   915 PassiveDamageCutType (v1=6000 -> 60%, v2=4 Light, v3=2 exclude Light)
            //   925 PassiveDamageDownRush (v1=7000 -> 70%, v2=100 -> -1% per Rush)
            var enemyBuffs = new List<BuffSnapshot>
            {
                new BuffSnapshot { SkillType = 915, Value1 = 6000, Value2 = 4, Value3 = 2, RemainingCt = 9999 },
                new BuffSnapshot { SkillType = 925, Value1 = 7000, Value2 = 100, Value3 = -1, RemainingCt = 9999 },
            };

            // Non-Light (attr=5 Dark) at Rush 0: (1 - 0.60) * (1 - 0.70) = 0.12 -> combined cut = 88.0%
            double cutDarkR0 = BuffCatalogPolicy.SummarizeDamageCutPercent(enemyBuffs, attackerAttrType: 5, rushBefore: 0);
            Near(88.0, cutDarkR0, 1e-6, "60% x 70% must multiply to I=0.12 (88% cut), NOT clamp to 0");
            var brDarkR0 = DamageFormulaPolicy.BuildBrackets(100, 0, false, 0, 0, 0, false, 0, 0, 0, 0, 1, 101, 0, 0, cutDarkR0);
            Near(0.12, brDarkR0.I_DamageCutMult, 1e-6);

            // Light (attr=4) at Rush 0: 915 excluded -> only 925 (70% cut) -> I = 0.30
            double cutLightR0 = BuffCatalogPolicy.SummarizeDamageCutPercent(enemyBuffs, attackerAttrType: 4, rushBefore: 0);
            Near(70.0, cutLightR0, 1e-6, "Light attacker must bypass 915 (v2=4, v3=2)");

            // Non-Light at Rush 34: 915 (60%) x 925 (70% - 34% = 36%) -> I = 0.40 * 0.64 = 0.256 (74.4% cut)
            double cutDarkR34 = BuffCatalogPolicy.SummarizeDamageCutPercent(enemyBuffs, attackerAttrType: 5, rushBefore: 34);
            Near(74.4, cutDarkR34, 1e-6, "Rush=34 must decay 925 from 70% to 36%, yielding I=0.256");

            // Non-Light at Rush 70+: 925 fully decayed (0%), only 915 (60%) remains
            double cutDarkR80 = BuffCatalogPolicy.SummarizeDamageCutPercent(enemyBuffs, attackerAttrType: 5, rushBefore: 80);
            Near(60.0, cutDarkR80, 1e-6, "Rush>=70 must decay 925 to 0%");
        });

        Case("buff.atk_down_400_subtracts_from_atk_pct", () =>
        {
            var buffs = new List<BuffSnapshot>
            {
                new BuffSnapshot { SkillType = 300, Value1 = 15000, RemainingCt = 20 },
                new BuffSnapshot { SkillType = 400, Value1 = 8333, RemainingCt = 15 },
            };
            var (atkPct, _, _, _, _, _, _, _, _) = BuffCatalogPolicy.SummarizeUnitBuffs(buffs);
            Near(66.67, atkPct, 1e-4, "400 AtkDown must subtract from ATK% total");
            Eq(BuffCatalogPolicy.CatDmgCut, BuffCatalogPolicy.DescribeSkillType(925).Category);
            Eq(BuffCatalogPolicy.CatBarrier, BuffCatalogPolicy.DescribeSkillType(346).Category);
        });
    }
}
