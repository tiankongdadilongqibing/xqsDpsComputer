using System;
using HarmonyLib;
using TskAnalyzer.Model;
using TskAnalyzer.Policy;
using TskAnalyzer.Runtime;

namespace TskAnalyzer.Hooks;

/// <summary>
/// Read-only per-segment damage hooks on TSKBattleNote:
///   - SetDamageValue (normal / general attack)
///   - SetSkillDamageValue (EX / skill damage)
///   - SetUnisonDamageValue (Unison Attack)
///   - SetRumbleDamageStatus (Rumble Attack)
/// Uses positional parameters (__0, __1, ...) + Prefix snapshot + Postfix DTO emission.
/// Strictly read-only: never modifies values or blocks execution.
/// </summary>
internal static class DamageHooks
{
    public static void Install(Harmony harmony)
    {
        HookBootstrap.TryPatch(
            harmony, "TSKBattleNote.SetDamageValue",
            typeof(TSKBattleNote), "SetDamageValue",
            new[]
            {
                typeof(long),
                typeof(TSKBattleUtility.AbilityCompatibility),
                typeof(long),
                typeof(bool),
                typeof(TSKBattleNote),
                typeof(bool)
            },
            typeof(DamageHooks),
            prefixName: nameof(OnBeforeNormalDamagePrefix),
            postfixName: nameof(OnAfterNormalDamagePostfix));

        HookBootstrap.TryPatch(
            harmony, "TSKBattleNote.SetSkillDamageValue",
            typeof(TSKBattleNote), "SetSkillDamageValue",
            new[]
            {
                typeof(long),
                typeof(int),
                typeof(long),
                typeof(TSKBattleNote),
                typeof(bool),
                typeof(bool),
                typeof(TSKBattleUtility.AbilityCompatibility),
                typeof(bool),
                typeof(int),
                typeof(bool)
            },
            typeof(DamageHooks),
            prefixName: nameof(OnBeforeSkillDamagePrefix),
            postfixName: nameof(OnAfterSkillDamagePostfix));

        HookBootstrap.TryPatch(
            harmony, "TSKBattleNote.SetUnisonDamageValue",
            typeof(TSKBattleNote), "SetUnisonDamageValue",
            new[]
            {
                typeof(long),
                typeof(TSKBattleUtility.AbilityCompatibility),
                typeof(long),
                typeof(TSKBattleNote)
            },
            typeof(DamageHooks),
            prefixName: nameof(OnBeforeUnisonDamagePrefix),
            postfixName: nameof(OnAfterUnisonDamagePostfix));

        HookBootstrap.TryPatch(
            harmony, "TSKBattleNote.SetRumbleDamageStatus",
            typeof(TSKBattleNote), "SetRumbleDamageStatus",
            new[] { typeof(long), typeof(long) },
            typeof(DamageHooks),
            prefixName: nameof(OnBeforeRumbleDamagePrefix),
            postfixName: nameof(OnAfterRumbleDamagePostfix));
    }

