using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using Il2CppInterop.Runtime.InteropTypes.Arrays;
using TskAnalyzer.Policy;
using UnityEngine;
using UnityEngine.UI;

namespace TskAnalyzer.Ui;

/// <summary>
/// Pooled uGUI overlay for Twinkle Star Knights:
///   - CanvasGroup.blocksRaycasts = false (complete click-through so battle controls are never blocked)
///   - Hold Shift to instantaneously hide while targeting
///   - Self-healing Canvas survival check across Wave / Scene transitions
///   - Dirty-checked Text row pool (zero per-frame allocations)
///   - F5 Timeline | F6 Damage A-I | F7 Buffs | F8 Summary | F9 Toggle | F10 ShowEnemies
/// </summary>
public static class OverlayUGUI
{
    public static bool Visible = true;
    public static bool ShowEnemies = true;
    public static HudViewMode View = HudViewMode.Timeline;

    private static Canvas _canvas;
    private static CanvasGroup _canvasGroup;
    private static RectTransform _panelRt;
    private static Image _bg;
    private static RectTransform _contentRt;
    private static readonly List<Text> _rowTexts = new List<Text>();
    private static readonly List<RectTransform> _rowRts = new List<RectTransform>();
    private static Sprite _whiteSprite;
    private static Font _font;
    private static bool _fontAttempted;
    private static float _fontLastTry;
    private static bool _fontWarned;

    private static int _lastVersion = -1;
    private static HudViewMode _lastView = (HudViewMode)(-1);
    private static bool _lastShowEnemies = true;
    private static float _lastRefresh;
    private static float _scrollOffset;
    private static float _contentHeight;
    private static float _panelHeight;

    private static bool _prevF5, _prevF6, _prevF7, _prevF8, _prevF9, _prevF10, _prevPgUp, _prevPgDn;

    private static readonly Color HeaderColor = new Color(1.00f, 0.84f, 0.42f, 1f);
    private static readonly Color AllyColor = new Color(0.84f, 0.94f, 1.00f, 1f);
    private static readonly Color EnemyColor = new Color(1.00f, 0.72f, 0.68f, 1f);
    private static readonly Color NeutralColor = new Color(0.90f, 0.90f, 0.90f, 1f);
    private static readonly Color WarnColor = new Color(1.00f, 0.52f, 0.32f, 1f);
    private static readonly Color DimColor = new Color(0.64f, 0.68f, 0.74f, 1f);
    private static readonly Color HighlightColor = new Color(0.58f, 0.96f, 0.68f, 1f);

    private const float PanelWidth = 620f;
    private const float RowHeight = 19f;
    private const float Pad = 8f;

    [DllImport("user32.dll")]
    private static extern short GetAsyncKeyState(int vKey);

    private static bool KeyDown(int vk) => (GetAsyncKeyState(vk) & 0x8000) != 0;

    public static bool EnsureCreated()
    {
        if (!GameRef.IsNull(_canvas) && !GameRef.IsNull(_panelRt) && !GameRef.IsNull(_contentRt))
            return true;

        try
        {
            _rowTexts.Clear();
            _rowRts.Clear();

            var root = new GameObject("TskAnalyzerCanvas");
            UnityEngine.Object.DontDestroyOnLoad(root);

            _canvas = root.AddComponent<Canvas>();
            _canvas.renderMode = RenderMode.ScreenSpaceOverlay;
            _canvas.sortingOrder = 9999;

            var scaler = root.AddComponent<CanvasScaler>();
            scaler.uiScaleMode = CanvasScaler.ScaleMode.ConstantPixelSize;

            // Complete click-through so bottom command area and left ACT track stay clickable!
            _canvasGroup = root.AddComponent<CanvasGroup>();
            _canvasGroup.blocksRaycasts = false;
            _canvasGroup.interactable = false;

            var panelGo = new GameObject("TskAnalyzerPanel");
            panelGo.transform.SetParent(root.transform, false);
            _bg = panelGo.AddComponent<Image>();
            _bg.sprite = GetWhiteSprite();
            float alpha = Plugin.CfgPanelOpacity != null ? Mathf.Clamp(Plugin.CfgPanelOpacity.Value, 0.2f, 0.95f) : 0.72f;
            _bg.color = new Color(0.04f, 0.05f, 0.09f, alpha);
            _bg.raycastTarget = false;
            _panelRt = _bg.rectTransform;

            // Top-right corner keeps the left ACT timeline and bottom command buttons clear
            _panelRt.anchorMin = new Vector2(1f, 1f);
            _panelRt.anchorMax = new Vector2(1f, 1f);
            _panelRt.pivot = new Vector2(1f, 1f);
            _panelRt.anchoredPosition = new Vector2(-12f, -12f);

            var contentGo = new GameObject("TskAnalyzerContent");
            contentGo.transform.SetParent(panelGo.transform, false);
            _contentRt = contentGo.AddComponent<RectTransform>();
            _contentRt.anchorMin = new Vector2(0f, 1f);
            _contentRt.anchorMax = new Vector2(1f, 1f);
            _contentRt.pivot = new Vector2(0f, 1f);
            _contentRt.anchoredPosition = new Vector2(Pad, -Pad);

            _lastVersion = -1;
            return true;
        }
        catch (Exception ex)
        {
            Output.RuntimeLog.Warn("OverlayUGUI.EnsureCreated", ex.Message);
            return false;
        }
    }

