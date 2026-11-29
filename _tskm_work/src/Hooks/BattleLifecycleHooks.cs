using System;
using HarmonyLib;
using TKS.Network.Domain;

namespace TskAnalyzer.Hooks;

/// <summary>
/// Read-only lifecycle hooks on TSKBattleMain and TSKBattleManager:
///   - Initialize / WaveInitialize / ReStartObjects / QTEResutl / Move / ActionEnd / End / SetResultData
///   - TSKBattleManager.InitializeResult / RematchStart
///
/// NOTE (measured 2026-11-29 on 光輝の塔227F + 上級：30CT):
/// TSKBattleResultManager.SetBattleResultSendData() is invoked during battle INITIALIZATION
/// (1.5s after Initialize, before CT 0!), NOT exclusively at battle end. Closing the session
/// there caused all mid-battle ticks/actions/damage to be dropped! We now close only on real
/// end paths (TSKBattleMain.End, TSKBattleMain.SetResultData when battle has progressed,
/// TSKBattleManager.InitializeResult, and Retry paths).
/// </summary>
internal static class BattleLifecycleHooks
{
    private static int _lastLoggedMoveCt = -1;

    public static void Install(Harmony harmony)
    {
        HookBootstrap.TryPatch(
            harmony, "TSKBattleMain.Initialize",
            typeof(TSKBattleMain), "Initialize",
            new[] { typeof(BattleStartResultEntity) },
            typeof(BattleLifecycleHooks),
            postfixName: nameof(OnBattleInitializePostfix));

        HookBootstrap.TryPatch(
            harmony, "TSKBattleMain.WaveInitialize",
            typeof(TSKBattleMain), "WaveInitialize",
            new[] { typeof(int), typeof(bool) },
            typeof(BattleLifecycleHooks),
            postfixName: nameof(OnWaveInitializePostfix));

        HookBootstrap.TryPatch(
            harmony, "TSKBattleMain.ReStartObjects",
            typeof(TSKBattleMain), "ReStartObjects",
            Type.EmptyTypes,
            typeof(BattleLifecycleHooks),
            prefixName: nameof(OnReStartObjectsPrefix));

        HookBootstrap.TryPatch(
            harmony, "TSKBattleMain.QTEResutl",
            typeof(TSKBattleMain), "QTEResutl",
            new[] { typeof(TSKBattleQTE.Timing) },
            typeof(BattleLifecycleHooks),
            postfixName: nameof(OnQteResultPostfix));

        HookBootstrap.TryPatch(
            harmony, "TSKBattleMain.Move",
            typeof(TSKBattleMain), "Move",
            Type.EmptyTypes,
            typeof(BattleLifecycleHooks),
            postfixName: nameof(OnMovePostfix));

        HookBootstrap.TryPatch(
            harmony, "TSKBattleMain.ActionEnd",
            typeof(TSKBattleMain), "ActionEnd",
            Type.EmptyTypes,
            typeof(BattleLifecycleHooks),
            postfixName: nameof(OnActionEndPostfix));

        HookBootstrap.TryPatch(
            harmony, "TSKBattleMain.End",
            typeof(TSKBattleMain), "End",
            Type.EmptyTypes,
            typeof(BattleLifecycleHooks),
            prefixName: nameof(OnBattleEndPrefix));

        HookBootstrap.TryPatch(
            harmony, "TSKBattleMain.SetResultData",
            typeof(TSKBattleMain), "SetResultData",
            Type.EmptyTypes,
            typeof(BattleLifecycleHooks),
            postfixName: nameof(OnSetResultDataPostfix));

        HookBootstrap.TryPatch(
            harmony, "TSKBattleManager.InitializeResult",
            typeof(TSKBattleManager), "InitializeResult",
            Type.EmptyTypes,
            typeof(BattleLifecycleHooks),
            prefixName: nameof(OnManagerInitializeResultPrefix));

        HookBootstrap.TryPatch(
            harmony, "TSKBattleManager.RematchStart",
            typeof(TSKBattleManager), "RematchStart",
            Type.EmptyTypes,
            typeof(BattleLifecycleHooks),
            prefixName: nameof(OnManagerRematchStartPrefix));

        HookBootstrap.TryPatch(
            harmony, "TSKBattleMain.BattleUpdate",
            typeof(TSKBattleMain), "BattleUpdate",
            Type.EmptyTypes,
            typeof(BattleLifecycleHooks),
            postfixName: nameof(OnUiTickDriverPostfix));

        HookBootstrap.TryPatch(
            harmony, "TSKBattleTeam.Update",
            typeof(TSKBattleTeam), "Update",
            Type.EmptyTypes,
            typeof(BattleLifecycleHooks),
            postfixName: nameof(OnUiTickDriverPostfix));
    }