    private static PreDamageSnapshot CaptureBefore(TSKBattleNote defender, TSKBattleNote attacker, bool isUnison = false, bool isCritical = false)
    {
        var snap = new PreDamageSnapshot();
        try
        {
            System.Collections.Generic.List<BuffSnapshot> defBuffs = null;
            if (GameRef.IsAlive(defender))
            {
                snap.TargetStunnedBefore = defender.isStun;
                var defTeam = defender.Team;
                if (GameRef.IsAlive(defTeam))
                {
                    snap.TargetTeamHpBefore = defTeam.HP;
                    snap.TargetBarrierBefore = defTeam.BarrierHP;
                }
                defBuffs = GameStateReader.ReadBuffs(defender);
                var (_, _, _, _, dmgTakenPct, namedPct, _, _, _) = BuffCatalogPolicy.SummarizeUnitBuffs(defBuffs);
                snap.TargetDmgTakenPct = dmgTakenPct;
                snap.TargetNamedDebuffPct = namedPct;
            }

            int atkAttr = 0;
            int atkCamp = 0;
            if (GameRef.IsAlive(attacker))
            {
                try { snap.AttackerBattleAtk = attacker.GetAttack(false); } catch { }
                try
                {
                    if (attacker.UnitData != null)
                    {
                        atkAttr = attacker.UnitData.AttrType;
                        atkCamp = attacker.UnitData.Camp;
                    }
                }
                catch { }
                var atkTeam = attacker.Team;
                if (GameRef.IsAlive(atkTeam))
                {
                    snap.RushBefore = atkTeam.RushCount;
                }
                var atkBuffs = GameStateReader.ReadBuffs(attacker);
                var (_, _, crtDmgPct, _, _, _, advDmgPct, stunDmgPct, hasOverRush) = BuffCatalogPolicy.SummarizeUnitBuffs(atkBuffs);
                snap.AttackerCritDmgPct = crtDmgPct;
                snap.AttackerAdvDmgPct = advDmgPct;
                snap.AttackerStunDmgPct = stunDmgPct;
                snap.OverRushCap = hasOverRush ? DamageFormulaPolicy.OverRushCap : DamageFormulaPolicy.StandardRushCap;

                // Unison Attack effective ATK = sum(participant BattleATK) * PartySizeMod / aliveEnemyCount
                if (isUnison)
                {
                    try
                    {
                        var participantAtks = new System.Collections.Generic.List<int>(5);
                        var main = GameStateReader.CurrentBattleMain;
                        if (GameRef.IsAlive(main) && GameRef.IsAlive(main.battleAttack))
                        {
                            var uList = main.battleAttack.attackerUnisonList;
                            if (uList == null || uList.Count < 2) uList = main.battleAttack.attackerList;
                            if (uList != null && uList.Count >= 2)
                            {
                                for (int i = 0; i < uList.Count; i++)
                                {
                                    var n = uList[i];
                                    if (GameRef.IsAlive(n)) participantAtks.Add(n.GetAttack(false));
                                }
                            }
                        }
                        // Fallback when attackerUnisonList is already cleared during SetUnisonDamageValue:
                        // collect all alive, non-stunned allies at 0 CT on the attacking team.
                        if (participantAtks.Count < 2 && GameRef.IsAlive(attacker.Team) && attacker.Team.NoteList != null)
                        {
                            participantAtks.Clear();
                            for (int i = 0; i < attacker.Team.NoteList.Count; i++)
                            {
                                var ally = attacker.Team.NoteList[i];
                                if (GameRef.IsAlive(ally) && !ally.isDead && !ally.isStun && (ally.isArrive || ally.GetNoteCount <= 0))
                                {
                                    participantAtks.Add(ally.GetAttack(false));
                                }
                            }
                        }
                        if (participantAtks.Count == 0 && snap.AttackerBattleAtk > 0)
                        {
                            participantAtks.Add(snap.AttackerBattleAtk);
                        }

                        int aliveEnemies = 0;
                        if (GameRef.IsAlive(defender) && GameRef.IsAlive(defender.Team) && defender.Team.NoteList != null)
                        {
                            for (int i = 0; i < defender.Team.NoteList.Count; i++)
                            {
                                var en = defender.Team.NoteList[i];
                                if (GameRef.IsAlive(en) && !en.isDead) aliveEnemies++;
                            }
                        }
                        if (aliveEnemies <= 0) aliveEnemies = 1;
                        if (participantAtks.Count > 0)
                        {
                            snap.AttackerBattleAtk = DamageFormulaPolicy.ComputeUnisonEffectiveAtk(participantAtks, aliveEnemies);
                        }
                    }
                    catch { }
                }
            }

            if (defBuffs != null && defBuffs.Count > 0)
            {
                snap.TargetDamageCutPct = BuffCatalogPolicy.SummarizeDamageCutPercent(
                    defBuffs,
                    attackerAttrType: atkAttr,
                    attackerCamp: atkCamp,
                    rushBefore: snap.RushBefore,
                    isUnison: isUnison,
                    isCritical: isCritical,
                    targetIsStunned: snap.TargetStunnedBefore);
            }

            try
            {
                snap.EventBoostPct = TSKBattleCalculationManager.BoostRate;
            }
            catch { }
        }
        catch { }
        return snap;
    }