    public static void PollHotkeysOnly()
    {
        bool f5 = KeyDown(0x74);
        bool f6 = KeyDown(0x75);
        bool f7 = KeyDown(0x76);
        bool f8 = KeyDown(0x77);
        bool f9 = KeyDown(0x78);
        bool f10 = KeyDown(0x79);
        bool pgUp = KeyDown(0x21);
        bool pgDn = KeyDown(0x22);

        if (f5 && !_prevF5) { View = HudViewMode.Timeline; Visible = true; _scrollOffset = 0f; }
        if (f6 && !_prevF6) { View = HudViewMode.Damage; Visible = true; _scrollOffset = 0f; }
        if (f7 && !_prevF7) { View = HudViewMode.Buffs; Visible = true; _scrollOffset = 0f; }
        if (f8 && !_prevF8) { View = HudViewMode.Summary; Visible = true; _scrollOffset = 0f; }
        if (f9 && !_prevF9) { Visible = !Visible; }
        if (f10 && !_prevF10) { ShowEnemies = !ShowEnemies; }
        if (pgUp && !_prevPgUp) { _scrollOffset = Math.Max(0f, _scrollOffset - RowHeight * 4f); _lastVersion = -1; }
        if (pgDn && !_prevPgDn) { _scrollOffset += RowHeight * 4f; _lastVersion = -1; }

        _prevF5 = f5; _prevF6 = f6; _prevF7 = f7; _prevF8 = f8;
        _prevF9 = f9; _prevF10 = f10; _prevPgUp = pgUp; _prevPgDn = pgDn;
    }

    public static void Tick()
    {
        PollHotkeysOnly();

        // Canvas survival self-check (Wave transitions / returning to home screen)
        if (!EnsureCreated()) return;

        // Hold Shift instant-hide
        bool shiftHide = (Plugin.CfgShiftInstantHide == null || Plugin.CfgShiftInstantHide.Value) && KeyDown(0x10);
        bool effectiveVisible = Visible && !shiftHide;
        if (!GameRef.IsNull(_canvasGroup))
        {
            _canvasGroup.alpha = effectiveVisible ? 1f : 0f;
        }
        if (!effectiveVisible) return;

        int ver = Plugin.SessionStore.Version;
        float now = Time.unscaledTime;
        bool dirty = ver != _lastVersion || View != _lastView || ShowEnemies != _lastShowEnemies;
        if (!dirty && now - _lastRefresh < 1.0f) return;

        _lastVersion = ver;
        _lastView = View;
        _lastShowEnemies = ShowEnemies;
        _lastRefresh = now;

        RenderCurrentRows();
    }

    private static void RenderCurrentRows()
    {
        var (bref, stage, inBattle, snap, stats, recent, summary, degraded) = Plugin.SessionStore.GetUiSnapshot();
        var rows = HudFormatPolicy.BuildRows(View, bref, stage, inBattle, ShowEnemies, snap, stats, recent, summary, degraded);

        EnsurePool(rows.Count);
        Font font = GetFont();

        _contentHeight = rows.Count * RowHeight;
        float maxPanelH = Math.Max(220f, Screen.height * 0.72f);
        _panelHeight = Math.Min(maxPanelH, _contentHeight + Pad * 2f);
        float maxScroll = Math.Max(0f, _contentHeight - (_panelHeight - Pad * 2f));
        _scrollOffset = Mathf.Clamp(_scrollOffset, 0f, maxScroll);

        _panelRt.sizeDelta = new Vector2(PanelWidth, _panelHeight);
        _contentRt.sizeDelta = new Vector2(PanelWidth - Pad * 2f, _contentHeight);

        int firstVisible = Math.Max(0, (int)Math.Floor(_scrollOffset / RowHeight));
        int maxVisible = Math.Max(1, (int)Math.Floor((_panelHeight - Pad * 2f) / RowHeight));

        for (int i = 0; i < _rowTexts.Count; i++)
        {
            var txt = _rowTexts[i];
            if (GameRef.IsNull(txt)) continue;

            int rowIdx = firstVisible + i;
            bool active = i < maxVisible && rowIdx < rows.Count;
            if (txt.gameObject.activeSelf != active) txt.gameObject.SetActive(active);
            if (!active) continue;

            var row = rows[rowIdx];
            if (!GameRef.IsNull(font) && !GameRef.Same(txt.font, font))
            {
                txt.font = font;
                try { txt.material = font.material; } catch { }
            }
            txt.text = row.Text;
            txt.color = ToneToColor(row.Tone);

            var rt = _rowRts[i];
            rt.anchorMin = new Vector2(0f, 1f);
            rt.anchorMax = new Vector2(1f, 1f);
            rt.pivot = new Vector2(0f, 1f);
            rt.anchoredPosition = new Vector2(0f, -(i * RowHeight));
            rt.sizeDelta = new Vector2(0f, RowHeight);
        }
    }

