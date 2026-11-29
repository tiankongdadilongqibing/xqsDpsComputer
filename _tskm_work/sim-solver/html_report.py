"""
Zero-CDN single-file interactive HTML dual-track CT replay report generator (WP-2 Task 2.2).
Produces a standalone .html document with:
  - Summary KPI comparison cards (Actual vs Optimal, Total War score delta, Calibration tier/error)
  - Automatic mistake attribution table & jump badges (4 mistake categories)
  - Dual-track CT timeline (Top: Actual Play | Bottom: Beam Search Optimal) highlighting divergences
  - Click-to-expand node inspector showing A-I 9-bracket breakdown, active buffs & remaining CT, EX delta
"""

from __future__ import annotations

import html
import json


def _fmt_num(n: int) -> str:
    return f"{int(n):,}"


def render_html_report(report: dict) -> str:
    title = f"TskAnalyzer 复盘报告 — {report.get('battle_ref', 'unknown')} ({report.get('stage_name') or report.get('file', '')})"
    safe_title = html.escape(title)

    # Embed report JSON safely inside <script type="application/json"> (escape </ to prevent script breakout)
    embedded_json = json.dumps(report, ensure_ascii=False).replace("</", "<\\/")

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>{safe_title}</title>
<style>
  :root {{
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
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    padding: 20px;
    background: var(--bg);
    color: var(--text);
    font-family: "Microsoft YaHei", "Segoe UI", system-ui, -apple-system, sans-serif;
    line-height: 1.5;
  }}
  .wrap {{ max-width: 1360px; margin: 0 auto; }}
  header {{
    display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center;
    padding: 16px 20px; background: var(--panel); border: 1px solid var(--border); border-radius: 10px;
    margin-bottom: 16px;
  }}
  header h1 {{ margin: 0; font-size: 20px; color: var(--gold); }}
  .meta {{ font-size: 13px; color: var(--muted); margin-top: 4px; }}
  .badge {{
    display: inline-block; padding: 3px 9px; border-radius: 999px; font-size: 12px; font-weight: 600;
    border: 1px solid var(--border); background: var(--panel2); margin-left: 6px;
  }}
  .badge.ok {{ color: var(--green); border-color: #238636; }}
  .badge.warn {{ color: var(--orange); border-color: #9e6a03; }}
  .badge.err {{ color: var(--red); border-color: #da3633; }}
  .kpi-grid {{
    display: grid; grid-template-columns: repeat(auto-fit, minmax(210px, 1fr)); gap: 12px;
    margin-bottom: 18px;
  }}
  .kpi {{
    background: var(--panel); border: 1px solid var(--border); border-radius: 8px; padding: 12px 14px;
  }}
  .kpi .label {{ font-size: 12px; color: var(--muted); }}
  .kpi .val {{ font-size: 20px; font-weight: 700; margin-top: 4px; }}
  .kpi .sub {{ font-size: 12px; margin-top: 2px; color: var(--muted); }}
  .pos {{ color: var(--green); }}
  .neg {{ color: var(--red); }}
  section {{
    background: var(--panel); border: 1px solid var(--border); border-radius: 10px;
    padding: 16px 18px; margin-bottom: 16px;
  }}
  section h2 {{ margin: 0 0 12px 0; font-size: 16px; color: var(--gold); }}
  .track-label {{ font-size: 13px; font-weight: 600; margin: 10px 0 6px; color: var(--blue); }}
  .track-label.opt {{ color: var(--green); }}
  .track {{
    display: flex; gap: 8px; overflow-x: auto; padding: 8px 4px 12px;
    border: 1px solid var(--border); border-radius: 8px; background: #0a0e14;
  }}
  .node {{
    flex: 0 0 auto; min-width: 158px; max-width: 210px; cursor: pointer;
    background: var(--panel2); border: 1px solid var(--border); border-radius: 7px;
    padding: 8px 10px; transition: border-color 0.15s, transform 0.12s;
  }}
  .node:hover {{ border-color: var(--blue); transform: translateY(-2px); }}
  .node.selected {{ border-color: var(--gold); box-shadow: 0 0 0 2px rgba(242,204,96,0.25); }}
  .node.diverged {{ border-color: var(--orange); }}
  .node.has-mistake {{ border-color: var(--red); }}
  .node .top {{ display: flex; justify-content: space-between; font-size: 12px; color: var(--muted); }}
  .node .ct {{ font-weight: 700; color: var(--gold); }}
  .node .act {{ font-size: 12px; font-weight: 600; margin: 4px 0; word-break: break-word; }}
  .node .stats {{ font-size: 11px; color: var(--muted); }}
  .mtag {{
    display: inline-block; margin-top: 4px; padding: 1px 6px; border-radius: 4px;
    font-size: 10px; font-weight: 700; background: rgba(248,81,73,0.2); color: var(--red);
  }}
  .inspector {{
    background: #0a0e14; border: 1px solid var(--border); border-radius: 8px; padding: 14px;
    margin-top: 12px;
  }}
  table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
  th, td {{ padding: 7px 10px; border-bottom: 1px solid var(--border); text-align: left; }}
  th {{ color: var(--muted); font-weight: 600; background: var(--panel2); }}
  td.num, th.num {{ text-align: right; font-variant-numeric: tabular-nums; }}
  .pill {{
    display: inline-block; padding: 2px 7px; border-radius: 4px; font-size: 11px; margin: 2px 4px 2px 0;
    background: var(--panel2); border: 1px solid var(--border); color: var(--purple);
  }}
  .empty {{ color: var(--muted); font-size: 13px; padding: 8px 0; }}
  .alert-banner {{
    background: rgba(210, 153, 34, 0.14); border: 1px solid var(--orange); border-radius: 10px;
    padding: 12px 16px; margin-bottom: 16px;
  }}
  .alert-banner h3 {{ margin: 0 0 6px 0; font-size: 14px; color: var(--gold); }}
  .alert-banner p {{ margin: 0 0 8px 0; font-size: 12px; color: var(--text); }}
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div>
      <h1 id="hdr-title">{safe_title}</h1>
      <div class="meta" id="hdr-meta"></div>
    </div>
    <div id="hdr-badges"></div>
  </header>

  <div id="unmodeled-banner"></div>

  <div class="kpi-grid" id="kpi-grid"></div>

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

<script id="report-data" type="application/json">{embedded_json}</script>
<script>
(function() {{
  const data = JSON.parse(document.getElementById("report-data").textContent);
  const act = data.actual_replay || {{}};
  const opt = data.optimal_strategy || {{}};
  const rec = data.reconcile || {{}};
  const cal = data.calibration || {{}};
  const mistakes = data.mistakes || [];
  const diffs = data.divergences || [];

  const fmt = (n) => Number(n || 0).toLocaleString("en-US");
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, c => ({{"&":"&amp;","<":"&lt;",">":"&gt;","\\"":"&quot;"}}[c]));

  document.getElementById("hdr-meta").textContent =
    `目标: ${{data.objective}} | Beam=${{opt.beam_width || 0}} | 搜索节点=${{opt.explored_nodes || 0}} (TT剪枝=${{opt.tt_pruned || 0}}) | C#/Py公式漂移=${{((rec.max_cs_py_drift||0)*100).toFixed(4)}}% | HP残差=${{rec.cs_residual_hp||0}}`;

  const calOk = cal.l1_gate_pass;
  const unmodeled = cal.unmodeled_effects || [];
  document.getElementById("hdr-badges").innerHTML =
    `<span class="badge ${{calOk ? 'ok' : 'warn'}}">校准 ${{esc(cal.tier || 'L1')}} · 误差 ${{((cal.total_dmg_rel_err||0)*100).toFixed(2)}}%</span>` +
    `<span class="badge ${{(cal.ct_mismatch_count||0)===0 ? 'ok' : 'warn'}}">CT偏差 ${{cal.ct_mismatch_count||0}}</span>` +
    `<span class="badge ${{unmodeled.length===0 ? 'ok' : 'warn'}}">未知词条 ${{unmodeled.length}}</span>` +
    `<span class="badge ${{mistakes.length===0 ? 'ok' : 'err'}}">检出失误 ${{mistakes.length}}</span>`;

  const uBanner = document.getElementById("unmodeled-banner");
  if (unmodeled.length) {{
    uBanner.innerHTML = `<div class="alert-banner">` +
      `<h3>⚠ 检出 ${{unmodeled.length}} 条未知技能词条（Server-SSOT 显式报警）</h3>` +
      `<p>以下 <code>effect_type</code> 尚未在 <code>skill_interpreter.py</code> 建模，请补充解析规则或写入 <code>skills/overrides.json</code>：</p>` +
      `<table><thead><tr><th>角色</th><th class="num">Skill ID</th><th>技能名</th><th class="num">未知 effect_type</th><th class="num">v1</th><th class="num">target</th></tr></thead><tbody>` +
      unmodeled.map(u => `<tr><td>${{esc(u.unit)}}</td><td class="num">${{u.skill_id}}</td><td>${{esc(u.skill)}}</td><td class="num"><code>${{u.effect_type}}</code></td><td class="num">${{u.v1}}</td><td class="num">${{u.target}}</td></tr>`).join("") +
      `</tbody></table></div>`;
  }}

  const scoreGain = Number(opt.score_gain || 0);
  const dmgGain = Number(opt.damage_gain || 0);
  const rob = opt.robustness || null;
  const kpis = [
    ["总伤害 (实战 → 最优)", `${{fmt(act.total_damage)}} → ${{fmt(opt.total_damage)}}`, `${{dmgGain >= 0 ? '+' : ''}}${{fmt(dmgGain)}}`, dmgGain >= 0 ? "pos" : "neg"],
    ["最大单回合伤害", `${{fmt(act.max_turn_damage)}} → ${{fmt(opt.max_turn_damage)}}`, `差值 ${{fmt((opt.max_turn_damage||0)-(act.max_turn_damage||0))}}`, ""],
    ["Overkill 伤害", `${{fmt(act.overkill)}} → ${{fmt(opt.overkill)}}`, `最大 RUSH: ${{act.max_rush||0}} → ${{opt.max_rush||0}}`, ""],
    ["总力战估算分差", `${{fmt(Math.round(act.total_war_score||0))}} → ${{fmt(Math.round(opt.total_war_score||0))}}`, `${{scoreGain >= 0 ? '+' : ''}}${{scoreGain.toFixed(1)}} 分`, scoreGain >= 0 ? "pos" : "neg"],
    ["结束 CT / 剩余 CT", `${{act.end_ct||0}} / ${{act.remaining_ct||0}} → ${{opt.end_ct||0}} / ${{opt.remaining_ct||0}}`, `结果: ${{act.result}} → ${{opt.result}}`, ""]
  ];
  if (rob && rob.trials > 0) {{
    kpis.push([
      "推荐轴鲁棒性 (随机baseCT)",
      `稳健 ${{Number(rob.pass_rate_pct||0).toFixed(1)}}% / 翻车 ${{Number(rob.fail_rate_pct||0).toFixed(1)}}%`,
      `P10/P50/P90: ${{fmt(rob.dmg_p10)}} / ${{fmt(rob.dmg_p50)}} / ${{fmt(rob.dmg_p90)}}`,
      (rob.fail_rate_pct || 0) <= 15 ? "pos" : "neg"
    ]);
  }}
  document.getElementById("kpi-grid").innerHTML = kpis.map(([l,v,s,cls]) =>
    `<div class="kpi"><div class="label">${{esc(l)}}</div><div class="val">${{esc(v)}}</div><div class="sub ${{cls}}">${{esc(s)}}</div></div>`
  ).join("");

  const divSteps = new Set(diffs.map(d => d.step));
  const mistakeByStep = {{}};
  mistakes.forEach(m => {{
    (mistakeByStep[m.step] = mistakeByStep[m.step] || []).push(m);
  }});

  let selectedEl = null;
  function renderInspector(trackName, node) {{
    const segs = node.segments || [];
    const buffs = node.active_buffs || {{}};
    let buffHtml = "";
    Object.keys(buffs).forEach(slot => {{
      const list = buffs[slot] || [];
      if (list.length) {{
        buffHtml += `<div><strong>Slot ${{Number(slot)+1}}</strong>: ` +
          list.map(b => `<span class="pill">Type${{b.type}} +${{b.val}} (${{b.rem_ct}}CT)</span>`).join("") + `</div>`;
      }}
    }});
    if (!buffHtml) buffHtml = `<div class="empty">该行动前无活跃临时 Buff</div>`;

    let segHtml = `<div class="empty">该行动未造成直接伤害段（Charge / Wait / 纯辅助）</div>`;
    if (segs.length) {{
      segHtml = `<table><thead><tr><th>段</th><th>攻击者</th><th>类型</th><th class="num">伤害</th><th class="num">RUSH</th><th>晕</th><th class="num">A倍率</th><th class="num">B暴击</th><th class="num">C属性</th><th class="num">D眩晕</th><th class="num">E易伤</th><th class="num">F异名</th><th class="num">G连击</th><th class="num">H加成</th><th class="num">I减伤</th></tr></thead><tbody>` +
        segs.map((sg, i) => {{
          const b = sg.brackets || {{}};
          return `<tr><td>#${{i+1}}</td><td>${{esc(sg.attacker)}}</td><td>${{esc(sg.hit_kind)}}</td><td class="num">${{fmt(sg.damage)}}</td><td class="num">${{sg.rush}}</td><td>${{sg.stunned ? 'YES' : '-'}}</td>` +
            `<td class="num">${{b.A||1}}</td><td class="num">${{b.B||1}}</td><td class="num">${{b.C||1}}</td><td class="num">${{b.D||1}}</td><td class="num">${{b.E||1}}</td><td class="num">${{b.F||1}}</td><td class="num">${{b.G||1}}</td><td class="num">${{b.H||1}}</td><td class="num">${{b.I||1}}</td></tr>`;
        }}).join("") + `</tbody></table>`;
    }}

    const retStr = Object.entries(node.return_cts || {{}}).map(([s,c]) => `Slot${{Number(s)+1}}→${{c}}CT`).join(", ") || "-";
    document.getElementById("node-inspector").innerHTML = `
      <div style="display:flex;justify-content:space-between;flex-wrap:wrap;gap:8px;margin-bottom:10px;">
        <div><strong>[${{esc(trackName)}}] Step #${{node.step}} · CT ${{node.ct}} (Wave ${{node.wave||1}})</strong> — ${{esc(node.action)}}</div>
        <div style="font-size:13px;color:var(--muted);">EX: ${{node.ex_before ?? '-'}} → ${{node.ex}} ${{node.ex_overflow ? '(溢出 '+node.ex_overflow+'!)' : ''}} | 落点: ${{esc(retStr)}}</div>
      </div>
      <div style="margin-bottom:10px;">${{buffHtml}}</div>
      ${{segHtml}}
    `;
  }}

  function buildTrack(containerId, trackName, timeline, isActual) {{
    const el = document.getElementById(containerId);
    if (!timeline || !timeline.length) {{
      el.innerHTML = `<div class="empty" style="padding:12px;">暂无行动记录</div>`;
      return;
    }}
    timeline.forEach(node => {{
      const card = document.createElement("div");
      const ms = isActual ? (mistakeByStep[node.step] || []) : [];
      card.className = "node" + (divSteps.has(node.step) ? " diverged" : "") + (ms.length ? " has-mistake" : "");
      card.innerHTML = `
        <div class="top"><span class="ct">CT ${{node.ct}}</span><span>#${{node.step}} · R${{node.rush}}</span></div>
        <div class="act">${{esc(node.action)}}</div>
        <div class="stats">伤 ${{fmt(node.dmg)}} · EX ${{node.ex}}</div>
        ${{ms.map(m => `<span class="mtag">${{esc(m.category)}}</span>`).join(" ")}}
      `;
      card.addEventListener("click", () => {{
        if (selectedEl) selectedEl.classList.remove("selected");
        card.classList.add("selected");
        selectedEl = card;
        renderInspector(trackName, node);
      }});
      el.appendChild(card);
    }});
  }}

  buildTrack("track-actual", "实战轴", act.timeline || [], true);
  buildTrack("track-optimal", "最优轴", opt.timeline || [], false);
  if ((act.timeline || []).length) {{
    renderInspector("实战轴", act.timeline[0]);
  }}

  const mBox = document.getElementById("mistakes-box");
  if (!mistakes.length) {{
    mBox.innerHTML = `<div class="empty">未检出 EX 溢出、爆发前断 Buff、Unison 队长顺序或 1CT 断链失误。</div>`;
  }} else {{
    mBox.innerHTML = `<table><thead><tr><th>步 / CT</th><th>失误类型</th><th>归因说明</th><th class="num">伤害损失</th><th class="num">总力战分差</th></tr></thead><tbody>` +
      mistakes.map(m => `<tr><td>#${{m.step}} / CT ${{m.ct}}</td><td><span class="mtag">${{esc(m.category)}}</span></td><td>${{esc(m.summary)}}</td><td class="num neg">-${{fmt(m.damage_loss)}}</td><td class="num neg">-${{Number(m.score_loss||0).toFixed(1)}}</td></tr>`).join("") +
      `</tbody></table>`;
  }}

  const exAudit = data.ex_audit || {{}};
  const exOvf = exAudit.overflow || {{}};
  const exLow = exAudit.low_roi_findings || [];
  const exRank = exAudit.skill_roi_ranking || [];
  const exBox = document.getElementById("ex-audit-box");
  let exHtml = `<div style="margin-bottom:10px;font-size:13px;">` +
    `EX 溢出统计 (<code>${{esc(exOvf.mode || 'none')}}</code>): 累计溢出 <strong class="${{(exOvf.total_ex_overflow||0)>0?'neg':'pos'}}">${{fmt(exOvf.total_ex_overflow||0)}} EX</strong> ` +
    `(${{exOvf.overflow_count||0}} 次，约折合 ${{Number(exOvf.missed_ex2_equiv||0).toFixed(2)}} 发 EX2)</div>`;
  if (exLow.length) {{
    exHtml += `<div style="margin-bottom:10px;"><strong>低收益 EX 替换建议</strong><table><thead><tr><th>CT</th><th>类型</th><th>归因说明</th><th class="num">预估净增伤害</th></tr></thead><tbody>` +
      exLow.slice(0, 12).map(f => `<tr><td>CT ${{f.ct}}</td><td><span class="mtag">${{esc(f.category)}}</span></td><td>${{esc(f.reason)}}</td><td class="num pos">+${{fmt(f.est_damage_gain)}}</td></tr>`).join("") +
      `</tbody></table></div>`;
  }}
  if (exRank.length) {{
    exHtml += `<div><strong>每点 EX 边际收益排行（直伤 + 剩余回合 Buff/易伤折现）</strong><table><thead><tr><th>技能</th><th class="num">次数</th><th class="num">耗EX</th><th class="num">均直伤</th><th class="num">均边际总收益</th><th class="num">每点EX收益</th></tr></thead><tbody>` +
      exRank.slice(0, 15).map(r => `<tr><td>${{esc(r.skill)}}${{r.has_pull ? ' <span class="pill">拉条</span>' : ''}}</td><td class="num">${{r.casts}}</td><td class="num">${{r.total_ex}}</td><td class="num">${{fmt(r.avg_direct_dmg)}}</td><td class="num">${{fmt(r.avg_marginal_dmg)}}</td><td class="num">${{fmt(r.marginal_dmg_per_ex)}}</td></tr>`).join("") +
      `</tbody></table></div>`;
  }}
  exBox.innerHTML = exHtml;

  const dBox = document.getElementById("diffs-box");
  if (!diffs.length) {{
    dBox.innerHTML = `<div class="empty">实战操作轴与 Beam Search 最优解完全一致。</div>`;
  }} else {{
    dBox.innerHTML = `<table><thead><tr><th>步数</th><th>实战 CT & 操作</th><th class="num">实战伤</th><th>最优 CT & 建议操作</th><th class="num">最优伤</th></tr></thead><tbody>` +
      diffs.slice(0, 30).map(d =>
        `<tr><td>#${{d.step}}</td><td>${{d.actual_ct !== null ? 'CT '+d.actual_ct+': ' : ''}}${{esc(d.actual_action)}}</td><td class="num">${{fmt(d.actual_dmg)}}</td><td>${{d.optimal_ct !== null ? 'CT '+d.optimal_ct+': ' : ''}}${{esc(d.optimal_action)}}</td><td class="num">${{fmt(d.optimal_dmg)}}</td></tr>`
      ).join("") + `</tbody></table>`;
  }}
}})();
</script>
</body>
</html>
"""