    private static void OnUiTickDriverPostfix()
    {
        try { Ui.OverlayCore.Update(); }
        catch { }
    }

    private static void OnBattleInitializePostfix(TSKBattleMain __instance, BattleStartResultEntity __0)
    {
        try
        {
            if (GameRef.IsNull(__instance)) return;
            GameStateReader.CurrentBattleMain = __instance;
            _lastLoggedMoveCt = -1;
            var startInfo = GameStateReader.ReadBattleStart(__instance, __0);
            string bref = Plugin.SessionStore.BeginBattle(startInfo);
            Plugin.SessionStore.RecordHookHit("init");
            Output.RuntimeLog.Write($"[BATTLE] start ref={bref} stage={startInfo.StageName} mode={startInfo.BattleMode} limit={startInfo.TimeLimitCt}");
        }
        catch (Exception ex)
        {
            Output.RuntimeLog.Warn("OnBattleInitialize", ex.Message);
        }
    }

    private static void OnWaveInitializePostfix(TSKBattleMain __instance, int __0, bool __1)
    {
        try
        {
            if (GameRef.IsNull(__instance)) return;
            GameStateReader.CurrentBattleMain = __instance;
            if (__1)
            {
                _lastLoggedMoveCt = -1;
                var startInfo = GameStateReader.ReadBattleStart(__instance, __instance.battleData);
                string bref = Plugin.SessionStore.BeginBattle(startInfo);
                Output.RuntimeLog.Write($"[BATTLE] retry new_ref={bref} wave={__0 + 1}");
            }
            if (__instance.maxTurnCount > 0)
            {
                Plugin.SessionStore.UpdateTimeLimitCt(__instance.maxTurnCount);
            }
            Plugin.SessionStore.RecordHookHit("wave");
            var snap = GameStateReader.ReadTickSnapshot(__instance, $"WaveInit:{__0 + 1}");
            Plugin.SessionStore.RecordTickSnapshot(snap, emitJsonl: true);
        }
        catch (Exception ex)
        {
            Output.RuntimeLog.Warn("OnWaveInitialize", ex.Message);
        }
    }

    private static void OnReStartObjectsPrefix(TSKBattleMain __instance)
    {
        try
        {
            if (Plugin.SessionStore.InBattle && Plugin.SessionStore.HasActivity)
            {
                CloseCurrentBattle(__instance, "RETRY", "ReStartObjects");
            }
        }
        catch (Exception ex)
        {
            Output.RuntimeLog.Warn("OnReStartObjects", ex.Message);
        }
    }

    private static void OnQteResultPostfix(TSKBattleMain __instance, TSKBattleQTE.Timing __0)
    {
        try
        {
            if (GameRef.IsNull(__instance)) return;
            Plugin.SessionStore.RecordHookHit("qte");
            Plugin.SessionStore.RecordRocketStart((int)__0);
            var snap = GameStateReader.ReadTickSnapshot(__instance, "AfterQTE");
            Plugin.SessionStore.RecordTickSnapshot(snap, emitJsonl: true);
        }
        catch (Exception ex)
        {
            Output.RuntimeLog.Warn("OnQteResult", ex.Message);
        }
    }

    private static void OnMovePostfix(TSKBattleMain __instance)
    {
        try
        {
            if (GameRef.IsNull(__instance)) return;
            GameStateReader.CurrentBattleMain = __instance;
            int ct = __instance.turnCount;
            if (ct != _lastLoggedMoveCt)
            {
                _lastLoggedMoveCt = ct;
                Plugin.SessionStore.RecordHookHit("move");
                var snap = GameStateReader.ReadTickSnapshot(__instance, "Move");
                Plugin.SessionStore.RecordTickSnapshot(snap, emitJsonl: true);
            }
        }
        catch (Exception ex)
        {
            Output.RuntimeLog.Warn("OnMove", ex.Message);
        }
    }

