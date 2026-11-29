using System;
using HarmonyLib;
using TKS.Network;
using TKS.Network.Domain;
using TskAnalyzer.Policy;

namespace TskAnalyzer.Hooks;

/// <summary>
/// Passive read-only capture of decrypted API JSON responses via TKS.Network.HttpClient.FormatData.
///
/// NOTE (measured 2026-11-29): FormatData(apiName, _data, _key) is invoked up to 4x within ~2ms
/// per API response for XOR masking/unmasking. We inspect BOTH input (__1) and output (__result),
/// record ONLY plaintext JSON starting with '{', and delegate deduplication to NetworkDedupPolicy
/// (300ms burst filter on battle/start so retries are never dropped; 1500ms on idempotent read APIs).
/// </summary>
internal static class NetworkHooks
{
    private static readonly NetworkDedupPolicy Dedup = new NetworkDedupPolicy();

    public static void Install(Harmony harmony)
    {
        if (Plugin.CfgCaptureApiSync != null && !Plugin.CfgCaptureApiSync.Value)
        {
            Plugin.LogSource?.LogInfo("[TskAnalyzer] API sync capture disabled by config.");
            return;
        }

        HookBootstrap.TryPatch(
            harmony, "TKS.Network.HttpClient.FormatData",
            typeof(HttpClient), "FormatData",
            new[] { typeof(ApiName), typeof(string), typeof(string) },
            typeof(NetworkHooks),
            postfixName: nameof(OnFormatDataPostfix));
    }

    private static void OnFormatDataPostfix(ApiName __0, string __1, string __result)
    {
        try
        {
            switch (__0)
            {
                case ApiName.BattleStart:
                case ApiName.MockBattleStart:
                case ApiName.BattleEnd:
                case ApiName.MockBattleEnd:
                case ApiName.UnitList:
                case ApiName.WarehouseList:
                case ApiName.SisterList:
                case ApiName.EquipList:
                    break;
                default:
                    return;
            }

            string json = PickPlaintextJson(__1, __result);
            if (string.IsNullOrEmpty(json)) return;

            string apiStr = __0.ToString();
            long nowMs = DateTimeOffset.UtcNow.ToUnixTimeMilliseconds();
            if (!Dedup.ShouldAccept(apiStr, json, nowMs))
                return;

            Plugin.SessionStore.RecordApiSync(apiStr, json);
            Output.RuntimeLog.Write($"[API] captured plaintext {apiStr} ({json.Length} chars)");
        }
        catch (Exception ex)
        {
            Output.RuntimeLog.Warn("OnFormatData", ex.Message);
        }
    }

    private static string PickPlaintextJson(string input, string output)
    {
        if (!string.IsNullOrEmpty(output) && output[0] == '{') return output;
        if (!string.IsNullOrEmpty(input) && input[0] == '{') return input;
        return null;
    }
}
