using System;
using HarmonyLib;
using TKS.Network;
using TKS.Network.Domain;

namespace TskAnalyzer.Hooks;

/// <summary>
/// Passive read-only capture of decrypted API JSON responses via TKS.Network.HttpClient.FormatData.
///
/// NOTE (measured 2026-11-29): FormatData(apiName, _data, _key) is invoked for XOR masking/unmasking
/// (often 4x per response). We inspect BOTH input (__1) and output (__result), record ONLY plaintext
/// JSON starting with '{', and deduplicate identical payloads within 5 seconds to avoid disk bloat.
/// </summary>
internal static class NetworkHooks
{
    private static string _lastDedupKey = "";
    private static DateTime _lastDedupUtc = DateTime.MinValue;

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

            string head = json.Length > 64 ? json.Substring(0, 64) : json;
            string dedupKey = $"{(int)__0}:{json.Length}:{head}";
            var now = DateTime.UtcNow;
            if (dedupKey == _lastDedupKey && (now - _lastDedupUtc).TotalSeconds < 5.0)
                return;
            _lastDedupKey = dedupKey;
            _lastDedupUtc = now;

            Plugin.SessionStore.RecordApiSync(__0.ToString(), json);
            Output.RuntimeLog.Write($"[API] captured plaintext {__0} ({json.Length} chars)");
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
