"""
Zero-CDN single-file interactive HTML dual-table & dual-track CT replay report generator (WP-2 + WP-5).
Produces a standalone .html document (zero external network requests) with:
  - Main View Tab 1: 「逐 CT 双表对照」
      * Confidence Gate banner (High / Medium / Low) bound to per-tick calibration & unmodeled opcodes
      * First Divergence summary & Minimal Edits Top-3 local optimization cards
      * Stacked (上下双表) vs Side-by-Side (左右并排双表) layout toggle
      * Empty CT fold toggle (compact action beats vs full 0..max_ct timeline)
      * Synchronized First Divergence CT highlight, Table A mistake badges, Table B CT-lock vs random-range badges
      * Click any row/cell to inspect A–I 9-bracket damage breakdown, active buffs remaining CT & EX delta
      * One-click 「复制最优解极简轴」 button with clipboard API + fallback
  - Main View Tab 2: 「双轨时间轴 & 审计详情」
      * Dual-track horizontal CT timeline cards, 4-category mistake attribution, EX overflow & ROI audit, divergences
"""

from __future__ import annotations

import html
import json


_HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>__SAFE_TITLE__</title>
<style>
  :root {
    --bg: #0d1117;
    --panel: #161b22;
    --panel2: #1f2630;
    --border: #30363d;
    --text: #e6edf3;
    --muted: #8b949e;
    --gold: #f2cc60;
    --blue: #58a6ff;
    --green: #3fb950;
    --red: #f85149;
    --orange: #d29922;
    --purple: #bc8cff;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0;
    padding: 18px;
    background: var(--bg);
    color: var(--text);
    font-family: "Microsoft YaHei", "Segoe UI", system-ui, -apple-system, sans-serif;
    line-height: 1.5;
  }
  .wrap { max-width: 1680px; margin: 0 auto; }
  header {
    display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center;
    padding: 14px 18px; background: var(--panel); border: 1px solid var(--border); border-radius: 10px;
    margin-bottom: 14px;
  }
  header h1 { margin: 0; font-size: 19px; color: var(--gold); }
  .meta { font-size: 12px; color: var(--muted); margin-top: 4px; }
  .badge {
    display: inline-block; padding: 3px 9px; border-radius: 999px; font-size: 12px; font-weight: 600;
    border: 1px solid var(--border); background: var(--panel2); margin-left: 6px;
  }
  .badge.ok { color: var(--green); border-color: #238636; }
  .badge.warn { color: var(--orange); border-color: #9e6a03; }
  .badge.err { color: var(--red); border-color: #da3633; }
  .kpi-grid {
    display: grid; grid-template-columns: repeat(auto-fit, minmax(210px, 1fr)); gap: 10px;
    margin-bottom: 14px;
  }
  .kpi {
    background: var(--panel); border: 1px solid var(--border); border-radius: 8px; padding: 11px 14px;
  }
  .kpi .label { font-size: 12px; color: var(--muted); }
  .kpi .val { font-size: 18px; font-weight: 700; margin-top: 3px; }
  .kpi .sub { font-size: 12px; margin-top: 2px; color: var(--muted); }
  .pos { color: var(--green); }
  .neg { color: var(--red); }

  /* Tabs */
  .tabs {
    display: flex; gap: 8px; margin-bottom: 14px; border-bottom: 1px solid var(--border); padding-bottom: 8px;
  }
  .tab-btn {
    cursor: pointer; background: var(--panel); color: var(--muted); border: 1px solid var(--border);
    border-radius: 8px; padding: 8px 16px; font-size: 14px; font-weight: 600;
    transition: all 0.15s;
  }
  .tab-btn:hover { color: var(--text); border-color: var(--blue); }
  .tab-btn.active {
    background: rgba(88, 166, 255, 0.16); color: var(--gold); border-color: var(--blue);
  }
  .tab-pane { display: none; }
  .tab-pane.active { display: block; }

  section {
    background: var(--panel); border: 1px solid var(--border); border-radius: 10px;
    padding: 15px 17px; margin-bottom: 14px;
  }
  section h2 { margin: 0 0 10px 0; font-size: 15px; color: var(--gold); }
  .gate-banner {
    border-radius: 10px; padding: 11px 15px; margin-bottom: 14px; font-size: 13px; border: 1px solid var(--border);
  }
  .gate-banner.high { background: rgba(63, 185, 80, 0.12); border-color: #238636; }
  .gate-banner.medium { background: rgba(210, 153, 34, 0.14); border-color: #9e6a03; }
  .gate-banner.low { background: rgba(248, 81, 73, 0.14); border-color: #da3633; }
  .gate-banner .gate-title { font-weight: 700; margin-bottom: 3px; }
  .gate-banner.high .gate-title { color: var(--green); }
  .gate-banner.medium .gate-title { color: var(--gold); }
  .gate-banner.low .gate-title { color: var(--red); }

  .alert-banner {
    background: rgba(210, 153, 34, 0.14); border: 1px solid var(--orange); border-radius: 10px;
    padding: 12px 16px; margin-bottom: 14px;
  }
  .alert-banner h3 { margin: 0 0 6px 0; font-size: 14px; color: var(--gold); }
  .alert-banner p { margin: 0 0 8px 0; font-size: 12px; color: var(--text); }

  /* Minimal edits & first divergence */
  .summary-grid {
    display: grid; grid-template-columns: 1fr 1.6fr; gap: 12px; margin-bottom: 14px;
  }
  @media (max-width: 980px) { .summary-grid { grid-template-columns: 1fr; } }
  .card-box {
    background: #0a0e14; border: 1px solid var(--border); border-radius: 8px; padding: 12px 14px;
  }
  .card-box h3 { margin: 0 0 8px 0; font-size: 14px; color: var(--blue); }
  .edit-item {
    display: flex; justify-content: space-between; align-items: center; gap: 8px;
    padding: 6px 8px; border-radius: 6px; background: var(--panel); border: 1px solid var(--border);
    margin-bottom: 6px; font-size: 12px;
  }
  .edit-item:last-child { margin-bottom: 0; }

  /* Toolbar */
  .toolbar {
    display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 10px;
    margin-bottom: 12px; padding: 10px 12px; background: #0a0e14;
    border: 1px solid var(--border); border-radius: 8px; font-size: 13px;
  }
  .toolbar-group { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
  .btn {
    cursor: pointer; background: var(--panel2); color: var(--text); border: 1px solid var(--border);
    border-radius: 6px; padding: 6px 12px; font-size: 12px; font-weight: 600;
  }
  .btn:hover { border-color: var(--blue); color: var(--gold); }
  .btn.active { background: rgba(88,166,255,0.2); border-color: var(--blue); color: var(--gold); }
  .btn.primary { background: #238636; border-color: #2ea043; color: #fff; }
  .btn.primary:hover { background: #2ea043; color: #fff; }
  label.toggle-lbl { display: inline-flex; align-items: center; gap: 6px; cursor: pointer; font-size: 12px; color: var(--text); }

  /* Dual CT Table Grid */
  .dual-tables { display: grid; grid-template-columns: 1fr; gap: 14px; }
  .dual-tables.side-by-side { grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); align-items: stretch; }
  @media (max-width: 1180px) { .dual-tables.side-by-side { grid-template-columns: 1fr; } }
  .ct-panel {
    background: #0a0e14; border: 1px solid var(--border); border-radius: 8px; padding: 10px 12px;
    display: flex; flex-direction: column; height: 100%; min-width: 0;
  }
  .ct-tbl-scroll { flex: 1 1 auto; overflow-x: auto; scrollbar-gutter: stable; }
  .ct-panel-hdr {
    display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 6px;
    margin-bottom: 8px; flex: 0 0 auto;
  }
  .ct-panel-hdr h3 { margin: 0; font-size: 14px; }
  .ct-panel-hdr.act h3 { color: var(--blue); }
  .ct-panel-hdr.opt h3 { color: var(--green); }
  .ct-sub { font-size: 12px; color: var(--muted); }

  table.ct-tbl { width: 100%; border-collapse: collapse; font-size: 12px; }
  table.ct-tbl th, table.ct-tbl td {
    padding: 6px 7px; border-bottom: 1px solid #21262d; text-align: left; vertical-align: middle;
  }
  table.ct-tbl th {
    color: var(--muted); font-weight: 600; background: var(--panel2); position: sticky; top: 0; white-space: nowrap;
  }
  table.ct-tbl td.num, table.ct-tbl th.num { text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap; }
  table.ct-tbl tbody tr.beat-row { cursor: pointer; transition: background 0.12s; }
  table.ct-tbl tbody tr.beat-row:hover { background: rgba(88, 166, 255, 0.09); }
  table.ct-tbl tbody tr.beat-row.selected-row { background: rgba(242, 204, 96, 0.15); outline: 1px solid var(--gold); }
  table.ct-tbl tbody tr.beat-row.first-div-row {
    background: rgba(210, 153, 34, 0.18); box-shadow: inset 3px 0 0 var(--gold);
  }
  table.ct-tbl tbody tr.beat-row.ai-adj-row {
    background: rgba(188, 140, 255, 0.12); box-shadow: inset 3px 0 0 var(--purple);
  }
  table.ct-tbl tbody tr.pad-row td {
    border-bottom: 1px dashed #1b2028; color: #30363d; text-align: center; font-size: 11px; padding: 0 7px;
  }
  .ai-plan-banner {
    background: rgba(188, 140, 255, 0.10); border: 1px solid rgba(188, 140, 255, 0.55); border-radius: 10px;
    padding: 12px 15px; margin-bottom: 14px; font-size: 13px;
  }
  .ai-plan-banner h3 { margin: 0 0 6px 0; font-size: 14px; color: var(--purple); }
  .ai-tag {
    display: inline-block; padding: 1px 5px; border-radius: 4px; font-size: 10px; font-weight: 700;
    background: rgba(188, 140, 255, 0.22); color: var(--purple); margin-left: 3px;
  }
  table.ct-tbl tbody tr.wave-sep td {
    background: #161b22; color: var(--gold); font-weight: 700; text-align: center; padding: 5px;
  }
  table.ct-tbl tbody tr.empty-ct-row td {
    color: #484f58; font-size: 11px; padding: 2px 7px; border-bottom: 1px dashed #1b2028;
  }
  .cell-act { font-weight: 600; color: var(--text); white-space: nowrap; }
  .cell-ldr { color: var(--gold); font-weight: 700; }
  .cell-idle { color: var(--muted); font-size: 11px; white-space: nowrap; }
  .cell-stun { color: var(--red); font-size: 11px; font-weight: 600; }
  .ret-lock {
    display: inline-block; padding: 0 4px; border-radius: 4px; font-size: 10px;
    background: rgba(63, 185, 80, 0.16); color: var(--green); border: 1px solid rgba(63,185,80,0.4);
  }
  .ret-rng {
    display: inline-block; padding: 0 4px; border-radius: 4px; font-size: 10px;
    background: rgba(210, 153, 34, 0.16); color: var(--orange); border: 1px solid rgba(210,153,34,0.4);
  }
  .div-tag {
    display: inline-block; padding: 1px 5px; border-radius: 4px; font-size: 10px; font-weight: 700;
    background: rgba(242, 204, 96, 0.25); color: var(--gold); margin-left: 3px;
  }
  .stag {
    display: inline-block; padding: 1px 5px; border-radius: 4px; font-size: 10px; font-weight: 700; margin-left: 2px;
  }
  .stag.stun { background: rgba(188, 140, 255, 0.2); color: var(--purple); }
  .stag.loop { background: rgba(63, 185, 80, 0.2); color: var(--green); }
  .stag.ovf { background: rgba(248, 81, 73, 0.2); color: var(--red); }
  .ex2-enter {
    display: inline-block; padding: 0 5px; border-radius: 4px; font-size: 10px; font-weight: 700;
    background: rgba(188, 140, 255, 0.24); color: #e2c5ff; border: 1px solid rgba(188, 140, 255, 0.65);
    margin-left: 3px; vertical-align: middle;
  }
  .ex2-ready {
    display: inline-block; padding: 0 4px; border-radius: 4px; font-size: 10px; font-weight: 600;
    background: rgba(242, 204, 96, 0.14); color: var(--gold); border: 1px solid rgba(242, 204, 96, 0.45);
    margin-left: 3px; vertical-align: middle;
  }
  .ex2-unspent {
    display: inline-block; padding: 1px 6px; border-radius: 4px; font-size: 11px; font-weight: 700;
    background: rgba(210, 153, 34, 0.2); color: var(--orange); border: 1px solid rgba(210, 153, 34, 0.5);
  }
  .ex2-card {
    background: #0a0e14; border: 1px solid rgba(188, 140, 255, 0.4); border-radius: 8px;
    padding: 12px 14px; margin-bottom: 14px;
  }
  .ex2-card h3 { margin: 0 0 6px 0; font-size: 14px; color: var(--purple); }
  .ex2-card .ex2-sub { font-size: 12px; color: var(--muted); margin-bottom: 8px; }
  .mtag {
    display: inline-block; margin-top: 2px; padding: 1px 5px; border-radius: 4px;
    font-size: 10px; font-weight: 700; background: rgba(248,81,73,0.2); color: var(--red);
  }
  .compact-pre {
    display: none; margin-top: 10px; padding: 10px 12px; background: #0a0e14; border: 1px solid var(--border);
    border-radius: 8px; font-family: Consolas, "Courier New", monospace; font-size: 12px;
    color: var(--text); white-space: pre-wrap; max-height: 260px; overflow-y: auto;
  }

  /* Legacy timeline & inspector */
  .track-label { font-size: 13px; font-weight: 600; margin: 10px 0 6px; color: var(--blue); }
  .track-label.opt { color: var(--green); }
  .track {
    display: flex; gap: 8px; overflow-x: auto; padding: 8px 4px 12px;
    border: 1px solid var(--border); border-radius: 8px; background: #0a0e14;
  }
  .node {
    flex: 0 0 auto; min-width: 158px; max-width: 210px; cursor: pointer;
    background: var(--panel2); border: 1px solid var(--border); border-radius: 7px;
    padding: 8px 10px; transition: border-color 0.15s, transform 0.12s;
  }
  .node:hover { border-color: var(--blue); transform: translateY(-2px); }
  .node.selected { border-color: var(--gold); box-shadow: 0 0 0 2px rgba(242,204,96,0.25); }
  .node.diverged { border-color: var(--orange); }
  .node.has-mistake { border-color: var(--red); }
  .node .top { display: flex; justify-content: space-between; font-size: 12px; color: var(--muted); }
  .node .ct { font-weight: 700; color: var(--gold); }
  .node .act { font-size: 12px; font-weight: 600; margin: 4px 0; word-break: break-word; }
  .node .stats { font-size: 11px; color: var(--muted); }
  .inspector {
    background: #0a0e14; border: 1px solid var(--border); border-radius: 8px; padding: 13px;
    margin-top: 12px;
  }
  table.std { width: 100%; border-collapse: collapse; font-size: 13px; }
  table.std th, table.std td { padding: 7px 10px; border-bottom: 1px solid var(--border); text-align: left; }
  table.std th { color: var(--muted); font-weight: 600; background: var(--panel2); }
  table.std td.num, table.std th.num { text-align: right; font-variant-numeric: tabular-nums; }
  .pill {
    display: inline-block; padding: 2px 7px; border-radius: 4px; font-size: 11px; margin: 2px 4px 2px 0;
    background: var(--panel2); border: 1px solid var(--border); color: var(--purple);
  }
  .empty { color: var(--muted); font-size: 13px; padding: 6px 0; }
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div>
      <h1 id="hdr-title">__SAFE_TITLE__</h1>
      <div class="meta" id="hdr-meta"></div>
    </div>
    <div id="hdr-badges"></div>
  </header>

  <div id="confidence-gate-box"></div>
  <div id="unmodeled-banner"></div>
  <div class="kpi-grid" id="kpi-grid"></div>

  <div class="tabs">
    <button class="tab-btn active" data-tab="pane-ct-tables">逐 CT 双表对照（表 A 实战 vs 表 B 最优）</button>
    <button class="tab-btn" data-tab="pane-timeline">双轨时间轴 &amp; 失误/EX 审计详情</button>
  </div>

  <!-- TAB 1: WP-5 Dual Per-CT Tables -->
  <div class="tab-pane active" id="pane-ct-tables">
    <div id="ai-plan-box"></div>
    <div class="summary-grid" id="ct-summary-grid"></div>
    <div id="ex2plus-timeline-box"></div>

    <section>
      <div class="toolbar">
        <div class="toolbar-group">
          <span style="color:var(--muted);font-weight:600;">布局：</span>
          <button class="btn active" id="btn-layout-stack">上下双表</button>
          <button class="btn" id="btn-layout-side">左右并排双表</button>
          <label class="toggle-lbl" style="margin-left:8px;">
            <input type="checkbox" id="chk-expand-empty" />
            展开空 CT (0..max_ct)
          </label>
        </div>
        <div class="toolbar-group">
          <button class="btn" id="btn-toggle-compact">展开/隐藏极简手抄轴</button>
          <button class="btn primary" id="btn-copy-compact">📋 复制最优解极简轴</button>
        </div>
      </div>

      <pre class="compact-pre" id="compact-opt-pre"></pre>

      <div class="dual-tables" id="dual-tables-wrap">
        <div class="ct-panel" id="panel-actual">
          <div class="ct-panel-hdr act" id="hdr-actual">
            <h3>表 A：我方 5 角色逐 CT 实战操作表（Actual）</h3>
            <div class="ct-sub" id="tbl-actual-sub"></div>
          </div>
          <div class="ct-tbl-scroll" id="tbl-actual-box"></div>
        </div>
        <div class="ct-panel" id="panel-optimal">
          <div class="ct-panel-hdr opt" id="hdr-optimal">
            <h3 id="tbl-optimal-title">表 B：我方 5 角色逐 CT 最优建议表（Optimal）</h3>
            <div class="ct-sub" id="tbl-optimal-sub"></div>
          </div>
          <div class="ct-tbl-scroll" id="tbl-optimal-box"></div>
        </div>
      </div>

      <div class="inspector" id="ct-inspector">
        <div class="empty">点击表 A 或表 B 中的任意 CT 行，展开查看该拍 A–I 九乘区拆解、当时活跃 Buff 剩余 CT 与 EX 变化。</div>
      </div>
    </section>
  </div>

  <!-- TAB 2: Dual-Track Timeline & Audits -->
  <div class="tab-pane" id="pane-timeline">
    <section>
      <h2>1. 双轨 CT 时间轴对比（点击任意节点查看 A–I 九乘区、Buff 剩余 CT 与 EX 变化）</h2>
      <div class="track-label">上轨：实战操作轴 (Actual Play)</div>
      <div class="track" id="track-actual"></div>
      <div class="track-label opt">下轨：Beam Search 最优解操作轴 (Optimal)</div>
      <div class="track" id="track-optimal"></div>
      <div class="inspector" id="node-inspector">
        <div class="empty">点击上方任意行动节点，展开查看该节点 A–I 九乘区拆解、当时活跃 Buff 剩余 CT 与 EX 槽变化。</div>
      </div>
    </section>

    <section>
      <h2>2. 4 类高频失误自动归因与总力战分差量化</h2>
      <div id="mistakes-box"></div>
    </section>

    <section>
      <h2>3. EX 溢出与每发 EX 边际收益审计（低收益 EX 替换建议）</h2>
      <div id="ex-audit-box"></div>
    </section>

    <section>
      <h2>4. 关键分歧点对照表</h2>
      <div id="diffs-box"></div>
    </section>
  </div>
</div>

<script id="report-data" type="application/json">__EMBEDDED_JSON__</script>
<script>
(function() {
  const data = JSON.parse(document.getElementById("report-data").textContent);
  const act = data.actual_replay || {};
  const opt = data.optimal_strategy || {};
  const rec = data.reconcile || {};
  const cal = data.calibration || {};
  const ctTables = data.ct_tables || {};
  const mistakes = data.mistakes || [];
  const diffs = data.divergences || [];

  const fmt = (n) => Number(n || 0).toLocaleString("en-US");
  const fmtShort = (n) => {
    const v = Number(n || 0);
    const av = Math.abs(v);
    if (av >= 1e12) return (v / 1e12).toFixed(2) + "T";
    if (av >= 1e9) return (v / 1e9).toFixed(2) + "B";
    if (av >= 1e6) return (v / 1e6).toFixed(2) + "M";
    if (av >= 1e3) return (v / 1e3).toFixed(1) + "K";
    return String(v);
  };
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;","\\"":"&quot;"}[c]));

  // Header metadata & badges
  const wi = [];
  if (data.mode === "safe") wi.push("mode=safe");
  if (data.pin_until_ct > 0) wi.push("pin<=" + data.pin_until_ct + "CT");
  if (data.force_min_ct) wi.push("force-min-ct");
  const wiTxt = wi.length ? " | What-If: " + wi.join(", ") : "";
  document.getElementById("hdr-meta").textContent =
    `目标: ${data.objective}${wiTxt} | Beam=${opt.beam_width || 0} | 搜索节点=${opt.explored_nodes || 0} (TT剪枝=${opt.tt_pruned || 0}) | C#/Py公式漂移=${((rec.max_cs_py_drift||0)*100).toFixed(4)}% | HP残差=${rec.cs_residual_hp||0}`;

  const calOk = cal.l1_gate_pass;
  const unmodeled = cal.unmodeled_effects || [];
  document.getElementById("hdr-badges").innerHTML =
    `<span class="badge ${calOk ? 'ok' : 'warn'}">校准 ${esc(cal.tier || 'L1')} · 误差 ${((cal.total_dmg_rel_err||0)*100).toFixed(2)}%</span>` +
    `<span class="badge ${(cal.ct_mismatch_count||0)===0 ? 'ok' : 'warn'}">CT偏差 ${cal.ct_mismatch_count||0}</span>` +
    `<span class="badge ${unmodeled.length===0 ? 'ok' : 'warn'}">未知词条 ${unmodeled.length}</span>` +
    `<span class="badge ${mistakes.length===0 ? 'ok' : 'err'}">检出失误 ${mistakes.length}</span>`;

  // Confidence Gate Banner
  const gate = ctTables.confidence_gate || null;
  if (gate) {
    const lvl = gate.level || "medium";
    document.getElementById("confidence-gate-box").innerHTML =
      `<div class="gate-banner ${esc(lvl)}"><div class="gate-title">${esc(gate.badge)}</div><div>${esc(gate.message)}</div></div>`;
  }

  // Unmodeled banner
  const uBanner = document.getElementById("unmodeled-banner");
  if (unmodeled.length) {
    uBanner.innerHTML = `<div class="alert-banner">` +
      `<h3>⚠ 检出 ${unmodeled.length} 条未知技能词条（Server-SSOT 显式报警）</h3>` +
      `<p>以下 <code>effect_type</code> 尚未在 <code>skill_interpreter.py</code> 建模，请补充解析规则或写入 <code>skills/overrides.json</code>：</p>` +
      `<table class="std"><thead><tr><th>角色</th><th class="num">Skill ID</th><th>技能名</th><th class="num">未知 effect_type</th><th class="num">v1</th><th class="num">target</th></tr></thead><tbody>` +
      unmodeled.map(u => `<tr><td>${esc(u.unit)}</td><td class="num">${u.skill_id}</td><td>${esc(u.skill)}</td><td class="num"><code>${u.effect_type}</code></td><td class="num">${u.v1}</td><td class="num">${u.target}</td></tr>`).join("") +
      `</tbody></table></div>`;
  }

  // KPI Grid
  const scoreGain = Number(opt.score_gain || 0);
  const dmgGain = Number(opt.damage_gain || 0);
  const rob = opt.robustness || ctTables.robustness || null;
  const kpis = [
    ["总伤害 (实战 → 最优)", `${fmtShort(act.total_damage)} → ${fmtShort(opt.total_damage)}`, `${dmgGain >= 0 ? '+' : ''}${fmt(dmgGain)}`, dmgGain >= 0 ? "pos" : "neg"],
    ["最大单回合伤害", `${fmtShort(act.max_turn_damage)} → ${fmtShort(opt.max_turn_damage)}`, `差值 ${fmt((opt.max_turn_damage||0)-(act.max_turn_damage||0))}`, ""],
    ["Overkill 伤害", `${fmtShort(act.overkill)} → ${fmtShort(opt.overkill)}`, `最大 RUSH: ${act.max_rush||0} → ${opt.max_rush||0}`, ""],
    ["总力战估算分差", `${fmt(Math.round(act.total_war_score||0))} → ${fmt(Math.round(opt.total_war_score||0))}`, `${scoreGain >= 0 ? '+' : ''}${scoreGain.toFixed(1)} 分`, scoreGain >= 0 ? "pos" : "neg"],
    ["结束 CT / 剩余 CT", `${act.end_ct||0} / ${act.remaining_ct||0} → ${opt.end_ct||0} / ${opt.remaining_ct||0}`, `结果: ${act.result} → ${opt.result}`, ""]
  ];
  if (rob && rob.trials > 0) {
    const riskTxt = rob.highest_risk_ct !== null && rob.highest_risk_ct !== undefined
      ? ` · 高风险: CT ${rob.highest_risk_ct} (${Number(rob.highest_risk_pct||0).toFixed(0)}%)`
      : "";
    kpis.push([
      "推荐轴鲁棒性 / 复现率 (随机baseCT)",
      `${Number(rob.pass_rate_pct||0).toFixed(1)}% (${rob.passed_trials||0}/${rob.trials})`,
      `P10/P50: ${fmtShort(rob.dmg_p10)} / ${fmtShort(rob.dmg_p50)}${riskTxt}`,
      (rob.pass_rate_pct || 0) >= 70 ? "pos" : "neg"
    ]);
  }
  document.getElementById("kpi-grid").innerHTML = kpis.map(([l,v,s,cls]) =>
    `<div class="kpi"><div class="label">${esc(l)}</div><div class="val">${esc(v)}</div><div class="sub ${cls}">${esc(s)}</div></div>`
  ).join("");

  // Tab switching
  document.querySelectorAll(".tab-btn").forEach(btn => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".tab-btn").forEach(b => b.classList.remove("active"));
      document.querySelectorAll(".tab-pane").forEach(p => p.classList.remove("active"));
      btn.classList.add("active");
      const target = document.getElementById(btn.getAttribute("data-tab"));
      if (target) target.classList.add("active");
    });
  });

  // Shared inspector renderer
  function renderInspectorInto(boxId, trackName, node) {
    const segs = node.segments || [];
    const buffs = node.active_buffs || {};
    let buffHtml = "";
    Object.keys(buffs).forEach(slot => {
      const list = buffs[slot] || [];
      if (list.length) {
        buffHtml += `<div><strong>Slot ${Number(slot)+1}</strong>: ` +
          list.map(b => `<span class="pill">Type${b.type} +${b.val} (${b.rem_ct}CT)</span>`).join("") + `</div>`;
      }
    });
    if (!buffHtml) buffHtml = `<div class="empty">该拍前无活跃临时 Buff</div>`;

    let segHtml = `<div class="empty">该拍未造成直接伤害段（Charge / Wait / 纯辅助）</div>`;
    if (segs.length) {
      segHtml = `<table class="std"><thead><tr><th>段</th><th>攻击者</th><th>类型</th><th class="num">伤害</th><th class="num">RUSH</th><th>晕</th><th class="num">A倍率</th><th class="num">B暴击</th><th class="num">C属性</th><th class="num">D眩晕</th><th class="num">E易伤</th><th class="num">F异名</th><th class="num">G连击</th><th class="num">H加成</th><th class="num">I减伤</th></tr></thead><tbody>` +
        segs.map((sg, i) => {
          const b = sg.brackets || {};
          return `<tr><td>#${i+1}</td><td>${esc(sg.attacker)}</td><td>${esc(sg.hit_kind)}</td><td class="num">${fmt(sg.damage)}</td><td class="num">${sg.rush}</td><td>${sg.stunned ? 'YES' : '-'}</td>` +
            `<td class="num">${b.A||1}</td><td class="num">${b.B||1}</td><td class="num">${b.C||1}</td><td class="num">${b.D||1}</td><td class="num">${b.E||1}</td><td class="num">${b.F||1}</td><td class="num">${b.G||1}</td><td class="num">${b.H||1}</td><td class="num">${b.I||1}</td></tr>`;
        }).join("") + `</tbody></table>`;
    }

    const retStr = Object.entries(node.return_cts || {}).map(([s,c]) => `S${Number(s)+1}→${c}CT`).join(", ") || "-";
    const sisStr = (node.sisters && node.sisters.length) ? ` | Sister: ${node.sisters.join(", ")}` : "";
    const ex2Str = (node.ex2plus_entered_names && node.ex2plus_entered_names.length) ? ` | ★进EX2+: ${node.ex2plus_entered_names.join(", ")}` : "";
    const titleAct = node.action || (node.cells ? node.cells.filter(c=>c.acted).map(c=>(c.is_leader?'[L]':'')+c.unit_name+':'+c.action_kind).join(' + ') : node.kind);
    const exAfter = node.ex_after !== undefined ? node.ex_after : node.ex;
    document.getElementById(boxId).innerHTML = `
      <div style="display:flex;justify-content:space-between;flex-wrap:wrap;gap:8px;margin-bottom:8px;">
        <div><strong>[${esc(trackName)}] Step #${node.step} · CT ${esc(node.ct_label ?? node.ct)} (Wave ${node.wave||1})</strong> — ${esc(titleAct)}</div>
        <div style="font-size:12px;color:var(--muted);">EX: ${node.ex_before ?? '-'} → ${exAfter} ${node.ex_overflow ? '(⚠溢出 '+node.ex_overflow+'!)' : ''} | 落点: ${esc(retStr)}${esc(sisStr)}${esc(ex2Str)}</div>
      </div>
      <div style="margin-bottom:8px;">${buffHtml}</div>
      ${segHtml}
    `;
  }

  // ==================== TAB 1: WP-5 Dual Per-CT Tables ====================
  const unitNames = ctTables.unit_names || [];
  const actualRows = ctTables.actual_rows || [];
  const optimalRows = ctTables.optimal_rows || [];
  const firstDiv = ctTables.first_divergence || null;
  const minEdits = ctTables.minimal_edits || [];
  const maxCt = Number(ctTables.max_ct || 30);
  const planAdj = data.plan_adjustment || null;
  const aiAdjCtSet = new Set((planAdj && planAdj.adjusted_cts) ? planAdj.adjusted_cts : []);
  const aiReasonsByCt = (planAdj && planAdj.reasons_by_ct) ? planAdj.reasons_by_ct : {};

  if (planAdj && planAdj.applied) {
    document.getElementById("tbl-optimal-title").textContent =
      `表 B：我方 5 角色逐 CT 最优建议表（🤖 AI 调优最终版）`;
    const bm = planAdj.beam_baseline || {};
    const ar = planAdj.adjusted_result || {};
    const editsList = (planAdj.edits_applied || []).map(ea =>
      `<div style="font-size:12px;margin-top:3px;"><span class="ai-tag">CT ${ea.ct}</span> ${esc(ea.reason)}</div>`
    ).join("");
    document.getElementById("ai-plan-box").innerHTML =
      `<div class="ai-plan-banner">` +
      `<h3>🤖 AI 分析调优方案：${esc(planAdj.title || 'AI 调优轴')}</h3>` +
      `<div style="margin-bottom:6px;">${esc(planAdj.summary || '')}</div>` +
      `<div style="font-size:12px;color:var(--muted);margin-bottom:6px;">三轨引擎实测对比：实战 <strong>${fmtShort(act.total_damage)}</strong> (峰值 ${fmtShort(act.max_turn_damage)}, ${fmt(Math.round(act.total_war_score||0))}分) → 算法基线 <strong>${fmtShort(bm.total_damage)}</strong> (峰值 ${fmtShort(bm.max_turn_damage)}, ${fmt(Math.round(bm.total_war_score||0))}分) → <strong style="color:var(--green);">AI 调优版 ${fmtShort(ar.total_damage)} (峰值 ${fmtShort(ar.max_turn_damage)}, ${fmt(Math.round(ar.total_war_score||0))}分)</strong></div>` +
      editsList + `</div>`;
  }

  // Summary grid (First Divergence + Minimal Edits Top-3)
  let divHtml = `<div class="card-box"><h3>📍 首个分叉拍 (First Divergence)</h3>`;
  if (firstDiv) {
    divHtml += `<div style="font-size:13px;font-weight:700;color:var(--gold);margin-bottom:6px;">${esc(firstDiv.reason)}</div>` +
      `<div style="font-size:12px;margin-bottom:3px;"><span style="color:var(--blue);">实战 CT ${esc(firstDiv.actual_ct_label)}：</span>${esc(firstDiv.actual_summary)}</div>` +
      `<div style="font-size:12px;"><span style="color:var(--green);">最优 CT ${esc(firstDiv.optimal_ct_label)}：</span>${esc(firstDiv.optimal_summary)}</div>`;
  } else {
    divHtml += `<div class="empty">实战操作轴与最优解逐拍完全一致！</div>`;
  }
  divHtml += `</div>`;

  let editHtml = `<div class="card-box"><h3>🎯 最小改动提分 Top-3（沿实战轴仅改单步）</h3>`;
  if (minEdits.length) {
    editHtml += minEdits.map(ed => {
      const dg = Number(ed.damage_gain || 0);
      const dgCls = dg >= 0 ? "pos" : "neg";
      const dgTxt = `${dg >= 0 ? '+' : ''}${fmtShort(dg)}`;
      const tailHtml = ed.tail_warning
        ? `<div style="margin-top:3px;font-size:11px;color:var(--orange);">⚠ ${esc(ed.tail_warning)}</div>`
        : `<div style="margin-top:2px;font-size:11px;color:var(--green);">✅ 尾部沿用无连带失配</div>`;
      return `<div class="edit-item"><div><strong>#${ed.rank}</strong> <span class="badge warn" style="margin-left:2px;">CT ${ed.ct}</span> ${esc(ed.description)}${tailHtml}</div>` +
        `<div style="white-space:nowrap;"><span class="${dgCls}" style="font-weight:700;">${dgTxt}</span> <span style="color:var(--muted);">(${ed.score_gain >= 0 ? '+' : ''}${Number(ed.score_gain||0).toFixed(1)}分)</span></div></div>`;
    }).join("");
  } else {
    editHtml += `<div class="empty">当前未检出更高收益的单步局部改动。</div>`;
  }
  editHtml += `</div>`;
  document.getElementById("ct-summary-grid").innerHTML = divHtml + editHtml;

  // EX2+ (Awakening / Specific Skill) entry & cast timeline comparison
  const ex2Tl = ctTables.ex2plus_timeline || {};
  const actEx2 = ex2Tl.actual || {};
  const optEx2 = ex2Tl.optimal || {};
  if ((actEx2.total_entries || 0) + (actEx2.total_casts || 0) + (optEx2.total_entries || 0) + (optEx2.total_casts || 0) > 0) {
    const actBySlot = {};
    (actEx2.per_unit || []).forEach(u => { actBySlot[u.slot] = u; });
    const optBySlot = {};
    (optEx2.per_unit || []).forEach(u => { optBySlot[u.slot] = u; });
    const fmtCnt = (u) => {
      const e = (u && u.entries) || 0;
      const c = (u && u.casts) || 0;
      const un = (u && u.unspent) || 0;
      return `${e}进 / ${c}放` + (un > 0 ? ` <span class="ex2-unspent">未放${un}</span>` : "");
    };
    const rowsHtml = unitNames.map((uname, sl) => {
      const au = actBySlot[sl] || {};
      const ou = optBySlot[sl] || {};
      return `<tr>` +
        `<td><strong>${esc(uname)}</strong></td>` +
        `<td>${esc(au.summary || "—")}</td>` +
        `<td class="num">${fmtCnt(au)}</td>` +
        `<td>${esc(ou.summary || "—")}</td>` +
        `<td class="num">${fmtCnt(ou)}</td>` +
        `</tr>`;
    }).join("");
    document.getElementById("ex2plus-timeline-box").innerHTML =
      `<div class="ex2-card">` +
      `<h3>⚡ EX2+（觉醒/特化技）进入与释放周期对照</h3>` +
      `<div class="ex2-sub">实战：共进 <strong>${actEx2.total_entries || 0}</strong> 次 / 释放 <strong>${actEx2.total_casts || 0}</strong> 次（未释放 ${actEx2.total_unspent || 0} 次） · 最优轴：共进 <strong>${optEx2.total_entries || 0}</strong> 次 / 释放 <strong>${optEx2.total_casts || 0}</strong> 次（未释放 ${optEx2.total_unspent || 0} 次）。表格中 <span class="ex2-enter">★进EX2+</span> 表示本拍刚进入觉醒态，<span class="ex2-ready">⚡就绪</span> 表示 EX2+ 待释放（悬停任意单元格可查看觉醒槽进度）。</div>` +
      `<table class="std"><thead><tr><th>角色</th><th>实战 EX2+ 进入→释放</th><th class="num">实战统计</th><th>最优 EX2+ 进入→释放</th><th class="num">最优统计</th></tr></thead><tbody>` +
      rowsHtml + `</tbody></table></div>`;
  }

  // Subtitles for Table A & Table B
  document.getElementById("tbl-actual-sub").textContent =
    `共 ${actualRows.length} 拍 · 实录总伤 ${fmt(ctTables.actual_total_damage || 0)} (与 .jsonl 误差 0)`;
  let optSub = `共 ${optimalRows.length} 拍 · 模拟总伤 ${fmt(ctTables.optimal_total_damage || 0)}`;
  if (rob && rob.trials) {
    optSub += ` · 复现率 ${Number(rob.pass_rate_pct||0).toFixed(1)}% (${rob.passed_trials||0}/${rob.trials})`;
  }
  if (ctTables.optimal_truncated_at_ct !== null && ctTables.optimal_truncated_at_ct !== undefined) {
    optSub += ` · ⚠于 CT ${ctTables.optimal_truncated_at_ct} 截断`;
  }
  document.getElementById("tbl-optimal-sub").textContent = optSub;

  const mistakeByCt = {};
  mistakes.forEach(m => {
    (mistakeByCt[m.ct] = mistakeByCt[m.ct] || []).push(m);
  });

  function renderCellHtml(cell, isOptimalTable) {
    const gaugeTip = (cell.spec_gauge_max && cell.spec_gauge_max > 0)
      ? `觉醒槽 ${cell.spec_gauge || 0}/${cell.spec_gauge_max}` + (cell.is_ex2plus_ready ? " (EX2+就绪)" : "")
      : (cell.is_ex2plus_ready ? "EX2+已就绪" : "");
    const ex2Badge = cell.entered_ex2plus
      ? `<span class="ex2-enter">★进EX2+</span>`
      : ((cell.is_ex2plus_ready && !(cell.acted && cell.is_awakening_skill)) ? `<span class="ex2-ready">⚡就绪</span>` : "");

    if (cell.acted) {
      const ldr = cell.is_leader ? `<span class="cell-ldr">[L]</span> ` : "";
      const bolt = cell.is_awakening_skill ? "⚡" : "";
      let actTxt = cell.action_kind === "WAIT" ? "等Unison"
        : (cell.action_kind === "CHARGE" ? "蓄力"
        : (cell.action_kind === "NORMAL" ? "普攻" : (cell.action_kind + bolt)));
      let retBadge = "";
      if (cell.return_ct && cell.return_ct > 0) {
        if (cell.is_ct_locked) {
          retBadge = ` <span class="ret-lock">→${cell.return_ct}🔒</span>`;
        } else if (cell.return_ct_min && cell.return_ct_max && cell.return_ct_min < cell.return_ct_max) {
          retBadge = ` <span class="ret-rng">→${cell.return_ct_min}~${cell.return_ct_max}</span>`;
        } else {
          retBadge = ` <span class="ret-rng">→${cell.return_ct}</span>`;
        }
      }
      const tipParts = [];
      if (cell.skill_name) tipParts.push(`${cell.skill_name} (伤 ${fmt(cell.unit_damage)})`);
      else if (cell.unit_damage) tipParts.push(`伤 ${fmt(cell.unit_damage)}`);
      if (gaugeTip) tipParts.push(gaugeTip);
      const titleTip = tipParts.length ? ` title="${esc(tipParts.join(' · '))}"` : "";
      return `<span class="cell-act"${titleTip}>${ldr}${esc(actTxt)}${retBadge}${ex2Badge}</span>`;
    }
    const idleTitle = gaugeTip ? ` title="${esc(gaugeTip)}"` : "";
    if (cell.idle_status === "stun") {
      return `<span class="cell-stun"${idleTitle}>眩晕${cell.stun_ct > 0 ? '('+cell.stun_ct+')' : ''}${ex2Badge}</span>`;
    }
    if (cell.idle_status === "dead") {
      return `<span class="cell-stun">阵亡</span>`;
    }
    let idleBase = "—";
    if (cell.idle_status === "charge") {
      idleBase = (cell.idle_ct_pos && cell.idle_ct_pos > 0) ? `蓄力(${cell.idle_ct_pos}CT)` : "蓄力";
    } else if (cell.idle_status === "wait") {
      idleBase = "待机Unison";
    } else if (cell.idle_ct_pos !== null && cell.idle_ct_pos !== undefined) {
      idleBase = `在 ${cell.idle_ct_pos}CT`;
    } else if (cell.display) {
      idleBase = cell.display.replace(/\s*(★进EX2\+|⚡就绪)$/, "") || "—";
    }
    return `<span class="cell-idle"${idleTitle}>${esc(idleBase)}${ex2Badge}</span>`;
  }

  let selectedTr = null;
  function renderCtTable(containerId, rows, trackName, isActual, expandEmpty) {
    const el = document.getElementById(containerId);
    if (!rows.length) {
      el.innerHTML = `<div class="empty">暂无行动数据</div>`;
      return;
    }
    const cols = ["CT", ...unitNames, "Sister", "目标", "EX(前→后)", "RUSH", "当拍伤害"];
    const totalCols = cols.length;
    const thead = `<thead><tr>` + cols.map((c, idx) => `<th class="${idx===0||idx===totalCols-1?'num':''}">${esc(c)}</th>`).join("") + `</tr></thead>`;

    // Build rows with optional empty CT filler (single wave or within wave range)
    const rowEntries = [];
    if (expandEmpty) {
      const byCt = {};
      rows.forEach(r => { (byCt[r.ct] = byCt[r.ct] || []).push(r); });
      const hiCt = Math.max(maxCt, ...rows.map(r => r.ct));
      for (let ct = 0; ct <= hiCt; ct++) {
        if (byCt[ct]) {
          byCt[ct].forEach(r => rowEntries.push({ type: "beat", row: r }));
        } else {
          rowEntries.push({ type: "empty", ct });
        }
      }
    } else {
      rows.forEach(r => rowEntries.push({ type: "beat", row: r }));
    }

    const tbody = document.createElement("tbody");
    let prevWave = null;
    const firstDivCt = firstDiv ? firstDiv.ct : null;

    rowEntries.forEach(entry => {
      if (entry.type === "empty") {
        const tr = document.createElement("tr");
        tr.className = "empty-ct-row";
        tr.innerHTML = `<td class="num">${entry.ct}</td><td colspan="${totalCols - 1}">· 空 CT（走条 / 敌方行动）</td>`;
        tbody.appendChild(tr);
        return;
      }
      const r = entry.row;
      if (prevWave !== null && r.wave !== prevWave) {
        const sep = document.createElement("tr");
        sep.className = "wave-sep";
        sep.innerHTML = `<td colspan="${totalCols}">=== Wave ${r.wave} ===</td>`;
        tbody.appendChild(sep);
      }
      prevWave = r.wave;

      const tr = document.createElement("tr");
      const isFirstDiv = (firstDivCt !== null && r.ct === firstDivCt);
      const isAiAdj = (!isActual && aiAdjCtSet.has(r.ct));
      tr.className = "beat-row" + (isAiAdj ? " ai-adj-row" : (isFirstDiv ? " first-div-row" : ""));
      if (isAiAdj && aiReasonsByCt[String(r.ct)]) {
        tr.title = "AI调优: " + aiReasonsByCt[String(r.ct)].join("；");
      }

      const mList = isActual ? (mistakeByCt[r.ct] || []) : [];
      const mCats = [...new Set(mList.map(m => m.category))];
      const mHtml = mCats.length ? `<br/>` + mCats.map(c => `<span class="mtag">${esc(c)}</span>`).join(" ") : "";
      const aiHtml = isAiAdj ? `<span class="ai-tag">🤖调优</span>` : "";

      const ctCell = `<td class="num"><strong>${esc(r.ct_label)}</strong>${isFirstDiv ? '<span class="div-tag">首分叉</span>' : ''}${aiHtml}${mHtml}</td>`;
      const uCells = unitNames.map((_, idx) => {
        const c = (r.cells && r.cells[idx]) ? r.cells[idx] : { acted: false, display: "—" };
        return `<td>${renderCellHtml(c, !isActual)}</td>`;
      }).join("");
      const sisTxt = (r.sisters && r.sisters.length) ? esc(r.sisters.join(", ")) : "—";
      const exTxt = `${r.ex_before}→${r.ex_after}` + (r.ex_overflow > 0 ? ` <span class="stag ovf">⚠+${r.ex_overflow}</span>` : "");
      const rushTxt = `${r.rush_before}→${r.rush_after}`;
      let dmgTags = "";
      if (r.stun_broken) dmgTags += `<span class="stag stun">★破晕</span>`;
      if (r.pulled_to_1ct) dmgTags += `<span class="stag loop">🔗1CT</span>`;
      const dmgCell = `<td class="num" title="${fmt(r.turn_damage)}"><strong>${fmtShort(r.turn_damage)}</strong>${dmgTags}</td>`;

      tr.innerHTML = ctCell + uCells + `<td>${sisTxt}</td><td>${esc(r.target_label)}</td><td style="white-space:nowrap;">${exTxt}</td><td style="white-space:nowrap;">${rushTxt}</td>` + dmgCell;
      tr.addEventListener("click", () => {
        if (selectedTr) selectedTr.classList.remove("selected-row");
        tr.classList.add("selected-row");
        selectedTr = tr;
        renderInspectorInto("ct-inspector", trackName, r);
      });
      tbody.appendChild(tr);
    });

    const table = document.createElement("table");
    table.className = "ct-tbl";
    table.innerHTML = thead;
    table.appendChild(tbody);
    el.innerHTML = "";
    el.appendChild(table);
  }

  const wrapEl = document.getElementById("dual-tables-wrap");
  const btnStack = document.getElementById("btn-layout-stack");
  const btnSide = document.getElementById("btn-layout-side");

  function syncSideBySideRowHeights() {
    const hdrA = document.getElementById("hdr-actual");
    const hdrB = document.getElementById("hdr-optimal");
    const tblA = document.querySelector("#tbl-actual-box table.ct-tbl");
    const tblB = document.querySelector("#tbl-optimal-box table.ct-tbl");
    if (hdrA) hdrA.style.minHeight = "";
    if (hdrB) hdrB.style.minHeight = "";
    [tblA, tblB].forEach(tbl => {
      if (!tbl) return;
      tbl.querySelectorAll("tr.pad-row").forEach(r => r.remove());
      tbl.querySelectorAll("tr").forEach(r => { r.style.height = ""; });
    });
    if (!tblA || !tblB || !wrapEl.classList.contains("side-by-side")) return;
    const panelA = document.getElementById("panel-actual");
    const panelB = document.getElementById("panel-optimal");
    if (!panelA || !panelB) return;
    // Only sync when panels are actually laid out side-by-side (not wrapped on narrow screens)
    if (Math.abs(panelA.getBoundingClientRect().top - panelB.getBoundingClientRect().top) > 20) return;

    if (hdrA && hdrB) {
      const maxHdr = Math.ceil(Math.max(hdrA.getBoundingClientRect().height, hdrB.getBoundingClientRect().height));
      hdrA.style.minHeight = maxHdr + "px";
      hdrB.style.minHeight = maxHdr + "px";
    }
    const thA = tblA.querySelector("thead tr");
    const thB = tblB.querySelector("thead tr");
    if (thA && thB) {
      const maxTh = Math.ceil(Math.max(thA.getBoundingClientRect().height, thB.getBoundingClientRect().height));
      thA.style.height = maxTh + "px";
      thB.style.height = maxTh + "px";
    }
    const bodyA = tblA.querySelector("tbody");
    const bodyB = tblB.querySelector("tbody");
    if (!bodyA || !bodyB) return;
    const rowsA = Array.from(bodyA.children);
    const rowsB = Array.from(bodyB.children);
    const common = Math.min(rowsA.length, rowsB.length);
    for (let i = 0; i < common; i++) {
      const maxH = Math.ceil(Math.max(rowsA[i].getBoundingClientRect().height, rowsB[i].getBoundingClientRect().height));
      rowsA[i].style.height = maxH + "px";
      rowsB[i].style.height = maxH + "px";
    }
    const colCount = unitNames.length + 6;
    if (rowsA.length < rowsB.length) {
      for (let i = rowsA.length; i < rowsB.length; i++) {
        const h = Math.ceil(rowsB[i].getBoundingClientRect().height);
        const pad = document.createElement("tr");
        pad.className = "pad-row";
        pad.style.height = h + "px";
        pad.innerHTML = `<td colspan="${colCount}">—</td>`;
        bodyA.appendChild(pad);
      }
    } else if (rowsB.length < rowsA.length) {
      for (let i = rowsB.length; i < rowsA.length; i++) {
        const h = Math.ceil(rowsA[i].getBoundingClientRect().height);
        const pad = document.createElement("tr");
        pad.className = "pad-row";
        pad.style.height = h + "px";
        pad.innerHTML = `<td colspan="${colCount}">—</td>`;
        bodyB.appendChild(pad);
      }
    }
  }

  function scheduleSyncHeights() {
    requestAnimationFrame(() => requestAnimationFrame(syncSideBySideRowHeights));
  }

  function redrawBothTables() {
    const expand = document.getElementById("chk-expand-empty").checked;
    renderCtTable("tbl-actual-box", actualRows, "表 A · 实战", true, expand);
    renderCtTable("tbl-optimal-box", optimalRows, planAdj && planAdj.applied ? "表 B · AI调优" : "表 B · 最优", false, expand);
    scheduleSyncHeights();
  }
  redrawBothTables();
  if (actualRows.length) {
    renderInspectorInto("ct-inspector", "表 A · 实战", actualRows[0]);
  }

  // Toolbar interactions
  btnStack.addEventListener("click", () => {
    wrapEl.classList.remove("side-by-side");
    btnStack.classList.add("active");
    btnSide.classList.remove("active");
    scheduleSyncHeights();
  });
  btnSide.addEventListener("click", () => {
    wrapEl.classList.add("side-by-side");
    btnSide.classList.add("active");
    btnStack.classList.remove("active");
    scheduleSyncHeights();
  });
  document.getElementById("chk-expand-empty").addEventListener("change", redrawBothTables);
  window.addEventListener("resize", scheduleSyncHeights);
  document.querySelectorAll(".tab-btn").forEach(b => b.addEventListener("click", scheduleSyncHeights));

  const compactPre = document.getElementById("compact-opt-pre");
  compactPre.textContent = ctTables.compact_optimal_text || "";
  document.getElementById("btn-toggle-compact").addEventListener("click", () => {
    compactPre.style.display = compactPre.style.display === "block" ? "none" : "block";
  });

  const btnCopy = document.getElementById("btn-copy-compact");
  btnCopy.addEventListener("click", () => {
    const txt = ctTables.compact_optimal_text || "";
    const done = () => {
      const old = btnCopy.textContent;
      btnCopy.textContent = "✅ 已复制极简轴！";
      setTimeout(() => { btnCopy.textContent = old; }, 1600);
    };
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(txt).then(done).catch(() => fallbackCopy(txt, done));
    } else {
      fallbackCopy(txt, done);
    }
  });
  function fallbackCopy(txt, cb) {
    const ta = document.createElement("textarea");
    ta.value = txt;
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.select();
    try { document.execCommand("copy"); } catch (_) {}
    document.body.removeChild(ta);
    cb();
  }

  // ==================== TAB 2: Legacy Dual-Track Timeline & Audits ====================
  const divSteps = new Set(diffs.map(d => d.step));
  const mistakeByStep = {};
  mistakes.forEach(m => {
    (mistakeByStep[m.step] = mistakeByStep[m.step] || []).push(m);
  });

  let selectedCard = null;
  function buildTrack(containerId, trackName, timeline, isActual) {
    const el = document.getElementById(containerId);
    if (!timeline || !timeline.length) {
      el.innerHTML = `<div class="empty" style="padding:12px;">暂无行动记录</div>`;
      return;
    }
    timeline.forEach(node => {
      const card = document.createElement("div");
      const ms = isActual ? (mistakeByStep[node.step] || []) : [];
      card.className = "node" + (divSteps.has(node.step) ? " diverged" : "") + (ms.length ? " has-mistake" : "");
      card.innerHTML = `
        <div class="top"><span class="ct">CT ${node.ct}</span><span>#${node.step} · R${node.rush}</span></div>
        <div class="act">${esc(node.action)}</div>
        <div class="stats">伤 ${fmt(node.dmg)} · EX ${node.ex}</div>
        ${ms.map(m => `<span class="mtag">${esc(m.category)}</span>`).join(" ")}
      `;
      card.addEventListener("click", () => {
        if (selectedCard) selectedCard.classList.remove("selected");
        card.classList.add("selected");
        selectedCard = card;
        renderInspectorInto("node-inspector", trackName, node);
      });
      el.appendChild(card);
    });
  }

  buildTrack("track-actual", "实战轴", act.timeline || [], true);
  buildTrack("track-optimal", "最优轴", opt.timeline || [], false);
  if ((act.timeline || []).length) {
    renderInspectorInto("node-inspector", "实战轴", act.timeline[0]);
  }

  const mBox = document.getElementById("mistakes-box");
  if (!mistakes.length) {
    mBox.innerHTML = `<div class="empty">未检出 EX 溢出、爆发前断 Buff、Unison 队长顺序或 1CT 断链失误。</div>`;
  } else {
    mBox.innerHTML = `<table class="std"><thead><tr><th>步 / CT</th><th>失误类型</th><th>归因说明</th><th class="num">伤害损失</th><th class="num">总力战分差</th></tr></thead><tbody>` +
      mistakes.map(m => `<tr><td>#${m.step} / CT ${m.ct}</td><td><span class="mtag">${esc(m.category)}</span></td><td>${esc(m.summary)}</td><td class="num neg">-${fmt(m.damage_loss)}</td><td class="num neg">-${Number(m.score_loss||0).toFixed(1)}</td></tr>`).join("") +
      `</tbody></table>`;
  }

  const exAudit = data.ex_audit || {};
  const exOvf = exAudit.overflow || {};
  const exLow = exAudit.low_roi_findings || [];
  const exRank = exAudit.skill_roi_ranking || [];
  const exBox = document.getElementById("ex-audit-box");
  let exHtml = `<div style="margin-bottom:10px;font-size:13px;">` +
    `EX 溢出统计 (<code>${esc(exOvf.mode || 'none')}</code>): 累计溢出 <strong class="${(exOvf.total_ex_overflow||0)>0?'neg':'pos'}">${fmt(exOvf.total_ex_overflow||0)} EX</strong> ` +
    `(${exOvf.overflow_count||0} 次，约折合 ${Number(exOvf.missed_ex2_equiv||0).toFixed(2)} 发 EX2)</div>`;
  if (exLow.length) {
    exHtml += `<div style="margin-bottom:10px;"><strong>低收益 EX 替换建议</strong><table class="std"><thead><tr><th>CT</th><th>类型</th><th>归因说明</th><th class="num">预估净增伤害</th></tr></thead><tbody>` +
      exLow.slice(0, 12).map(f => `<tr><td>CT ${f.ct}</td><td><span class="mtag">${esc(f.category)}</span></td><td>${esc(f.reason)}</td><td class="num pos">+${fmt(f.est_damage_gain)}</td></tr>`).join("") +
      `</tbody></table></div>`;
  }
  if (exRank.length) {
    exHtml += `<div><strong>每点 EX 边际收益排行（直伤 + 剩余回合 Buff/易伤折现）</strong><table class="std"><thead><tr><th>技能</th><th class="num">次数</th><th class="num">耗EX</th><th class="num">均直伤</th><th class="num">均边际总收益</th><th class="num">每点EX收益</th></tr></thead><tbody>` +
      exRank.slice(0, 15).map(r => `<tr><td>${esc(r.skill)}${r.has_pull ? ' <span class="pill">拉条</span>' : ''}</td><td class="num">${r.casts}</td><td class="num">${r.total_ex}</td><td class="num">${fmt(r.avg_direct_dmg)}</td><td class="num">${fmt(r.avg_marginal_dmg)}</td><td class="num">${fmt(r.marginal_dmg_per_ex)}</td></tr>`).join("") +
      `</tbody></table></div>`;
  }
  exBox.innerHTML = exHtml;

  const dBox = document.getElementById("diffs-box");
  if (!diffs.length) {
    dBox.innerHTML = `<div class="empty">实战操作轴与 Beam Search 最优解完全一致。</div>`;
  } else {
    dBox.innerHTML = `<table class="std"><thead><tr><th>步数</th><th>实战 CT &amp; 操作</th><th class="num">实战伤</th><th>最优 CT &amp; 建议操作</th><th class="num">最优伤</th></tr></thead><tbody>` +
      diffs.slice(0, 30).map(d =>
        `<tr><td>#${d.step}</td><td>${d.actual_ct !== null ? 'CT '+d.actual_ct+': ' : ''}${esc(d.actual_action)}</td><td class="num">${fmt(d.actual_dmg)}</td><td>${d.optimal_ct !== null ? 'CT '+d.optimal_ct+': ' : ''}${esc(d.optimal_action)}</td><td class="num">${fmt(d.optimal_dmg)}</td></tr>`
      ).join("") + `</tbody></table>`;
  }
})();
</script>
</body>
</html>
"""


def render_html_report(report: dict) -> str:
    title = f"TskAnalyzer 复盘报告 — {report.get('battle_ref', 'unknown')} ({report.get('stage_name') or report.get('file', '')})"
    safe_title = html.escape(title)
    # Escape </ to prevent script breakout / XSS
    embedded_json = json.dumps(report, ensure_ascii=False).replace("</", "<\\/")
    return (
        _HTML_TEMPLATE
        .replace("__SAFE_TITLE__", safe_title)
        .replace("__EMBEDDED_JSON__", embedded_json)
    )
