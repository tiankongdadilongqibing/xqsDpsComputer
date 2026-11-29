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
    private static readonly Stack<(int Before, int MaxGauge, bool IsPlayer)> ExBeforeStack =
        new Stack<(int Before, int MaxGauge, bool IsPlayer)>();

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

        HookBootstrap.TryPatch(
            harmony, "TSKBattleTeam.AddExGague",
            typeof(TSKBattleTeam), "AddExGague",
            new[] { typeof(int), typeof(bool) },
            typeof(CommandAndTimelineHooks),
            prefixName: nameof(OnBeforeAddExGaugePrefix),
            postfixName: nameof(OnAfterAddExGaugePostfix));
    }

    private static void OnBeforeAddExGaugePrefix(TSKBattleTeam __instance)
    {
        try
        {
            if (GameRef.IsNull(__instance))
            {
                ExBeforeStack.Push((0, Policy.DamageFormulaPolicy.ExGaugeCap, false));
                return;
            }
            int before = __instance.SkillGauge;
            int max = __instance.MaxSkillGauge > 0 ? __instance.MaxSkillGauge : Policy.DamageFormulaPolicy.ExGaugeCap;
            bool isPlayer = __instance.Type == TSKBattleTeam.TeamType.Player;
            ExBeforeStack.Push((before, max, isPlayer));
        }
        catch
        {
            ExBeforeStack.Push((0, Policy.DamageFormulaPolicy.ExGaugeCap, false));
        }
    }

    private static void OnAfterAddExGaugePostfix(TSKBattleTeam __instance, int __0, bool __1)
    {
        try
        {
            var pre = ExBeforeStack.Count > 0
                ? ExBeforeStack.Pop()
                : (Before: 0, MaxGauge: Policy.DamageFormulaPolicy.ExGaugeCap, IsPlayer: false);
            if (GameRef.IsNull(__instance) || __0 == 0) return;

            Plugin.SessionStore.RecordHookHit("exDelta");
            var main = GameStateReader.CurrentBattleMain;
            int ct = GameRef.IsAlive(main) ? main.turnCount : 0;
            int wave = GameRef.IsAlive(main) ? (main.nowWave + 1) : 1;
            int after = __instance.SkillGauge;
            int overflow = __0 > 0 ? Math.Max(0, pre.Before + __0 - pre.MaxGauge) : 0;

            Plugin.SessionStore.RecordExDelta(new ExDeltaRecord
            {
                Ct = ct,
                Wave = wave,
                IsPlayer = pre.IsPlayer,
                Before = pre.Before,
                Delta = __0,
                After = after,
                MaxGauge = pre.MaxGauge,
                Overflow = overflow,
                IsDrain = __1,
            });
        }
        catch (Exception ex)
        {
            Output.RuntimeLog.Warn("OnAddExGauge", ex.Message);
        }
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
                AvailableExOptions = ReadAvailableExOptions(__instance.arrivePlayerNoteList),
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

    private static List<AvailableExOption> ReadAvailableExOptions(Il2CppSystem.Collections.Generic.List<TSKBattleNote> arrivedNotes)
    {
        var list = new List<AvailableExOption>();
        if (arrivedNotes == null) return list;
        try
        {
            for (int i = 0; i < arrivedNotes.Count; i++)
            {
                var n = arrivedNotes[i];
                if (GameRef.IsNull(n) || n.UnitData == null) continue;
                int slot = GameStateReader.FindSlotIndex(n);
                int uid = n.UnitData.Id;
                string uname = !string.IsNullOrEmpty(n.UnitData.CharacterName) ? n.UnitData.CharacterName : (n.UnitData.UnitName ?? "");
                bool isAwake = false;
                try { isAwake = n.SpecificSkillData != null && n.SpecificSkillData.isAwakening; } catch { }

                try
                {
                    var activeSkills = n.GetSkill(false);
                    if (activeSkills != null)
                    {
                        int lim = Math.Min(2, activeSkills.Count);
                        for (int k = 0; k < lim; k++)
                        {
                            var sk = activeSkills[k];
                            if (sk == null) continue;
                            int cost = sk.cost_ex_gauge;
                            try { int liveCost = n.GetSkillCost(k); if (liveCost >= 0) cost = liveCost; } catch { }
                            int cd = k == 0 ? n.SkillCoolTime1 : n.SkillCoolTime2;
                            list.Add(new AvailableExOption
                            {
                                SlotIndex = slot,
                                UnitId = uid,
                                UnitName = uname,
                                ExIndex = k + 1,
                                SkillId = sk.skill_id != 0 ? sk.skill_id : sk.m_skill_id,
                                SkillName = sk.skill_name ?? "",
                                ActualCost = cost,
                                CoolTime = cd,
                                IsSpecific = isAwake || sk.special_skill_id != 0,
                            });
                        }
                    }
                }
                catch { }
            }
        }
        catch { }
        return list;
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
            int skillId = __0.skill_id != 0 ? __0.skill_id : __0.m_skill_id;
            int actualCost = __0.cost_ex_gauge;
            try
            {
                int liveCost = actor.GetSkillCost(__1);
                if (liveCost >= 0) actualCost = liveCost;
            }
            catch { }
            bool isSpecific = false;
            try
            {
                isSpecific = __0.special_skill_id != 0 || (actor.SpecificSkillData != null && actor.SpecificSkillData.isAwakening);
            }
            catch { }

            var cmd = new ActionCommitRecord
            {
                Ct = ct,
                Wave = wave,
                CommandKind = exIdx == 2 ? "Ex2" : "Ex1",
                LeaderSlot = slot,
                TargetSlot = __3,
                ExSkillIndex = exIdx,
                SkillId = skillId,
                ActualExCost = actualCost,
                IsSpecificForm = isSpecific,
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