    private static void EmitSegment(
        string hitKind,
        TSKBattleNote defender,
        TSKBattleNote attacker,
        long damage,
        long rawRate,
        bool isCritical,
        int compatibility,
        double skillBasePct,
        bool ignoreDamageCut = false)
    {
        var pre = AttackSnapshotBuffer.PopOrDefault();
        var main = GameStateReader.CurrentBattleMain;
        int ct = GameRef.IsAlive(main) ? main.turnCount : 0;
        int wave = GameRef.IsAlive(main) ? (main.nowWave + 1) : 1;

        if (!DamageFormulaPolicy.ValidateDamageHookArgs(damage, rawRate, ct, out string rangeReason))
        {
            Output.RuntimeLog.Warn($"DmgRange:{hitKind}", rangeReason);
            Plugin.SessionStore.RecordHookAnomaly($"DamageHooks.{hitKind}", rangeReason);
        }

        bool atkIsPlayer = GameRef.IsAlive(attacker)
            ? GameStateReader.IsPlayerNote(attacker)
            : (GameRef.IsAlive(defender) && !GameStateReader.IsPlayerNote(defender));

        int atkSlot = GameRef.IsAlive(attacker) ? GameStateReader.FindSlotIndex(attacker) : -1;
        int atkUnitId = (GameRef.IsAlive(attacker) && attacker.UnitData != null) ? attacker.UnitData.Id : 0;
        string atkName = (GameRef.IsAlive(attacker) && attacker.UnitData != null)
            ? (!string.IsNullOrEmpty(attacker.UnitData.CharacterName) ? attacker.UnitData.CharacterName : (attacker.UnitData.UnitName ?? $"Unit#{atkUnitId}"))
            : (hitKind == "Rumble" ? "Rumble" : "Unknown");

        int defSlot = GameRef.IsAlive(defender) ? GameStateReader.FindSlotIndex(defender) : -1;
        int defUnitId = (GameRef.IsAlive(defender) && defender.UnitData != null) ? defender.UnitData.Id : 0;
        string defName = (GameRef.IsAlive(defender) && defender.UnitData != null)
            ? (!string.IsNullOrEmpty(defender.UnitData.CharacterName) ? defender.UnitData.CharacterName : (defender.UnitData.UnitName ?? $"Unit#{defUnitId}"))
            : "Target";

        long hpAfter = pre.TargetTeamHpBefore;
        int barAfter = pre.TargetBarrierBefore;
        int rushNow = pre.RushBefore;

        try
        {
            if (GameRef.IsAlive(defender) && GameRef.IsAlive(defender.Team))
            {
                hpAfter = defender.Team.HP;
                barAfter = defender.Team.BarrierHP;
            }
            if (GameRef.IsAlive(attacker) && GameRef.IsAlive(attacker.Team))
            {
                rushNow = Math.Max(rushNow, attacker.Team.RushCount);
            }
        }
        catch { }

        // Estimate skill rate bracket A: if rawRate is provided and skillBasePct wasn't known (e.g. EX skill),
        // keep A=1.0 for normal/unison or infer A from rawRate / other brackets.
        var brackets = DamageFormulaPolicy.BuildBrackets(
            skillBasePercent: skillBasePct,
            accessoryExBonusPercent: 0.0,
            isCritical: isCritical,
            critDamageBuffPercent: pre.AttackerCritDmgPct,
            compatibility: compatibility,
            advantageDamageBuffPercent: pre.AttackerAdvDmgPct,
            targetIsStunned: pre.TargetStunnedBefore,
            stunDamageBuffPercent: pre.AttackerStunDmgPct,
            dmgTakenUpPercent: Math.Max(0.0, pre.TargetDmgTakenPct),
            dmgTakenDownPercent: Math.Max(0.0, -pre.TargetDmgTakenPct),
            namedDebuffPercentSum: pre.TargetNamedDebuffPct,
            rushCount: rushNow,
            rushCap: pre.OverRushCap,
            extraRushPercent: 0.0,
            eventBoostPercent: pre.EventBoostPct,
            damageCutPercent: pre.TargetDamageCutPct,
            ignoreDamageCut: ignoreDamageCut);

        if (hitKind == "Skill" && rawRate > 0 && pre.AttackerBattleAtk > 0)
        {
            // Back-solve effective EX skill rate A when exact skill % wasn't passed on SetSkillDamageValue
            double otherProd = brackets.Product();
            if (otherProd > 1e-6)
            {
                double impliedA = (damage / (pre.AttackerBattleAtk * DamageFormulaPolicy.ExpectedRandomRoll)) / otherProd;
                if (impliedA > 0.1 && impliedA < 500.0) brackets.A_SkillRate = impliedA;
            }
        }

        var seg = new DamageSegmentRecord
        {
            Ct = ct,
            Wave = wave,
            HitKind = hitKind,
            AttackerIsPlayer = atkIsPlayer,
            AttackerSlot = atkSlot,
            AttackerUnitId = atkUnitId,
            AttackerName = atkName,
            TargetSlot = defSlot,
            TargetUnitId = defUnitId,
            TargetName = defName,
            Damage = damage,
            RawRate = rawRate,
            IsCritical = isCritical,
            Compatibility = compatibility,
            BattleAtk = pre.AttackerBattleAtk,
            RushCount = rushNow,
            OverRushCap = pre.OverRushCap,
            TargetStunned = pre.TargetStunnedBefore,
            TargetTeamHpBefore = pre.TargetTeamHpBefore,
            TargetTeamHpAfter = hpAfter,
            TargetBarrierBefore = pre.TargetBarrierBefore,
            TargetBarrierAfter = barAfter,
            Brackets = brackets,
        };

        Plugin.SessionStore.RecordDamageSegment(seg);
    }

