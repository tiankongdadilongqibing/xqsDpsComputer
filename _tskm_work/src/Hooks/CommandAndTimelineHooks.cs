using System;
using System.Collections.Generic;
using HarmonyLib;
using TKS.Network.Domain;
using TskAnalyzer.Model;

namespace TskAnalyzer.Hooks;

/// <summary>
/// Read-only command commit &amp; CT timeline hooks:
///   - TSKBattleMain.SelectCommandAction (Attack / Unison / Charge + leader + target)
///   - TSKBattleAttack.UseExSkill (manual EX1 / EX2 button)
///   - TSKBattleSkillManager.SetSkillEffect (authoritative EX skill execution, works in Auto/Manual)
///   - TSKBattleNote.DeployNote (captures exact sampled return CT after each action!)
///   - TSKBattleSisterUnit.ExecuteActiveSkill (Sister active skill trigger)
/// </summary>
internal static class CommandAndTimelineHooks
{
    public static void Install(Harmony harmony)
    {
        HookBootstrap.TryPatch(
            harmony, "TSKBattleMain.SelectCommandAction",
            typeof(TSKBattleMain), "SelectCommandAction",
            new[] { typeof(TSKBattleCommandSelect.CommandKind), typeof(int), typeof(int) },
            typeof(CommandAndTimelineHooks),
            postfixName: nameof(OnSelectCommandPostfix));

        HookBootstrap.TryPatch(
            harmony, "TSKBattleAttack.UseExSkill",
            typeof(TSKBattleAttack), "UseExSkill",
            new[] { typeof(int) },
            typeof(CommandAndTimelineHooks),
            postfixName: nameof(OnUseExSkillPostfix));

        HookBootstrap.TryPatch(
            harmony, "TSKBattleSkillManager.SetSkillEffect",
            typeof(TSKBattleSkillManager), "SetSkillEffect",
            new[]
            {
                typeof(BattleStartSkillDatumEntity),
                typeof(int),
                typeof(int),
                typeof(int),
                typeof(Il2CppSystem.Collections.Generic.List<TSKBattleNote>),
                typeof(Il2CppSystem.Collections.Generic.List<TSKBattleNote>),
                typeof(int),
                typeof(TSKBattleAttack)
            },
            typeof(CommandAndTimelineHooks),
            prefixName: nameof(OnSetSkillEffectPrefix));

        HookBootstrap.TryPatch(
            harmony, "TSKBattleNote.DeployNote",
            typeof(TSKBattleNote), "DeployNote",
            new[] { typeof(int) },
            typeof(CommandAndTimelineHooks),
            postfixName: nameof(OnDeployNotePostfix));

        HookBootstrap.TryPatch(
            harmony, "TSKBattleSisterUnit.ExecuteActiveSkill",
            typeof(TSKBattleSisterUnit), "ExecuteActiveSkill",
            new[]
            {
                typeof(int),
                typeof(int),
                typeof(Il2CppSystem.Collections.Generic.List<TSKBattleNote>),
                typeof(Il2CppSystem.Collections.Generic.List<TSKBattleNote>),
                typeof(int),
                typeof(TSKBattleAttack),
                typeof(bool)
            },
            typeof(CommandAndTimelineHooks),
            postfixName: nameof(OnSisterActiveSkillPostfix));
    }

