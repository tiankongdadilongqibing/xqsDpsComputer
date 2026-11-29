using System;
using System.Reflection;
using HarmonyLib;

namespace TskAnalyzer.Hooks;

/// <summary>
/// Dynamic per-hook bootstrapper (Evolution #1 from tsk_bepinex_architecture.md):
///   - NEVER calls Harmony.PatchAll() (one missing method cannot disable the rest of the plugin)
///   - Resolves each target method via AccessTools at startup
///   - Reports any missing/failed hook to BattleSessionStore.RegisterDegradedHook() so the HUD
///     and battle_summary explicitly surface degradation instead of failing silently.
/// </summary>
internal static class HookBootstrap
{
    public static int AppliedCount { get; private set; }
    public static int DegradedCount { get; private set; }

    public static bool TryPatch(
        Harmony harmony,
        string label,
        Type targetType,
        string methodName,
        Type[] paramTypes,
        Type patchClass,
        string prefixName = null,
        string postfixName = null)
    {
        try
        {
            if (targetType == null)
            {
                ReportDegraded(label, "type not found");
                return false;
            }

            MethodBase target = paramTypes != null
                ? AccessTools.Method(targetType, methodName, paramTypes)
                : ResolveUniqueMethod(targetType, methodName);

            if (target == null)
            {
                ReportDegraded(label, "method signature not found");
                return false;
            }

            var pre = !string.IsNullOrEmpty(prefixName) ? new HarmonyMethod(patchClass, prefixName) : null;
            var post = !string.IsNullOrEmpty(postfixName) ? new HarmonyMethod(patchClass, postfixName) : null;
            harmony.Patch(target, prefix: pre, postfix: post);
            AppliedCount++;
            Plugin.LogSource?.LogInfo($"[TskAnalyzer] hook applied: {label}");
            Output.RuntimeLog.Write($"[HOOK] applied: {label}");
            return true;
        }
        catch (Exception ex)
        {
            ReportDegraded(label, ex.Message);
            return false;
        }
    }

    private static MethodInfo ResolveUniqueMethod(Type targetType, string methodName)
    {
        var m = AccessTools.Method(targetType, methodName);
        if (m != null) return m;
        int count = 0;
        MethodInfo found = null;
        foreach (var mi in AccessTools.GetDeclaredMethods(targetType))
        {
            if (mi.Name == methodName)
            {
                count++;
                found = mi;
            }
        }
        return count == 1 ? found : null;
    }

    private static void ReportDegraded(string label, string reason)
    {
        DegradedCount++;
        string msg = $"{label} ({reason})";
        Plugin.LogSource?.LogWarning($"[TskAnalyzer] hook degraded: {msg}");
        Output.RuntimeLog.Warn("HOOK-DEGRADED", msg);
        Plugin.SessionStore?.RegisterDegradedHook(label);
    }

    public static void InstallAll(Harmony harmony)
    {
        AppliedCount = 0;
        DegradedCount = 0;

        BattleLifecycleHooks.Install(harmony);
        DamageHooks.Install(harmony);
        CommandAndTimelineHooks.Install(harmony);
        NetworkHooks.Install(harmony);

        Plugin.LogSource?.LogInfo($"[TskAnalyzer] hook bootstrap complete: applied={AppliedCount}, degraded={DegradedCount}");
        Output.RuntimeLog.Write($"[HOOK] bootstrap complete: applied={AppliedCount}, degraded={DegradedCount}");
    }
}
