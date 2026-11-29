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
///   - Dynamic background width &amp; height: expands to fit text, wraps cleanly when reaching max width
///   - HorizontalWrapMode.Wrap + VerticalWrapMode.Overflow + measured preferredHeight per row
///   - Hold Shift to instantaneously hide while targeting
///   - Self-healing Canvas survival check across Wave / Scene transitions
///   - F5 Timeline | F6 Damage A-I | F7 Buffs | F8 Summary | F9 Toggle | F10 ShowEnemies | Wheel/PgUp/PgDn Scroll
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
    private static readonly List<string> _cachedRowText = new List<string>();
    private static readonly List<HudRowTone> _cachedRowTone = new List<HudRowTone>();
    private static readonly List<float> _cachedRowHeight = new List<float>();
    private static readonly List<float> _cachedRowPrefW = new List<float>();
    private static float _cachedTextBoxW = -1f;
    private static Sprite _whiteSprite;
    private static Font _font;
    private static bool _fontAttempted;
    private static float _fontLastTry;
    private static bool _fontWarned;
    private static bool _firstRenderLogged;

    private static int _lastVersion = -1;
    private static HudViewMode _lastView = (HudViewMode)(-1);
    private static bool _lastShowEnemies = true;
    private static int _lastScreenW;
    private static int _lastScreenH;
    private static float _lastRefresh;
    private static bool _scrollDirty;
    private static int _scrollRow;
    private static int _maxScrollRow;
    private static float _panelWidth = 560f;
    private static float _panelHeight = 120f;

    private static bool _prevF5, _prevF6, _prevF7, _prevF8, _prevF9, _prevF10, _prevPgUp, _prevPgDn;

    private static readonly Color HeaderColor = new Color(1.00f, 0.84f, 0.42f, 1f);
    private static readonly Color AllyColor = new Color(0.84f, 0.94f, 1.00f, 1f);
    private static readonly Color EnemyColor = new Color(1.00f, 0.72f, 0.68f, 1f);
    private static readonly Color NeutralColor = new Color(0.90f, 0.90f, 0.90f, 1f);
    private static readonly Color WarnColor = new Color(1.00f, 0.52f, 0.32f, 1f);
    private static readonly Color DimColor = new Color(0.64f, 0.68f, 0.74f, 1f);
    private static readonly Color HighlightColor = new Color(0.58f, 0.96f, 0.68f, 1f);

    private const float MinPanelWidth = 460f;
    private const float BaseRowHeight = 19f;
    private const float Pad = 10f;
    private const float PxPerCol = 7.4f;
    private const float MinRenderIntervalSec = 0.09f; // 90ms throttle on high-frequency damage updates
    private const int MaxPoolRows = 96;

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
            _cachedRowText.Clear();
            _cachedRowTone.Clear();
            _cachedRowHeight.Clear();
            _cachedRowPrefW.Clear();
            _cachedTextBoxW = -1f;

            var root = new GameObject("TskAnalyzerCanvas");
            UnityEngine.Object.DontDestroyOnLoad(root);
            root.hideFlags = HideFlags.HideAndDontSave;

            _canvas = root.AddComponent<Canvas>();
            _canvas.renderMode = RenderMode.ScreenSpaceOverlay;
            _canvas.sortingOrder = 30000;

            var scaler = root.AddComponent<CanvasScaler>();
            scaler.uiScaleMode = CanvasScaler.ScaleMode.ConstantPixelSize;

            // Complete click-through so bottom command area and left ACT track stay clickable!
            _canvasGroup = root.AddComponent<CanvasGroup>();
            _canvasGroup.blocksRaycasts = false;
            _canvasGroup.interactable = false;
            _canvasGroup.alpha = 1f;

            var panelGo = new GameObject("TskAnalyzerPanel");
            panelGo.transform.SetParent(root.transform, false);
            _bg = panelGo.AddComponent<Image>();
            _bg.sprite = GetWhiteSprite();
            float alpha = Plugin.CfgPanelOpacity != null ? Mathf.Clamp(Plugin.CfgPanelOpacity.Value, 0.2f, 0.95f) : 0.78f;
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
            _contentRt.anchorMax = new Vector2(0f, 1f);
            _contentRt.pivot = new Vector2(0f, 1f);
            _contentRt.anchoredPosition = new Vector2(Pad, -Pad);

            _lastVersion = -1;
            Output.RuntimeLog.Write("[UI] uGUI canvas created OK");
            Plugin.LogSource?.LogInfo("[TskAnalyzer][UI] uGUI canvas created OK");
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

        if (f5 && !_prevF5) { View = HudViewMode.Timeline; Visible = true; _scrollRow = 0; }
        if (f6 && !_prevF6) { View = HudViewMode.Damage; Visible = true; _scrollRow = 0; }
        if (f7 && !_prevF7) { View = HudViewMode.Buffs; Visible = true; _scrollRow = 0; }
        if (f8 && !_prevF8) { View = HudViewMode.Summary; Visible = true; _scrollRow = 0; }
        if (f9 && !_prevF9) { Visible = !Visible; }
        if (f10 && !_prevF10) { ShowEnemies = !ShowEnemies; }
        if (pgUp && !_prevPgUp)
        {
            int next = Math.Max(0, _scrollRow - 4);
            if (next != _scrollRow) { _scrollRow = next; _scrollDirty = true; }
        }
        if (pgDn && !_prevPgDn)
        {
            int next = Math.Min(_maxScrollRow, _scrollRow + 4);
            if (next != _scrollRow) { _scrollRow = next; _scrollDirty = true; }
        }

        try
        {
            float wheel = Input.mouseScrollDelta.y;
            if (Visible && _maxScrollRow > 0 && Math.Abs(wheel) > 0.05f)
            {
                var mp = Input.mousePosition;
                if (HudFormatPolicy.IsPointInsideTopRightPanel(mp.x, mp.y, Screen.width, Screen.height, _panelWidth, _panelHeight, 12f))
                {
                    int delta = wheel > 0f ? -3 : 3;
                    int next = Math.Max(0, Math.Min(_maxScrollRow, _scrollRow + delta));
                    if (next != _scrollRow)
                    {
                        _scrollRow = next;
                        _scrollDirty = true;
                    }
                }
            }
        }
        catch { }

        _prevF5 = f5; _prevF6 = f6; _prevF7 = f7; _prevF8 = f8;
        _prevF9 = f9; _prevF10 = f10; _prevPgUp = pgUp; _prevPgDn = pgDn;
    }

    public static void Tick()
    {
        PollHotkeysOnly();

        // Canvas survival self-check (Wave transitions / returning to home screen)
        if (!EnsureCreated()) return;

        // Hold Shift instant-hide (always immediate, never throttled)
        bool shiftHide = (Plugin.CfgShiftInstantHide == null || Plugin.CfgShiftInstantHide.Value) && KeyDown(0x10);
        bool effectiveVisible = Visible && !shiftHide;
        if (!GameRef.IsNull(_canvasGroup))
        {
            _canvasGroup.alpha = effectiveVisible ? 1f : 0f;
        }
        if (!effectiveVisible) return;

        int ver = Plugin.SessionStore.Version;
        float now = Time.unscaledTime;
        bool screenChanged = Screen.width != _lastScreenW || Screen.height != _lastScreenH;
        bool forceImmediate = View != _lastView || ShowEnemies != _lastShowEnemies || screenChanged || _scrollDirty;
        bool versionChanged = ver != _lastVersion;

        if (!forceImmediate)
        {
            if (!versionChanged) return;
            if (now - _lastRefresh < MinRenderIntervalSec) return;
        }

        _lastVersion = ver;
        _lastView = View;
        _lastShowEnemies = ShowEnemies;
        _lastScreenW = Screen.width;
        _lastScreenH = Screen.height;
        _lastRefresh = now;
        _scrollDirty = false;

        RenderCurrentRows();
    }

    private static void RenderCurrentRows()
    {
        var (bref, stage, inBattle, snap, stats, recent, summary, degraded) = Plugin.SessionStore.GetUiSnapshot();
        string advisorHint = Plugin.SessionStore.LiveAdvisorHint;
        var rawRows = HudFormatPolicy.BuildRows(View, bref, stage, inBattle, ShowEnemies, snap, stats, recent, summary, degraded, advisorHint);

        // 1. Dynamic background width: expands with text up to ~72% of screen width (e.g. 920px on 1280x720)
        float maxPanelW = Math.Max(MinPanelWidth, Math.Min(Screen.width - 24f, Math.Max(680f, Screen.width * 0.72f)));
        float estimatedW = HudFormatPolicy.ComputePanelWidthPx(rawRows, MinPanelWidth, maxPanelW, PxPerCol, Pad);
        int maxCols = Math.Max(30, (int)Math.Floor((estimatedW - Pad * 2f - 8f) / PxPerCol));

        // 2. Wrap any lines that still exceed maxPanelW so no Buff text is ever clipped off-screen
        var rows = HudFormatPolicy.WrapRows(rawRows, maxCols);

        float maxPanelH = Math.Max(220f, Screen.height * 0.86f);
        float maxContentH = maxPanelH - Pad * 2f;

        // Compute conservative visible row capacity and strictly clamp _scrollRow so content
        // never scrolls away when everything fits on screen (and never leaves a 1-row stub).
        int estVisibleRows = Math.Max(1, (int)Math.Floor(maxContentH / BaseRowHeight) - 1);
        _maxScrollRow = Math.Max(0, rows.Count - estVisibleRows);
        _scrollRow = HudFormatPolicy.ClampScrollRow(_scrollRow, rows.Count, estVisibleRows);

        // Always keep panel frame strictly pinned to top-right screen bounds
        _panelRt.anchorMin = new Vector2(1f, 1f);
        _panelRt.anchorMax = new Vector2(1f, 1f);
        _panelRt.pivot = new Vector2(1f, 1f);
        _panelRt.anchoredPosition = new Vector2(-12f, -12f);

        // Reserve 1 footer row if scrolled or if rows overflow screen height
        EnsurePool(Math.Min(MaxPoolRows, rows.Count + 2));
        Font font = GetFont();

        float textBoxW = estimatedW - Pad * 2f;
        bool widthChanged = Math.Abs(textBoxW - _cachedTextBoxW) > 1f;
        _cachedTextBoxW = textBoxW;
        float actualMaxTextW = 0f;
        float y = 0f;
        int rendered = 0;
        int firstIdx = _scrollRow;

        // First pass: measure & place visible rows with per-row text/width caching to eliminate redundant preferredHeight queries
        int poolIdx = 0;
        bool truncatedBottom = false;
        for (int rIdx = firstIdx; rIdx < rows.Count && poolIdx < _rowTexts.Count; rIdx++)
        {
            var txt = _rowTexts[poolIdx];
            var rt = _rowRts[poolIdx];
            if (GameRef.IsNull(txt) || GameRef.IsNull(rt)) break;

            var row = rows[rIdx];
            bool fontChanged = false;
            if (!GameRef.IsNull(font) && !GameRef.Same(txt.font, font))
            {
                txt.font = font;
                try { txt.material = font.material; } catch { }
                fontChanged = true;
            }

            bool textChanged = _cachedRowText[poolIdx] != row.Text;
            bool toneChanged = _cachedRowTone[poolIdx] != row.Tone;
            if (textChanged)
            {
                txt.text = row.Text;
                _cachedRowText[poolIdx] = row.Text;
            }
            if (toneChanged)
            {
                txt.color = ToneToColor(row.Tone);
                _cachedRowTone[poolIdx] = row.Tone;
            }

            float prefH = _cachedRowHeight[poolIdx];
            float prefW = _cachedRowPrefW[poolIdx];
            if (textChanged || widthChanged || fontChanged || prefH <= 0f)
            {
                // Set box width before querying preferredHeight so Unity calculates exact wrapped height
                rt.anchorMin = new Vector2(0f, 1f);
                rt.anchorMax = new Vector2(0f, 1f);
                rt.pivot = new Vector2(0f, 1f);
                rt.sizeDelta = new Vector2(textBoxW, BaseRowHeight);

                prefH = BaseRowHeight;
                prefW = 0f;
                try
                {
                    prefW = txt.preferredWidth;
                    prefH = Math.Max(BaseRowHeight, (float)Math.Ceiling(txt.preferredHeight) + 2f);
                }
                catch { }
                _cachedRowHeight[poolIdx] = prefH;
                _cachedRowPrefW[poolIdx] = prefW;
            }

            // Leave room for scroll hint row if more rows follow
            bool hasMoreAfter = rIdx + 1 < rows.Count;
            float limitH = hasMoreAfter ? (maxContentH - BaseRowHeight) : maxContentH;
            if (rendered > 0 && y + prefH > limitH)
            {
                truncatedBottom = true;
                break;
            }

            if (!txt.gameObject.activeSelf) txt.gameObject.SetActive(true);
            rt.anchoredPosition = new Vector2(0f, -y);
            rt.sizeDelta = new Vector2(textBoxW, prefH);

            if (prefW > actualMaxTextW) actualMaxTextW = prefW;
            y += prefH;
            rendered++;
            poolIdx++;
        }

        // Refine _maxScrollRow using true measured visible row count so non-overflowing panels never scroll
        if (firstIdx == 0 && !truncatedBottom)
        {
            _maxScrollRow = 0;
            _scrollRow = 0;
        }
        else if (rendered > 0)
        {
            _maxScrollRow = Math.Max(0, rows.Count - rendered);
            if (_scrollRow > _maxScrollRow) _scrollRow = _maxScrollRow;
        }

        // If scrolled or truncated, render a clear scroll hint line inside the panel
        if ((truncatedBottom || firstIdx > 0) && poolIdx < _rowTexts.Count)
        {
            var txt = _rowTexts[poolIdx];
            var rt = _rowRts[poolIdx];
            if (!GameRef.IsNull(txt) && !GameRef.IsNull(rt))
            {
                if (!txt.gameObject.activeSelf) txt.gameObject.SetActive(true);
                if (!GameRef.IsNull(font) && !GameRef.Same(txt.font, font)) txt.font = font;
                string hint = $"--- 显示第 {firstIdx + 1}-{firstIdx + rendered} 行 / 共 {rows.Count} 行 (滚轮 / PgUp / PgDn 滚动) ---";
                if (_cachedRowText[poolIdx] != hint)
                {
                    txt.text = hint;
                    _cachedRowText[poolIdx] = hint;
                }
                if (_cachedRowTone[poolIdx] != HudRowTone.Dim)
                {
                    txt.color = DimColor;
                    _cachedRowTone[poolIdx] = HudRowTone.Dim;
                }
                _cachedRowHeight[poolIdx] = BaseRowHeight;
                _cachedRowPrefW[poolIdx] = 0f;
                rt.anchorMin = new Vector2(0f, 1f);
                rt.anchorMax = new Vector2(0f, 1f);
                rt.pivot = new Vector2(0f, 1f);
                rt.anchoredPosition = new Vector2(0f, -y);
                rt.sizeDelta = new Vector2(textBoxW, BaseRowHeight);
                y += BaseRowHeight;
                poolIdx++;
            }
        }

        // Deactivate unused pooled rows
        for (int i = poolIdx; i < _rowTexts.Count; i++)
        {
            var txt = _rowTexts[i];
            if (!GameRef.IsNull(txt) && txt.gameObject.activeSelf)
                txt.gameObject.SetActive(false);
        }

        // 3. Final panel background expands to tightly fit BOTH actual rendered text width AND wrapped height!
        float measuredPanelW = Math.Max(MinPanelWidth, Math.Min(maxPanelW, actualMaxTextW + Pad * 2f + 12f));
        _panelWidth = Math.Max(estimatedW, measuredPanelW);
        if (_panelWidth > maxPanelW) _panelWidth = maxPanelW;
        _panelHeight = Math.Min(maxPanelH, Math.Max(BaseRowHeight + Pad * 2f, y + Pad * 2f));

        _panelRt.sizeDelta = new Vector2(_panelWidth, _panelHeight);
        _contentRt.sizeDelta = new Vector2(_panelWidth - Pad * 2f, y);

        // Update row widths if measured panel expanded slightly beyond initial estimate
        if (Math.Abs((_panelWidth - Pad * 2f) - textBoxW) > 2f)
        {
            float finalBoxW = _panelWidth - Pad * 2f;
            for (int i = 0; i < poolIdx; i++)
            {
                var rt = _rowRts[i];
                if (!GameRef.IsNull(rt))
                    rt.sizeDelta = new Vector2(finalBoxW, rt.sizeDelta.y);
            }
        }

        if (!_firstRenderLogged)
        {
            _firstRenderLogged = true;
            string fname = GameRef.IsNull(font) ? "null" : (font.name ?? "dynamic");
            Output.RuntimeLog.Write($"[UI] first render ok rows={rows.Count} panel={_panelWidth:0}x{_panelHeight:0} screen={Screen.width}x{Screen.height} font={fname}");
            Plugin.LogSource?.LogInfo($"[TskAnalyzer][UI] first render ok rows={rows.Count} panel={_panelWidth:0}x{_panelHeight:0} screen={Screen.width}x{Screen.height} font={fname}");
        }
    }

    public static void DrawImGuiFallback()
    {
        bool shiftHide = (Plugin.CfgShiftInstantHide == null || Plugin.CfgShiftInstantHide.Value) && KeyDown(0x10);
        if (!Visible || shiftHide) return;

        var (bref, stage, inBattle, snap, stats, recent, summary, degraded) = Plugin.SessionStore.GetUiSnapshot();
        string advisorHint = Plugin.SessionStore.LiveAdvisorHint;
        var rawRows = HudFormatPolicy.BuildRows(View, bref, stage, inBattle, ShowEnemies, snap, stats, recent, summary, degraded, advisorHint);
        float maxW = Math.Max(MinPanelWidth, Math.Min(Screen.width - 24f, Screen.width * 0.72f));
        float w = HudFormatPolicy.ComputePanelWidthPx(rawRows, MinPanelWidth, maxW, PxPerCol, Pad);
        int maxCols = Math.Max(30, (int)Math.Floor((w - Pad * 2f - 8f) / PxPerCol));
        var rows = HudFormatPolicy.WrapRows(rawRows, maxCols);

        float x = Math.Max(10f, Screen.width - w - 12f);
        float y = 12f;
        float h = Math.Min(Screen.height * 0.86f, rows.Count * BaseRowHeight + Pad * 2f);
        GUI.Box(new Rect(x, y, w, h), "");

        int maxVis = Math.Max(1, (int)((h - Pad * 2f) / BaseRowHeight));
        for (int i = 0; i < Math.Min(rows.Count, maxVis); i++)
        {
            GUI.contentColor = ToneToColor(rows[i].Tone);
            GUI.Label(new Rect(x + Pad, y + Pad + i * BaseRowHeight, w - Pad * 2f, BaseRowHeight + 2f), rows[i].Text);
        }
        GUI.contentColor = Color.white;
    }

    private static void EnsurePool(int n)
    {
        int cap = Math.Min(n, MaxPoolRows);
        while (_rowTexts.Count < cap)
        {
            var rowGo = new GameObject("TskRow");
            rowGo.transform.SetParent(_contentRt, false);
            rowGo.AddComponent<RectTransform>();
            var t = rowGo.AddComponent<Text>();
            t.font = GetFont();
            t.fontSize = 13;
            t.color = Color.white;
            t.alignment = TextAnchor.UpperLeft;
            t.horizontalOverflow = HorizontalWrapMode.Wrap;
            t.verticalOverflow = VerticalWrapMode.Overflow;
            t.raycastTarget = false;
            if (!GameRef.IsNull(t.font))
            {
                try { t.material = t.font.material; } catch { }
            }
            _rowTexts.Add(t);
            _rowRts.Add(t.rectTransform);
            _cachedRowText.Add(null);
            _cachedRowTone.Add((HudRowTone)(-1));
            _cachedRowHeight.Add(0f);
            _cachedRowPrefW.Add(0f);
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
            if (GameRef.IsNull(_font)) _font = Resources.GetBuiltinResource<Font>("Arial.ttf");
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