    private static void OnSelectCommandPostfix(TSKBattleMain __instance, TSKBattleCommandSelect.CommandKind __0, int __1, int __2)
    {
        try
        {
            if (GameRef.IsNull(__instance)) return;
            Plugin.SessionStore.RecordHookHit("cmd");
            var actors = new List<int>();
            int actorUnitId = 0;
            string actorName = "";

            if (__instance.arrivePlayerNoteList != null)
            {
                for (int i = 0; i < __instance.arrivePlayerNoteList.Count; i++)
                {
                    var n = __instance.arrivePlayerNoteList[i];
                    if (GameRef.IsNull(n)) continue;
                    int slot = GameStateReader.FindSlotIndex(n);
                    actors.Add(slot);
                    if (slot == __1 || i == 0)
                    {
                        if (n.UnitData != null)
                        {
                            actorUnitId = n.UnitData.Id;
                            actorName = !string.IsNullOrEmpty(n.UnitData.CharacterName)
                                ? n.UnitData.CharacterName
                                : (n.UnitData.UnitName ?? "");
                        }
                    }
                }
            }

            int leaderPos = actors.IndexOf(__1);
            if (leaderPos > 0)
            {
                actors.RemoveAt(leaderPos);
                actors.Insert(0, __1);
            }

            int exBefore = GameRef.IsAlive(__instance.playerTeam) ? __instance.playerTeam.SkillGauge : 0;
            int rushBefore = GameRef.IsAlive(__instance.playerTeam) ? __instance.playerTeam.RushCount : 0;

            var cmd = new ActionCommitRecord
            {
                Ct = __instance.turnCount,
                Wave = __instance.nowWave + 1,
                CommandKind = __0.ToString(),
                LeaderSlot = __1,
                TargetSlot = __2,
                ExSkillIndex = 0,
                ActorUnitId = actorUnitId,
                ActorName = actorName,
                ActorSlots = actors,
                PlayerExBefore = exBefore,
                RushBefore = rushBefore,
            };

            Plugin.SessionStore.RecordActionCommit(cmd);
        }
        catch (Exception ex)
        {
            Output.RuntimeLog.Warn("OnSelectCommand", ex.Message);
        }
    }

    private static void OnUseExSkillPostfix(TSKBattleAttack __instance, int __0)
    {
        try
        {
            if (GameRef.IsNull(__instance)) return;
            Plugin.SessionStore.RecordHookHit("useEx");
        }
        catch (Exception ex)
        {
            Output.RuntimeLog.Warn("OnUseExSkill", ex.Message);
        }
    }

    // SetSkillEffect(BattleStartSkillDatumEntity skill, int skillIndex, int attackerIndex, int defenderIndex, List<TSKBattleNote> attackList, List<TSKBattleNote> defenceList, int rushCount, TSKBattleAttack attack)
    private static void OnSetSkillEffectPrefix(
        BattleStartSkillDatumEntity __0,
        int __1,
        int __2,
        int __3,
        Il2CppSystem.Collections.Generic.List<TSKBattleNote> __4,
        int __6)
    {
        try
        {
            if (__0 == null || __4 == null || __2 < 0 || __2 >= __4.Count) return;
            var actor = __4[__2];
            if (GameRef.IsNull(actor) || !GameStateReader.IsPlayerNote(actor)) return;

            Plugin.SessionStore.RecordHookHit("exExec");
            var main = GameStateReader.CurrentBattleMain;
            int ct = GameRef.IsAlive(main) ? main.turnCount : 0;
            int wave = GameRef.IsAlive(main) ? (main.nowWave + 1) : 1;
            int exBefore = (GameRef.IsAlive(main) && GameRef.IsAlive(main.playerTeam)) ? main.playerTeam.SkillGauge : 0;

            int slot = GameStateReader.FindSlotIndex(actor);
            int unitId = actor.UnitData != null ? actor.UnitData.Id : 0;
            string name = actor.UnitData != null
                ? (!string.IsNullOrEmpty(actor.UnitData.CharacterName) ? actor.UnitData.CharacterName : (actor.UnitData.UnitName ?? ""))
                : "";

            int exIdx = __1 == 1 ? 2 : 1; // skillIndex: 0=EX1, 1=EX2
            var cmd = new ActionCommitRecord
            {
                Ct = ct,
                Wave = wave,
                CommandKind = exIdx == 2 ? "Ex2" : "Ex1",
                LeaderSlot = slot,
                TargetSlot = __3,
                ExSkillIndex = exIdx,
                ActorUnitId = unitId,
                ActorName = string.IsNullOrEmpty(__0.skill_name) ? name : $"{name}:{__0.skill_name}",
                ActorSlots = slot >= 0 ? new List<int> { slot } : new List<int>(),
                PlayerExBefore = exBefore,
                RushBefore = __6,
            };
            Plugin.SessionStore.RecordActionCommit(cmd);
        }
        catch (Exception ex)
        {
            Output.RuntimeLog.Warn("OnSetSkillEffect", ex.Message);
        }
    }