    private static void OnActionEndPostfix(TSKBattleMain __instance)
    {
        try
        {
            if (GameRef.IsNull(__instance)) return;
            Plugin.SessionStore.RecordHookHit("actionEnd");
            var snap = GameStateReader.ReadTickSnapshot(__instance, "ActionEnd");
            Plugin.SessionStore.RecordTickSnapshot(snap, emitJsonl: true);
        }
        catch (Exception ex)
        {
            Output.RuntimeLog.Warn("OnActionEnd", ex.Message);
        }
    }

    private static void OnBattleEndPrefix(TSKBattleMain __instance)
    {
        try
        {
            if (GameRef.IsNull(__instance)) return;
            if (!Plugin.SessionStore.InBattle) return;
            CloseCurrentBattle(__instance, MapEndStatus(__instance.endStatus), "Main.End");
        }
        catch (Exception ex)
        {
            Output.RuntimeLog.Warn("OnBattleEnd", ex.Message);
        }
    }

    private static void OnSetResultDataPostfix(TSKBattleMain __instance)
    {
        try
        {
            if (GameRef.IsNull(__instance)) return;
            if (!Plugin.SessionStore.InBattle) return;
            // Guard against init-time calls: only close if battle actually finished or had gameplay activity
            if (__instance.endStatus == TSKBattleMain.BattleEndStatus.None && !Plugin.SessionStore.HasActivity)
                return;
            CloseCurrentBattle(__instance, MapEndStatus(__instance.endStatus), "Main.SetResultData");
        }
        catch (Exception ex)
        {
            Output.RuntimeLog.Warn("OnSetResultData", ex.Message);
        }
    }

    private static void OnManagerInitializeResultPrefix(TSKBattleManager __instance)
    {
        try
        {
            if (GameRef.IsNull(__instance)) return;
            if (!Plugin.SessionStore.InBattle) return;
            string res = __instance.isClear ? "WIN"
                : (__instance.isTimeOver ? "TIMEOVER"
                : (__instance.isRetire ? "RETIRE" : MapEndStatus(__instance.mainEndStatus)));
            CloseCurrentBattle(__instance.battleMain, res, "Manager.InitializeResult");
        }
        catch (Exception ex)
        {
            Output.RuntimeLog.Warn("OnManagerInitializeResult", ex.Message);
        }
    }

    private static void OnManagerRematchStartPrefix(TSKBattleManager __instance)
    {
        try
        {
            if (Plugin.SessionStore.InBattle && Plugin.SessionStore.HasActivity)
            {
                CloseCurrentBattle(__instance?.battleMain, "RETRY", "Manager.RematchStart");
            }
        }
        catch (Exception ex)
        {
            Output.RuntimeLog.Warn("OnManagerRematchStart", ex.Message);
        }
    }

    private static string MapEndStatus(TSKBattleMain.BattleEndStatus status)
    {
        return status switch
        {
            TSKBattleMain.BattleEndStatus.Win => "WIN",
            TSKBattleMain.BattleEndStatus.Lose => "LOSE",
            TSKBattleMain.BattleEndStatus.Retire => "RETIRE",
            TSKBattleMain.BattleEndStatus.TimeOver => "TIMEOVER",
            TSKBattleMain.BattleEndStatus.ReStart => "RETRY",
            _ => "END",
        };
    }

    private static void CloseCurrentBattle(TSKBattleMain main, string result, string source)
    {
        if (!Plugin.SessionStore.InBattle) return;
        if (GameRef.IsAlive(main))
        {
            var snap = GameStateReader.ReadTickSnapshot(main, "End");
            Plugin.SessionStore.RecordTickSnapshot(snap, emitJsonl: true);
        }

        long maxTurn = 0, overkill = 0;
        int maxRush = 0, rumbleWins = 0;
        try
        {
            var rm = Singleton<TSKBattleResultManager>.Instance;
            if (rm != null)
            {
                maxTurn = rm.MaxTurnDamage;
                overkill = rm.OverKillDamage;
                maxRush = rm.MaxRush;
                rumbleWins = rm.RumbleWinCount;
            }
        }
        catch { }

        string hb = Plugin.SessionStore.FormatHeartbeat();
        var summary = Plugin.SessionStore.EndBattle(result, maxTurn, overkill, maxRush, rumbleWins);
        Output.RuntimeLog.Write($"[BATTLE] end({source}) ref={summary?.BattleRef} result={result} dmg={summary?.TotalPlayerDamage} maxTurn={summary?.MaxTurnDamage} residualHp={summary?.Reconcile?.ResidualHp}");
        Output.RuntimeLog.Write($"[HEARTBEAT] {hb}");
        Output.RuntimeLog.Flush();
    }
}
