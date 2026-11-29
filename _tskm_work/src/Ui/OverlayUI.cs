using UnityEngine;

namespace TskAnalyzer.Ui;

/// <summary>
/// Thin IL2CPP-injected MonoBehaviour shell (identical pattern to DpsMeter OverlayUI).
/// All real state and logic lives in static OverlayCore / OverlayUGUI.
/// </summary>
public class OverlayUI : MonoBehaviour
{
    public OverlayUI(System.IntPtr ptr) : base(ptr) { }

    private void Awake()
    {
        try { OverlayCore.Awake(); } catch { }
    }

    private void Update()
    {
        try { OverlayCore.Update(); } catch { }
    }

    private void OnGUI()
    {
        try { OverlayCore.OnGUI(); } catch { }
    }

    private void OnDestroy()
    {
        try { OverlayCore.OnDestroy(); } catch { }
    }
}