    private static void OnDeployNotePostfix(TSKBattleNote __instance, int __0)
    {
        try
        {
            if (GameRef.IsNull(__instance)) return;
            bool isPlayer = GameStateReader.IsPlayerNote(__instance);
            Plugin.SessionStore.RecordHookHit(isPlayer ? "deploy" : "enemyDeploy");
            int slot = GameStateReader.FindSlotIndex(__instance);
            int finalReturnCt = __instance.GetNoteCount;

            int minWt = 0, maxWt = 0;
            try { minWt = __instance.GetMinWt(); } catch { }
            try { maxWt = __instance.GetMaxWt(); } catch { }
            var buffs = GameStateReader.ReadBuffs(__instance);
            var (_, _, _, ctRedPct, _, _, _, _, _) = Policy.BuffCatalogPolicy.SummarizeUnitBuffs(buffs);
            int sampledBaseCt = Policy.CtTimelinePolicy.InferSampledBaseCt(finalReturnCt, ctRedPct, minWt, maxWt);

            if (isPlayer)
            {
                Plugin.SessionStore.RecordSampledReturnCt(slot, sampledBaseCt, finalReturnCt);
            }
            else
            {
                var main = GameStateReader.CurrentBattleMain;
                int ct = GameRef.IsAlive(main) ? main.turnCount : 0;
                int wave = GameRef.IsAlive(main) ? (main.nowWave + 1) : 1;
                var ud = __instance.UnitData;
                var cmd = new ActionCommitRecord
                {
                    Ct = ct,
                    Wave = wave,
                    IsPlayer = false,
                    CommandKind = "EnemyDeploy",
                    LeaderSlot = slot,
                    TargetSlot = -1,
                    ActorUnitId = ud != null ? ud.Id : 0,
                    ActorName = ud != null ? (!string.IsNullOrEmpty(ud.CharacterName) ? ud.CharacterName : (ud.UnitName ?? "")) : "",
                    ActorSlots = slot >= 0 ? new List<int> { slot } : new List<int>(),
                    SampledBaseCt = new List<int> { sampledBaseCt },
                    ReturnCt = new List<int> { finalReturnCt },
                };
                Plugin.SessionStore.RecordActionCommit(cmd);
            }
        }
        catch (Exception ex)
        {
            Output.RuntimeLog.Warn("OnDeployNote", ex.Message);
        }
    }

    private static void OnSisterActiveSkillPostfix(TSKBattleSisterUnit __instance, int __0, int __1)
    {
        try
        {
            if (__instance == null) return;
            Plugin.SessionStore.RecordHookHit("sister");
            var main = GameStateReader.CurrentBattleMain;
            int ct = GameRef.IsAlive(main) ? main.turnCount : 0;
            int wave = GameRef.IsAlive(main) ? (main.nowWave + 1) : 1;
            int exBefore = (GameRef.IsAlive(main) && GameRef.IsAlive(main.playerTeam)) ? main.playerTeam.SkillGauge : 0;
            int rushBefore = (GameRef.IsAlive(main) && GameRef.IsAlive(main.playerTeam)) ? main.playerTeam.RushCount : 0;

            var ud = __instance.UnitData;
            var cmd = new ActionCommitRecord
            {
                Ct = ct,
                Wave = wave,
                CommandKind = "Sister",
                LeaderSlot = __0,
                TargetSlot = __1,
                ExSkillIndex = 0,
                ActorUnitId = ud != null ? ud.Id : 0,
                ActorName = ud != null ? (!string.IsNullOrEmpty(ud.CharacterName) ? ud.CharacterName : (ud.UnitName ?? "Sister")) : "Sister",
                PlayerExBefore = exBefore,
                RushBefore = rushBefore,
            };
            Plugin.SessionStore.RecordActionCommit(cmd);
        }
        catch (Exception ex)
        {
            Output.RuntimeLog.Warn("OnSisterActiveSkill", ex.Message);
        }
    }
}