    public static void DrawImGuiFallback()
    {
        bool shiftHide = (Plugin.CfgShiftInstantHide == null || Plugin.CfgShiftInstantHide.Value) && KeyDown(0x10);
        if (!Visible || shiftHide) return;

        var (bref, stage, inBattle, snap, stats, recent, summary, degraded) = Plugin.SessionStore.GetUiSnapshot();
        var rows = HudFormatPolicy.BuildRows(View, bref, stage, inBattle, ShowEnemies, snap, stats, recent, summary, degraded);

        float x = Math.Max(10f, Screen.width - PanelWidth - 12f);
        float y = 12f;
        float h = Math.Min(Screen.height * 0.72f, rows.Count * RowHeight + Pad * 2f);
        GUI.Box(new Rect(x, y, PanelWidth, h), "");

        int maxVis = Math.Max(1, (int)((h - Pad * 2f) / RowHeight));
        for (int i = 0; i < Math.Min(rows.Count, maxVis); i++)
        {
            GUI.contentColor = ToneToColor(rows[i].Tone);
            GUI.Label(new Rect(x + Pad, y + Pad + i * RowHeight, PanelWidth - Pad * 2f, RowHeight + 2f), rows[i].Text);
        }
        GUI.contentColor = Color.white;
    }

    private static void EnsurePool(int n)
    {
        int cap = Math.Min(n, 48);
        while (_rowTexts.Count < cap)
        {
            var rowGo = new GameObject("TskRow");
            rowGo.transform.SetParent(_contentRt, false);
            rowGo.AddComponent<RectTransform>();
            var t = rowGo.AddComponent<Text>();
            t.font = GetFont();
            t.fontSize = 13;
            t.color = Color.white;
            t.alignment = TextAnchor.MiddleLeft;
            t.horizontalOverflow = HorizontalWrapMode.Overflow;
            t.verticalOverflow = VerticalWrapMode.Truncate;
            t.raycastTarget = false;
            if (!GameRef.IsNull(t.font))
            {
                try { t.material = t.font.material; } catch { }
            }
            _rowTexts.Add(t);
            _rowRts.Add(t.rectTransform);
        }
    }

    private static Font GetFont()
    {
        if (!GameRef.IsNull(_font)) return _font;
        if (_fontAttempted && Time.unscaledTime - _fontLastTry < 3f) return _font;
        _fontLastTry = Time.unscaledTime;
        _fontAttempted = true;
        try
        {
            _font = Font.CreateDynamicFontFromOSFont((Il2CppStringArray)new[] { "Microsoft YaHei", "Yu Gothic UI", "Meiryo", "SimHei" }, 13);
            if (GameRef.IsNull(_font)) _font = Font.CreateDynamicFontFromOSFont("Microsoft YaHei", 13);
            if (GameRef.IsNull(_font)) _font = Font.CreateDynamicFontFromOSFont("Arial", 13);
        }
        catch (Exception ex)
        {
            if (!_fontWarned) { _fontWarned = true; Plugin.LogSource?.LogWarning($"[TskAnalyzer][UI] font error: {ex.Message}"); }
        }
        return _font;
    }

    private static Sprite GetWhiteSprite()
    {
        if (!GameRef.IsNull(_whiteSprite)) return _whiteSprite;
        var tex = new Texture2D(1, 1);
        tex.SetPixel(0, 0, Color.white);
        tex.Apply();
        _whiteSprite = Sprite.Create(tex, new Rect(0, 0, 1, 1), new Vector2(0.5f, 0.5f));
        return _whiteSprite;
    }

    private static Color ToneToColor(HudRowTone tone)
    {
        return tone switch
        {
            HudRowTone.Header => HeaderColor,
            HudRowTone.Ally => AllyColor,
            HudRowTone.Enemy => EnemyColor,
            HudRowTone.Warn => WarnColor,
            HudRowTone.Dim => DimColor,
            HudRowTone.Highlight => HighlightColor,
            _ => NeutralColor,
        };
    }
}
