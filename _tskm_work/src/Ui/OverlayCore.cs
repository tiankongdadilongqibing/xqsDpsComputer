using System;
using TskAnalyzer.Hooks;
using TskAnalyzer.Policy;
using UnityEngine;

namespace TskAnalyzer.Ui;

/// <summary>
/// Routes overlay lifecycle between pooled uGUI (default) and IMGUI fallback,
/// and performs throttled live polling of TSKBattleMain during active battles
/// so HUD stays fresh even during command-selection pauses.
/// </summary>
public static class OverlayCore
{
    private static bool _useImGui;
    private static bool _disabled;
    private static bool _awoke;
    private static int _lastFrame = -1;
    private static float _lastPollTime;
    private static float _lastErrorLog;

    public static void Awake()
    {
        if (_awoke) return;
        _awoke = true;
        string mode = (Plugin.CfgOverlayMode?.Value ?? "ugui").Trim().ToLowerInvariant();
        _disabled = mode == "none";
        _useImGui = mode == "imgui";
        if (!_disabled && !_useImGui)
        {
            if (!OverlayUGUI.EnsureCreated())
            {
                _useImGui = true;
                Plugin.LogSource?.LogWarning("[TskAnalyzer] uGUI init failed; falling back to IMGUI.");
            }
        }
    }

    public static void Update()
    {
        if (_disabled) return;
        if (!_awoke) Awake();
        try
        {
            int frame = Time.frameCount;
            if (frame == _lastFrame) return;
            _lastFrame = frame;

            PollLiveBattleState();
            if (!_useImGui)
            {
                OverlayUGUI.Tick();
            }
            else
            {
                OverlayUGUI.PollHotkeysOnly();
            }
        }
        catch (Exception ex)
        {
            if (Time.unscaledTime - _lastErrorLog > 5f)
            {
                _lastErrorLog = Time.unscaledTime;
                Output.RuntimeLog.Warn("OverlayCore.Update", ex.Message);
            }
        }
    }

    public static void OnGUI()
    {
        if (_disabled || !_useImGui) return;
        try
        {
            OverlayUGUI.DrawImGuiFallback();
        }
        catch { }
    }

    public static void OnDestroy()
    {
        try { Output.RuntimeLog.Flush(); } catch { }
    }

    private static void PollLiveBattleState()
    {
        if (!Plugin.SessionStore.InBattle) return;
        float now = Time.unscaledTime;
        if (now - _lastPollTime < 0.35f) return;
        _lastPollTime = now;

        var main = GameStateReader.CurrentBattleMain;
        if (GameRef.IsNull(main)) return;
        // Refresh in-memory snapshot for HUD without flooding JSONL on idle command selection
        var snap = GameStateReader.ReadTickSnapshot(main, null);
        if (snap != null)
        {
            Plugin.SessionStore.RecordTickSnapshot(snap, emitJsonl: false);
            MaybeQueryLiveAdvisor(snap);
        }
    }

    private static void MaybeQueryLiveAdvisor(Model.TickSnapshot snap)
    {
        var client = Plugin.AdvisorClient;
        if (client == null || !client.IsEnabled || snap == null) return;

        bool hasArrivedAlly = false;
        if (snap.Units != null)
        {
            for (int i = 0; i < snap.Units.Count; i++)
            {
                var u = snap.Units[i];
                if (u.IsPlayer && !u.IsDead && !u.IsStun && (u.CtPos <= 0 || u.IsArrive))
                {
                    hasArrivedAlly = true;
                    break;
                }
            }
        }
        bool isSelectPhase = !string.IsNullOrEmpty(snap.Phase) &&
            (snap.Phase.IndexOf("Command", StringComparison.OrdinalIgnoreCase) >= 0 ||
             snap.Phase.IndexOf("Select", StringComparison.OrdinalIgnoreCase) >= 0);

        if (hasArrivedAlly || isSelectPhase)
        {
            client.TryRequestAdvice(Plugin.SessionStore.CurrentBattleRef, snap);
        }
    }
}