    // SetDamageValue(long value, AbilityCompatibility compatibility, long rate, bool isCritical, TSKBattleNote attacker, bool isNormalAttack)
    private static void OnBeforeNormalDamagePrefix(TSKBattleNote __instance, bool __3, TSKBattleNote __4)
    {
        try { AttackSnapshotBuffer.Push(CaptureBefore(__instance, __4, isUnison: false, isCritical: __3)); }
        catch (Exception ex) { Output.RuntimeLog.Warn("NormalDmgPre", ex.Message); }
    }

    private static void OnAfterNormalDamagePostfix(TSKBattleNote __instance, long __0, TSKBattleUtility.AbilityCompatibility __1, long __2, bool __3, TSKBattleNote __4, bool __5)
    {
        try
        {
            if (GameRef.IsNull(__instance)) return;
            Plugin.SessionStore.RecordHookHit("dmgNormal");
            EmitSegment(__5 ? "Normal" : "Attack", __instance, __4, __0, __2, __3, (int)__1, 100.0);
        }
        catch (Exception ex) { Output.RuntimeLog.Warn("NormalDmgPost", ex.Message); }
    }

    // SetSkillDamageValue(long value, int stunValue, long rate, TSKBattleNote attacker, bool isMulti, bool immediate, AbilityCompatibility compatibility, bool isCritical, int count, bool ignoreBarrier)
    private static void OnBeforeSkillDamagePrefix(TSKBattleNote __instance, TSKBattleNote __3, bool __7)
    {
        try { AttackSnapshotBuffer.Push(CaptureBefore(__instance, __3, isUnison: false, isCritical: __7)); }
        catch (Exception ex) { Output.RuntimeLog.Warn("SkillDmgPre", ex.Message); }
    }

    private static void OnAfterSkillDamagePostfix(TSKBattleNote __instance, long __0, int __1, long __2, TSKBattleNote __3, bool __4, bool __5, TSKBattleUtility.AbilityCompatibility __6, bool __7, int __8, bool __9)
    {
        try
        {
            if (GameRef.IsNull(__instance)) return;
            Plugin.SessionStore.RecordHookHit("dmgSkill");
            EmitSegment("Skill", __instance, __3, __0, __2, __7, (int)__6, 100.0);
        }
        catch (Exception ex) { Output.RuntimeLog.Warn("SkillDmgPost", ex.Message); }
    }

    // SetUnisonDamageValue(long value, AbilityCompatibility compatibility, long rate, TSKBattleNote attacker)
    private static void OnBeforeUnisonDamagePrefix(TSKBattleNote __instance, TSKBattleNote __3)
    {
        try { AttackSnapshotBuffer.Push(CaptureBefore(__instance, __3, isUnison: true)); }
        catch (Exception ex) { Output.RuntimeLog.Warn("UnisonDmgPre", ex.Message); }
    }

    private static void OnAfterUnisonDamagePostfix(TSKBattleNote __instance, long __0, TSKBattleUtility.AbilityCompatibility __1, long __2, TSKBattleNote __3)
    {
        try
        {
            if (GameRef.IsNull(__instance)) return;
            Plugin.SessionStore.RecordHookHit("dmgUnison");
            // Unison Attack can never crit
            EmitSegment("Unison", __instance, __3, __0, __2, false, (int)__1, 100.0);
        }
        catch (Exception ex) { Output.RuntimeLog.Warn("UnisonDmgPost", ex.Message); }
    }

    // SetRumbleDamageStatus(long value, long rate)
    private static void OnBeforeRumbleDamagePrefix(TSKBattleNote __instance)
    {
        try { AttackSnapshotBuffer.Push(CaptureBefore(__instance, null)); }
        catch (Exception ex) { Output.RuntimeLog.Warn("RumbleDmgPre", ex.Message); }
    }

    private static void OnAfterRumbleDamagePostfix(TSKBattleNote __instance, long __0, long __1)
    {
        try
        {
            if (GameRef.IsNull(__instance)) return;
            Plugin.SessionStore.RecordHookHit("dmgRumble");
            // Rumble ignores attribute compatibility and Damage Cut
            EmitSegment("Rumble", __instance, null, __0, __1, false, 0, 100.0, ignoreDamageCut: true);
        }
        catch (Exception ex) { Output.RuntimeLog.Warn("RumbleDmgPost", ex.Message); }
    }
}
