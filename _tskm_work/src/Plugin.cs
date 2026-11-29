using System;
using System.IO;
using BepInEx;
using BepInEx.Configuration;
using BepInEx.Logging;
using BepInEx.Unity.IL2CPP;
using HarmonyLib;
using Il2CppInterop.Runtime.Injection;
using TskAnalyzer.Hooks;
using TskAnalyzer.Model;
using TskAnalyzer.Output;
using TskAnalyzer.Runtime;
using TskAnalyzer.Ui;
using UnityEngine;

namespace TskAnalyzer;

[BepInPlugin(BuildInfo.Guid, BuildInfo.Name, BuildInfo.Version)]
public class Plugin : BasePlugin
{
    public static ManualLogSource LogSource;
    public static BattleSessionStore SessionStore;
    public static AsyncJsonlWriter JsonlWriter;
    public static LocalAdvisorClient AdvisorClient;

    public static ConfigEntry<string> CfgOverlayMode;
    public static ConfigEntry<bool> CfgShowEnemies;
    public static ConfigEntry<bool> CfgShiftInstantHide;
    public static ConfigEntry<float> CfgPanelOpacity;
    public static ConfigEntry<bool> CfgCaptureApiSync;
    public static ConfigEntry<bool> CfgEnableLiveAdvisor;
    public static ConfigEntry<int> CfgAdvisorPort;

    private Harmony _harmony;

    public override void Load()
    {
        LogSource = Log;
        RuntimeLog.Init();

        CfgOverlayMode = Config.Bind("Overlay", "OverlayMode", "ugui",
            "Overlay renderer: ugui (default, pooled click-through) | imgui (fallback) | none (hooks only).");
        CfgShowEnemies = Config.Bind("Overlay", "ShowEnemies", true,
            "Show enemy units and enemy damage segments in the live HUD (F10 toggles in-game).");
        CfgShiftInstantHide = Config.Bind("Overlay", "ShiftInstantHide", true,
            "Hold Shift to instantaneously hide the HUD while selecting targets.");
        CfgPanelOpacity = Config.Bind("Overlay", "PanelOpacity", 0.72f,
            "Background opacity of the uGUI overlay panel (0.20 - 0.95).");
        CfgCaptureApiSync = Config.Bind("Capture", "CaptureApiSync", true,
            "Passively record decrypted battle/start, unit/list, warehouse/list, sister/list JSON responses into .jsonl for offline solver calibration.");
        CfgEnableLiveAdvisor = Config.Bind("Advisor", "EnableLiveAdvisor", false,
            "Optional read-only live advisor sidecar client (default OFF). Queries 127.0.0.1:<AdvisorPort>/advise asynchronously during command selection; never clicks or modifies game state.");
        CfgAdvisorPort = Config.Bind("Advisor", "AdvisorPort", LocalAdvisorClient.DefaultPort,
            "Local loopback TCP port for advisor_server.py (default 28972).");

        OverlayUGUI.ShowEnemies = CfgShowEnemies.Value;

        string logDir = Path.Combine(Paths.PluginPath, "TskAnalyzer", "logs");
        JsonlWriter = new AsyncJsonlWriter(logDir);
        SessionStore = new BattleSessionStore(BattleRefAllocator.CreateDefault(), JsonlWriter.Enqueue);
        AdvisorClient = new LocalAdvisorClient(
            enabled: CfgEnableLiveAdvisor.Value,
            port: CfgAdvisorPort.Value,
            onHintReceived: hint => SessionStore?.SetLiveAdvisorHint(hint));

        _harmony = new Harmony(BuildInfo.Guid);
        HookBootstrap.InstallAll(_harmony);

        try
        {
            ClassInjector.RegisterTypeInIl2Cpp<OverlayUI>();
            var host = new GameObject("TskAnalyzerOverlayHost");
            UnityEngine.Object.DontDestroyOnLoad(host);
            host.hideFlags = HideFlags.HideAndDontSave;
            host.AddComponent<OverlayUI>();
            OverlayCore.Awake();
            LogSource.LogInfo($"[TskAnalyzer] v{BuildInfo.Version} loaded. Logs -> {logDir}");
            RuntimeLog.Write($"[INIT] v{BuildInfo.Version} loaded. Logs -> {logDir}");
        }
        catch (Exception ex)
        {
            LogSource.LogError($"[TskAnalyzer] OverlayUI bootstrap failed: {ex.Message}");
            RuntimeLog.Warn("INIT", ex.Message);
        }
    }

    public override bool Unload()
    {
        try { SessionStore?.EndBattle("UNLOAD"); } catch { }
        try { AdvisorClient?.Dispose(); } catch { }
        try { JsonlWriter?.Dispose(); } catch { }
        try { RuntimeLog.Flush(); } catch { }
        try { _harmony?.UnpatchSelf(); } catch { }
        return base.Unload();
    }
}
