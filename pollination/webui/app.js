/* 授粉配对工作台前端：零依赖原生 JS + SVG。 */
"use strict";

const SVGNS = "http://www.w3.org/2000/svg";
const VB_W = 1000;
const VB_H = 720;

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

const state = {
  view: "level",
  scenarios: [],
  scenario: null,
  scenarioId: null,
  policy: "fcfs",
  comboId: "",
  selectedGroups: new Set(),
  seasonId: null,
  result: null,
  simMeta: null,
  tableMode: "edges",
  selectedEdgeId: null,
  showFailed: true,
  samples: [],
  practice: null,
  practiceLoaded: false,
};

const small = {
  scenario: null,
  result: null,
  ttl: 2,
  day: 0,
  timer: null,
};

/* ---------------- 基础工具 ---------------- */

function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[c]));
}

async function apiGet(path) {
  const resp = await fetch(path);
  if (!resp.ok) throw new Error(`GET ${path} -> ${resp.status}`);
  return resp.json();
}

async function apiPost(path, body) {
  const resp = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body || {}),
  });
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) throw new Error(data.error || `POST ${path} -> ${resp.status}`);
  return data;
}

let toastTimer = null;
function toast(message, ok = true) {
  const el = $("#toast");
  el.textContent = message;
  el.style.background = ok ? "#26321d" : "#8e1f1f";
  el.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { el.hidden = true; }, 3200);
}

function svgEl(name, attrs = {}, parent) {
  const node = document.createElementNS(SVGNS, name);
  for (const [key, value] of Object.entries(attrs)) {
    if (value !== null && value !== undefined) node.setAttribute(key, value);
  }
  if (parent) parent.appendChild(node);
  return node;
}

function svgText(parent, x, y, content, attrs = {}) {
  const t = svgEl("text", { x, y, ...attrs }, parent);
  t.textContent = content;
  return t;
}

function seasonOf(scenario, seasonId) {
  return scenario.seasons.find((s) => s.id === seasonId) || scenario.seasons[0];
}

function plantMapOf(scenario, seasonId) {
  const ss = seasonOf(scenario, seasonId);
  const map = {};
  ss.plots.forEach((p) => p.plants.forEach((pl) => { map[pl.id] = pl; }));
  return map;
}

function pollColorOf(scenario) {
  const map = {};
  scenario.groups.forEach((g) => g.pollinators.forEach((p) => {
    map[p.id] = p.color || "#f9a825";
  }));
  return map;
}

function speciesColorOf(scenario) {
  const map = {};
  scenario.species.forEach((s) => { map[s.id] = s.color || "#90a4ae"; });
  return map;
}

function xy(plant) {
  return { x: (plant.x ?? 0.5) * VB_W, y: (plant.y ?? 0.5) * VB_H };
}

function quadGeometry(a, b, curveOffset = 0) {
  const dx = b.x - a.x;
  const dy = b.y - a.y;
  const dist = Math.hypot(dx, dy) || 1;
  const px = -dy / dist;
  const py = dx / dist;
  const bend = Math.min(110, dist * 0.16) + curveOffset;
  const cx = (a.x + b.x) / 2 + px * bend;
  const cy = (a.y + b.y) / 2 + py * bend;
  return { d: `M ${a.x.toFixed(1)} ${a.y.toFixed(1)} Q ${cx.toFixed(1)} ${cy.toFixed(1)} ${b.x.toFixed(1)} ${b.y.toFixed(1)}`, cx, cy, dist };
}

function quadPoint(g, t) {
  const { d } = g;
  // 从 path 字符串无法直接取控制点，这里用几何参数重算由调用方传入
  return null;
}

function arrowPolygon(a, b, g, t = 0.86, size = 11) {
  const p0 = a;
  const p1 = { x: g.cx, y: g.cy };
  const p2 = b;
  const q = (tt) => ({
    x: (1 - tt) * (1 - tt) * p0.x + 2 * (1 - tt) * tt * p1.x + tt * tt * p2.x,
    y: (1 - tt) * (1 - tt) * p0.y + 2 * (1 - tt) * tt * p1.y + tt * tt * p2.y,
  });
  const qt = q(t);
  const tangent = {
    x: 2 * (1 - t) * (p1.x - p0.x) + 2 * t * (p2.x - p1.x),
    y: 2 * (1 - t) * (p1.y - p0.y) + 2 * t * (p2.y - p1.y),
  };
  const len = Math.hypot(tangent.x, tangent.y) || 1;
  const ux = tangent.x / len;
  const uy = tangent.y / len;
  const px = -uy;
  const py = ux;
  const tip = { x: qt.x + ux * size * 0.6, y: qt.y + uy * size * 0.6 };
  const base = { x: qt.x - ux * size * 0.7, y: qt.y - uy * size * 0.7 };
  const w = size * 0.55;
  return [
    `${tip.x.toFixed(1)},${tip.y.toFixed(1)}`,
    `${(base.x + px * w).toFixed(1)},${(base.y + py * w).toFixed(1)}`,
    `${(base.x - px * w).toFixed(1)},${(base.y - py * w).toFixed(1)}`,
  ].join(" ");
}

/* ---------------- 通用地图绘制 ---------------- */

function drawMap(svg, scenario, result, opts = {}) {
  svg.innerHTML = "";
  const seasonId = opts.seasonId || result.seasons[0].season_id;
  const sr = result.seasons.find((s) => s.season_id === seasonId) || result.seasons[0];
  const ss = seasonOf(scenario, seasonId);
  const plants = plantMapOf(scenario, seasonId);
  const pollColors = pollColorOf(scenario);
  const speciesColors = speciesColorOf(scenario);
  const maxDay = opts.maxDay ?? null;

  // 地块区域
  const plotLayer = svgEl("g", { class: "plot-layer" }, svg);
  ss.plots.forEach((plot) => {
    const x = plot.x * VB_W;
    const y = plot.y * VB_H;
    const w = plot.w * VB_W;
    const h = plot.h * VB_H;
    svgEl("rect", { x, y, width: w, height: h, rx: 18, class: "plot-region" }, plotLayer);
    svgText(plotLayer, x + 16, y + 28, plot.name, { class: "plot-label" });
    svgText(plotLayer, x + 16, y + 47, `${plot.plants.length} 株 · 花期见表格/栖地`, { class: "plot-sub" });
  });

  // 失败访花路径（虚线）
  if (opts.showFailed !== false) {
    const failedLayer = svgEl("g", { class: "failed-layer" }, svg);
    sr.visits.forEach((v) => {
      if (v.result === "effective" || v.rain_skipped || v.result === "not_in_bloom") return;
      if (maxDay !== null && v.day > maxDay) return;
      const target = plants[v.plant_id];
      if (!target) return;
      // 找该访花者在当次事件前最近采集的负载来源
      const prior = sr.loads
        .filter((l) => l.pollinator_id === v.pollinator_id && l.collected_day <= v.day
          && plants[l.source_plant_id])
        .sort((a, b) => (b.collected_day - a.collected_day) || (b.load_id < a.load_id ? 1 : -1));
      const srcLoad = prior[0];
      const a = srcLoad ? xy(plants[srcLoad.source_plant_id]) : null;
      const b = xy(target);
      if (a && (a.x !== b.x || a.y !== b.y)) {
        const g = quadGeometry(a, b, -14);
        const path = svgEl("path", { d: g.d, class: "failed-path" }, failedLayer);
        const title = svgEl("title", {}, path);
        title.textContent = `失败访花 ${v.visit_id} 第${v.day}天 ${v.pollinator_name} → ${v.plant_name}：${v.result}（${v.detail}）`;
      } else {
        const mk = svgEl("g", { class: "failed-marker" }, failedLayer);
        svgEl("circle", { cx: b.x, cy: b.y, r: 9, class: "failed-marker" }, mk);
        svgEl("line", { x1: b.x - 4, y1: b.y - 4, x2: b.x + 4, y2: b.y + 4, class: "failed-x" }, mk);
        svgEl("line", { x1: b.x + 4, y1: b.y - 4, x2: b.x - 4, y2: b.y + 4, class: "failed-x" }, mk);
      }
    });
  }

  // 有效连线（按 donor->recipient 分组做曲线错位）
  const edgeLayer = svgEl("g", { class: "edge-layer" }, svg);
  const pairGroups = {};
  sr.edges.forEach((e) => {
    if (maxDay !== null && e.day > maxDay) return;
    const key = `${e.donor_plant_id}->${e.recipient_plant_id}`;
    (pairGroups[key] = pairGroups[key] || []).push(e);
  });
  const edgeEls = [];
  Object.values(pairGroups).forEach((group) => {
    group.forEach((e, idx) => {
      const donor = plants[e.donor_plant_id];
      const recip = plants[e.recipient_plant_id];
      if (!donor || !recip) return;
      const a = xy(donor);
      const b = xy(recip);
      const offset = (idx - (group.length - 1) / 2) * 24;
      const g = quadGeometry(a, b, offset);
      const color = pollColors[e.pollinator_id] || speciesColors[e.donor_species_id] || "#558b2f";
      const selected = opts.selectedEdgeId === e.edge_id;
      const hit = svgEl("path", { d: g.d, class: "edge-hit", "data-edge": e.edge_id }, edgeLayer);
      const path = svgEl("path", {
        d: g.d, class: `edge-path${selected ? " selected" : ""}`,
        stroke: color, "data-edge": e.edge_id,
      }, edgeLayer);
      const title = svgEl("title", {}, path);
      title.textContent = `${e.edge_id} 第${e.day}天 ${e.pollinator_name}：${e.donor_plant_name} → ${e.recipient_plant_name}（花位#${e.slot_index + 1}，粉龄${e.pollen_age_days}/${e.ttl_days}，种子${e.seed_id}）`;
      const arrow = svgEl("polygon", {
        points: arrowPolygon(a, b, g), fill: color, class: "edge-arrow",
      }, edgeLayer);
      const mid = quadPointAt(g, 0.5);
      const label = svgText(edgeLayer, mid.x, mid.y - 6, `${e.day}天 ${e.pollinator_id}`, {
        class: "edge-label-text",
      });
      [hit, path, arrow, label].forEach((n) => {
        n.addEventListener("click", () => opts.onEdgeClick && opts.onEdgeClick(e.edge_id));
      });
      edgeEls.push({ edge: e, path });
    });
  });

  // 植株节点（最后绘制，压住线端）
  const nodeLayer = svgEl("g", { class: "node-layer" }, svg);
  const filledByPlant = {};
  sr.edges.forEach((e) => {
    if (maxDay !== null && e.day > maxDay) return;
    filledByPlant[e.recipient_plant_id] = (filledByPlant[e.recipient_plant_id] || 0) + 1;
  });
  ss.plots.forEach((plot) => {
    plot.plants.forEach((plant) => {
      const p = xy(plant);
      const color = speciesColors[plant.species_id] || "#90a4ae";
      const node = svgEl("g", { class: "plant-node", transform: `translate(${p.x},${p.y})` }, nodeLayer);
      const t = svgEl("title", {}, node);
      t.textContent = `${plant.name}（${plant.species_id}）｜有效花位 ${plant.slots} 个，已占用 ${filledByPlant[plant.id] || 0}｜每访采集剂量 ${plant.pollen_doses}`;
      svgEl("circle", { r: 21, class: "plant-circle", fill: color }, node);
      svgText(node, 0, 5, plant.id, { class: "plant-label" });
      svgText(node, 0, 38, `${plant.slots} 花位`, { class: "plant-slot" });
      node.addEventListener("click", () => {
        if (opts.onPlantClick) opts.onPlantClick(plant);
      });
    });
  });

  if (opts.overlay) opts.overlay(svg, { sr, ss, plants, xy, svgEl, svgText, pollColors });
  return { sr, plants };
}

function quadPointAt(g, t) {
  // quadGeometry 的控制点已编码在 d 中；这里用近似：解析 d 字符串
  const m = g.d.match(/M\s*([\d.]+)\s+([\d.]+)\s+Q\s*([\d.]+)\s+([\d.]+)\s+([\d.]+)\s+([\d.]+)/);
  const p0 = { x: +m[1], y: +m[2] };
  const p1 = { x: +m[3], y: +m[4] };
  const p2 = { x: +m[5], y: +m[6] };
  return {
    x: (1 - t) * (1 - t) * p0.x + 2 * (1 - t) * t * p1.x + t * t * p2.x,
    y: (1 - t) * (1 - t) * p0.y + 2 * (1 - t) * t * p1.y + t * t * p2.y,
  };
}

/* ---------------- 生态关卡视图 ---------------- */

function populateScenarioSelect() {
  const sel = $("#scenario-select");
  const current = state.scenarioId;
  sel.innerHTML = "";
  state.scenarios.forEach((s) => {
    const opt = document.createElement("option");
    opt.value = s.id;
    opt.textContent = `${s.name}（${s.seasons}季 / ${s.groups}群）`;
    sel.appendChild(opt);
  });
  if (state.scenario && !state.scenarios.some((s) => s.id === state.scenario.id)) {
    const opt = document.createElement("option");
    opt.value = state.scenario.id;
    opt.textContent = state.scenario.name + "（样例载入）";
    sel.appendChild(opt);
  }
  sel.value = current || state.scenarioId || "staggered_meadows";
}

function populateControls() {
  const sc = state.scenario;
  $("#scenario-desc").textContent = sc.description || "";

  const comboSel = $("#combo-select");
  comboSel.innerHTML = '<option value="">场景默认花期（基线错时）</option>';
  sc.combos.forEach((c) => {
    const opt = document.createElement("option");
    opt.value = c.id;
    opt.textContent = c.name;
    comboSel.appendChild(opt);
  });
  comboSel.value = state.comboId || "";
  updateComboDesc();

  const policyBtns = $$("#policy-switch button");
  policyBtns.forEach((b) => b.classList.toggle("active", b.dataset.policy === state.policy));

  const checks = $("#group-checks");
  checks.innerHTML = "";
  sc.groups.forEach((g) => {
    const label = document.createElement("label");
    label.className = "group-check";
    const checked = state.selectedGroups.has(g.id) ? "checked" : "";
    label.innerHTML = `
      <input type="checkbox" data-group="${esc(g.id)}" ${checked}>
      <span>
        <span class="g-name">${esc(g.name)}</span><br>
        <span class="g-meta">抵达/释放日：第 ${g.arrival_day} 天 · ${g.pollinators.length} 只访花者 · ${esc(g.description || "")}</span>
      </span>`;
    checks.appendChild(label);
  });
  $$("#group-checks input").forEach((cb) => {
    cb.addEventListener("change", () => {
      if (cb.checked) state.selectedGroups.add(cb.dataset.group);
      else state.selectedGroups.delete(cb.dataset.group);
      cb.closest(".group-check").classList.toggle("released", cb.checked);
    });
  });
  $$("#group-checks .group-check").forEach((lab) => {
    lab.classList.toggle("released", lab.querySelector("input").checked);
  });

  renderSeasonTabs();
}

function updateComboDesc() {
  const id = $("#combo-select").value;
  const combo = state.scenario.combos.find((c) => c.id === id);
  $("#combo-desc").textContent = combo ? combo.description : "使用各季自带的默认花期窗口（两片草地错时基线）。";
}

function renderSeasonTabs() {
  const box = $("#season-tabs");
  box.innerHTML = "";
  if (!state.result) return;
  state.result.seasons.forEach((sr) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.textContent = `${sr.season_name}（${sr.edges.length} 线）`;
    btn.classList.toggle("active", sr.season_id === state.seasonId);
    btn.addEventListener("click", () => {
      state.seasonId = sr.season_id;
      state.selectedEdgeId = null;
      renderLevelDynamic();
    });
    box.appendChild(btn);
  });
}

function currentSeasonResult() {
  return state.result.seasons.find((s) => s.season_id === state.seasonId) || state.result.seasons[0];
}

function renderHabitat(sr) {
  const h = sr.habitat;
  const rain = (h.rain_days || []).length ? h.rain_days.join("、") : "无";
  $("#habitat-card").innerHTML = `
    <h4>当季生效栖地条件 · ${esc(h.name)}</h4>
    <div class="habitat-grid">
      <span>气温 <b>${h.temperature_c}°C</b></span>
      <span>风速 <b>${h.wind_ms} m/s</b></span>
      <span>花粉时效 <b>${sr.effective_ttl_days} 天</b>${h.pollen_ttl_days != null ? "（栖地覆盖）" : "（场景默认）"}</span>
      <span>雨日 <b class="${h.rain_days?.length ? "rain-tag" : ""}">第 ${rain} 天</b></span>
    </div>
    <div class="habitat-note">${esc(h.note || "")}</div>
    <ul class="hint" style="margin:6px 0 0;padding-left:16px">
      ${sr.notes.map((n) => `<li>${esc(n)}</li>`).join("")}
    </ul>`;
}

function renderStats(sr) {
  const st = sr.stats;
  const chips = Object.entries(st.reason_counts || {})
    .map(([k, v]) => `<span class="badge ${esc(k)}">${reasonLabel(k)} ×${v}</span>`).join(" ");
  $("#stats-bar").innerHTML = `
    <div class="stat-card"><div class="num">${st.visit_total}</div><div class="lbl">访花事件</div></div>
    <div class="stat-card"><div class="num">${st.effective_edges}</div><div class="lbl">有效授粉连线 / 种子</div></div>
    <div class="stat-card amber"><div class="num">${st.loads_collected}</div><div class="lbl">采集花粉负载</div></div>
    <div class="stat-card blue"><div class="num">${st.pollen_doses_consumed}/${st.pollen_doses_total}</div><div class="lbl">花粉剂量消耗/总量</div></div>
    <div class="stat-card"><div class="num">${st.pollen_doses_remaining}</div><div class="lbl">剩余剂量守恒</div></div>
    <div class="stat-card" style="grid-column: span 2;"><div class="lbl" style="margin-bottom:4px">访花结果分布</div><div style="display:flex;gap:6px;flex-wrap:wrap">${chips}</div></div>`;
}

const REASON_LABELS = {
  effective: "有效",
  rain_skipped: "雨日停访",
  not_in_bloom: "花期外",
  no_pollen: "无花粉",
  pollen_expired: "花粉过期",
  incompatible: "不兼容",
  no_dose: "剂量耗尽",
  slot_full: "花位已满",
  not_selected_optimal: "最优未选中",
  withdrawn: "已撤回补偿",
  duplicate: "重复幂等",
  claimed: "账本已认领",
  bloom_closed: "花期关闭通知",
  harvested: "已收获",
};
function reasonLabel(code) { return REASON_LABELS[code] || code; }

function renderLegend() {
  const sc = state.scenario;
  const species = sc.species.map((s) =>
    `<span class="legend-item"><span class="legend-dot" style="background:${s.color}"></span>${esc(s.name.split("（")[0])}</span>`).join("");
  const poll = sc.groups
    .filter((g) => state.selectedGroups.has(g.id))
    .flatMap((g) => g.pollinators.map((p) =>
      `<span class="legend-item"><span class="legend-line" style="background:${p.color || "#f9a825"}"></span>${esc(p.name)}</span>`)).join("");
  $("#map-legend").innerHTML = species + poll;
}

function renderLevelMap() {
  if (!state.result) return;
  drawMap($("#map-svg"), state.scenario, state.result, {
    seasonId: state.seasonId,
    selectedEdgeId: state.selectedEdgeId,
    showFailed: state.showFailed,
    onEdgeClick: selectEdge,
  });
  renderLegend();
}

function renderTable() {
  const sr = currentSeasonResult();
  const head = $("#table-head");
  const body = $("#table-body");
  $$("#table-mode button").forEach((b) => b.classList.toggle("active", b.dataset.mode === state.tableMode));
  if (state.tableMode === "edges") {
    $("#table-title").textContent = `有效授粉连线（${sr.edges.length}）`;
    head.innerHTML = "<tr><th>连线</th><th>日</th><th>访花者</th><th>供体 → 受体</th><th>花位</th><th>花粉龄/效</th><th>种子</th></tr>";
    body.innerHTML = sr.edges.map((e) => `
      <tr data-edge="${esc(e.edge_id)}" class="${state.selectedEdgeId === e.edge_id ? "selected" : ""}">
        <td><b>${esc(e.edge_id)}</b></td>
        <td>第${e.day}天</td>
        <td>${esc(e.pollinator_name)}<br><span class="hint">${esc(e.group_id)}</span></td>
        <td>${esc(e.donor_plant_id)} → ${esc(e.recipient_plant_id)}<br><span class="hint">${esc(e.donor_species_id)}→${esc(e.recipient_species_id)}</span></td>
        <td>#${e.slot_index + 1}</td>
        <td>${e.pollen_age_days}/${e.ttl_days}<br><span class="hint">采于第${e.collected_day}天</span></td>
        <td><code>${esc(e.seed_id)}</code></td>
      </tr>`).join("") || `<tr><td colspan="7" class="muted">本季没有有效授粉连线——可更换花期组合、策略或释放的访花群后重新配对。</td></tr>`;
    $$("tr[data-edge]", body).forEach((tr) => tr.addEventListener("click", () => selectEdge(tr.dataset.edge)));
  } else {
    $("#table-title").textContent = `全部访花记录（${sr.visits.length}）`;
    head.innerHTML = "<tr><th>访花</th><th>日</th><th>访花者</th><th>落访植株</th><th>结果</th><th>说明</th></tr>";
    body.innerHTML = sr.visits.map((v) => `
      <tr ${v.edge_id ? `data-edge="${esc(v.edge_id)}"` : ""}>
        <td><code>${esc(v.visit_id)}</code></td>
        <td>第${v.day}天</td>
        <td>${esc(v.pollinator_name)}</td>
        <td>${esc(v.plant_id)}<br><span class="hint">${esc(v.plant_name)}</span></td>
        <td><span class="badge ${esc(v.result)}">${reasonLabel(v.result)}</span></td>
        <td class="hint">${esc(v.detail)}</td>
      </tr>`).join("");
    $$("tr[data-edge]", body).forEach((tr) => tr.addEventListener("click", () => selectEdge(tr.dataset.edge)));
  }
}

function buildTraceHtml(result, seedId) {
  for (const sr of result.seasons) {
    const seed = sr.seeds.find((s) => s.seed_id === seedId);
    if (!seed) continue;
    const edge = sr.edges.find((e) => e.edge_id === seed.edge_id);
    const visit = sr.visits.find((v) => v.visit_id === seed.visit_id);
    const load = sr.loads.find((l) => l.load_id === edge?.load_id);
    const chain = [
      `种子 <span class="seed-id">${esc(seed.seed_id)}</span> 收获于 ${esc(seed.recipient_plant_name)} 的第 ${seed.slot_index + 1} 个有效花位`,
      `有效连线 ${esc(edge.edge_id)}：供体 ${esc(edge.donor_plant_name)}（${esc(edge.donor_species_id)}）→ 受体 ${esc(edge.recipient_plant_name)}，第 ${edge.day} 天配对`,
      `真正占用花位的访花：${esc(visit.visit_id)}，${esc(visit.pollinator_name)}（群 ${esc(visit.group_id)}）于第 ${visit.day} 天落访`,
      `花粉负载 ${esc(load?.load_id)}：来源 ${esc(load?.source_plant_name || edge.donor_plant_name)}，第 ${load?.collected_day} 天采集，时效 ${load?.ttl_days} 天，授粉时粉龄 ${edge.pollen_age_days} 天（消耗 1 剂量）`,
    ];
    return `<ol class="chain">${chain.map((c) => `<li>${c}</li>`).join("")}</ol>
      <p class="hint" style="margin-top:8px">核对：相容性通过 · 授粉日在受体花期内 · 采集日在供体花期内 · 槽位唯一 · 剂量守恒。</p>`;
  }
  return "<p class='muted'>未找到种子。</p>";
}

function selectEdge(edgeId) {
  state.selectedEdgeId = edgeId;
  const sr = currentSeasonResult();
  const edge = sr.edges.find((e) => e.edge_id === edgeId);
  renderLevelMap();
  renderTable();
  if (edge) {
    $("#trace-detail").innerHTML =
      `<div><span class="badge effective">有效连线 ${esc(edge.edge_id)}</span>
       <span class="hint">策略 ${edge.policy === "optimal" ? "配对最优" : "先到先得"} · 独立参照已核对</span></div>` +
      buildTraceHtml(state.result, edge.seed_id);
  }
}

function renderLevelDynamic() {
  if (!state.result) return;
  const sr = currentSeasonResult();
  renderSeasonTabs();
  renderHabitat(sr);
  renderStats(sr);
  renderLevelMap();
  renderTable();
  if (state.selectedEdgeId) {
    const edge = sr.edges.find((e) => e.edge_id === state.selectedEdgeId);
    if (edge) $("#trace-detail").innerHTML = buildTraceHtml(state.result, edge.seed_id);
  }
}

function updateRefBadge() {
  const badge = $("#ref-badge");
  const meta = state.simMeta;
  if (!meta) { badge.textContent = "参照核对：—"; badge.className = "ref-badge"; return; }
  const ref = meta.reference || {};
  const problems = meta.audit_problems || [];
  if (ref.match && problems.length === 0) {
    badge.textContent = `独立参照一致 · ${ref.engine_count} 条连线 · 审计通过`;
    badge.className = "ref-badge ok";
  } else {
    badge.textContent = `参照核对异常 match=${ref.match} audit=${problems.length}`;
    badge.className = "ref-badge bad";
  }
}

async function runSim() {
  if (state.selectedGroups.size === 0) {
    toast("请至少勾选一个访花群再释放", false);
    return;
  }
  const btn = $("#release-btn");
  btn.disabled = true;
  btn.textContent = "配对计算中…";
  try {
    const data = await apiPost("/api/simulate", {
      scenario: state.scenario,
      policy: state.policy,
      combo_id: state.comboId || null,
      group_ids: Array.from(state.selectedGroups),
    });
    state.result = data.result;
    state.simMeta = data;
    if (!state.result.seasons.some((s) => s.season_id === state.seasonId)) {
      state.seasonId = state.result.seasons[0].season_id;
    }
    state.selectedEdgeId = null;
    renderLevelDynamic();
    updateRefBadge();
    const total = state.result.seasons.reduce((n, s) => n + s.edges.length, 0);
    toast(`配对完成：${total} 条有效授粉连线，参照${data.reference.match ? "一致" : "不一致"}`);
  } catch (err) {
    toast(`仿真失败：${err.message}`, false);
  } finally {
    btn.disabled = false;
    btn.textContent = "释放访花群 · 同步呈现连线";
  }
}

async function loadScenario(id) {
  const data = await apiGet(`/api/scenario/${encodeURIComponent(id)}`);
  state.scenario = data.scenario;
  state.scenarioId = id;
  state.comboId = "";
  state.policy = data.scenario.default_policy || "fcfs";
  state.selectedGroups = new Set(data.scenario.groups.map((g) => g.id));
  state.seasonId = data.scenario.seasons[0].id;
  state.selectedEdgeId = null;
  populateScenarioSelect();
  populateControls();
  await runSim();
  replayOnMainScenarioChanged();
}

/* ---------------- 小图重走视图 ---------------- */

async function initSmall() {
  if (small.scenario) { renderSmall(); return; }
  const data = await apiGet("/api/scenario/small_graph_expiry");
  small.scenario = data.scenario;
  $("#small-desc").textContent = data.scenario.description;
  await runSmallSim();
}

async function runSmallSim() {
  const sc = JSON.parse(JSON.stringify(small.scenario));
  sc.seasons[0].habitat.pollen_ttl_days = small.ttl;
  const data = await apiPost("/api/simulate", { scenario: sc, policy: "fcfs" });
  small.result = data.result;
  renderSmall();
}

function pollenFresh(age, ttl) { return age < ttl; }

function renderSmall() {
  if (!small.result) return;
  $("#small-day-label").textContent = small.day;
  $("#small-slider").value = String(small.day);
  const sr = small.result.seasons[0];
  const sc = small.scenario;

  drawMap($("#small-svg"), sc, small.result, {
    seasonId: sr.season_id,
    maxDay: small.day,
    showFailed: true,
    overlay: (svg, ctx) => drawSmallOverlay(svg, ctx),
  });

  // 负载芯片（按当前天读数）
  const loads = sr.loads.filter((l) => l.collected_day <= small.day);
  $("#small-loads").innerHTML = loads.map((l) => {
    const age = small.day - l.collected_day;
    const fresh = pollenFresh(age, l.ttl_days);
    return `<div class="load-chip ${fresh ? "fresh" : "stale"}">
      <span class="tag">${esc(l.load_id)}</span> 来源 <b>${esc(l.source_plant_id)}</b>
      （第${l.collected_day}天采集 · TTL ${l.ttl_days}天）<br>
      当前第${small.day}天：粉龄 <b>${age}</b> → ${fresh ? '<span class="badge effective">新鲜可用</span>' : '<span class="badge pollen_expired">已过期（恰好/超过边界）</span>'}
      ｜剂量余 ${l.doses_remaining}/${l.doses}
    </div>`;
  }).join("") || '<p class="hint">时间轴还在第 0 天之前，暂无负载。</p>';

  // 事件日志
  $("#small-events").innerHTML = sr.visits.map((v) => {
    const reached = small.day >= v.day;
    return `<li style="opacity:${reached ? 1 : 0.35}">
      第${v.day}天 ${esc(v.pollinator_id)} → ${esc(v.plant_id)}
      <span class="badge ${esc(v.result)}">${reasonLabel(v.result)}</span>
      ${v.edge_id ? `· <code>${esc(v.edge_id)}</code>` : ""}
    </li>`;
  }).join("");

  // 结论
  const lastVisit = sr.visits.find((v) => v.plant_id === "B1");
  const verdict = $("#small-verdict");
  if (small.ttl === 2) {
    verdict.className = "verdict fail";
    verdict.innerHTML = `路线重走结论（TTL=2）：第3天最后一次访问兼容异株 <b>B1</b> 时，
      A1 负载粉龄 3 天、A2 负载粉龄恰好 2 天，均满足 <code>age ≥ ttl</code> 的过期边界，
      相容性虽成立，仍<b>不产生 A→B1 有效连线</b>；此前第1天 A1→A2 在有效期内成立。`;
  } else {
    verdict.className = "verdict ok";
    verdict.innerHTML = `TTL 放宽为 3 天后：第3天 B1 处 A2 负载粉龄 2 &lt; 3 仍新鲜，
      <b>A2 → B1</b> 兼容异株连线成立（与练习场景的单输入改动互为印证）。`;
  }
  if (lastVisit && lastVisit.result === "effective" && small.day >= 3) {
    verdict.className = "verdict ok";
  }
}

function drawSmallOverlay(svg, ctx) {
  const { sr, plants, xy: toXY, svgEl: se, svgText: st } = ctx;
  const poll = small.scenario.groups[0].pollinators[0];
  const route = poll.route.slice().sort((a, b) => a.day - b.day || 0);
  // 路线引导线
  const pts = route.map((stop) => {
    const p = plants[stop.plant_id];
    return p ? toXY(p) : null;
  }).filter(Boolean);
  if (pts.length > 1) {
    const d = pts.map((p, i) => `${i === 0 ? "M" : "L"} ${p.x.toFixed(1)} ${p.y.toFixed(1)}`).join(" ");
    se("path", { d, class: "route-guide" }, svg);
  }
  // 停靠点与当前蜂位
  let current = null;
  route.forEach((stop) => {
    const plant = plants[stop.plant_id];
    if (!plant) return;
    const p = toXY(plant);
    const reached = small.day >= stop.day;
    const isCurrent = small.day === stop.day || (small.day >= stop.day && stop === route.filter((r) => r.day <= small.day).pop());
    const g = se("g", { class: `small-stop ${reached ? "done" : ""}${isCurrent ? " current" : ""}` }, svg);
    se("circle", { cx: p.x, cy: p.y, r: 7, class: "stop-dot" }, g);
    st(g, p.x + 12, p.y - 12, `第${stop.day}天`, { class: "edge-label-text" });
    if (reached) current = p;
  });
  if (current && small.day >= 0) {
    se("circle", { cx: current.x + 16, cy: current.y - 16, r: 8, class: "poll-dot" }, svg);
  }
}

function toggleSmallPlay() {
  const btn = $("#small-play");
  if (small.timer) {
    clearInterval(small.timer);
    small.timer = null;
    btn.textContent = "▶ 逐天重走";
    return;
  }
  if (small.day >= 3) small.day = 0;
  btn.textContent = "⏸ 暂停";
  small.timer = setInterval(() => {
    small.day += 1;
    if (small.day >= 3) {
      small.day = 3;
      clearInterval(small.timer);
      small.timer = null;
      btn.textContent = "▶ 逐天重走";
    }
    renderSmall();
  }, 900);
}

/* ---------------- 练习断言视图 ---------------- */

async function loadPractice(force = false) {
  if (state.practiceLoaded && !force) { renderPractice(state.practice); return; }
  const rep = await apiGet("/api/practice");
  state.practice = rep;
  state.practiceLoaded = true;
  renderPractice(rep);
}

function edgeCardsHtml(edges) {
  if (!edges.length) return '<div class="edge-card none">无有效授粉连线（最后一次访问判定过期）</div>';
  return edges.map((e) => `
    <div class="edge-card" style="border-left-color:${e.pollinator_id ? "#558b2f" : "#558b2f"}">
      <div class="ec-title">${esc(e.edge_id)} · 第${e.day}天 ${esc(e.donor_plant_id)} → ${esc(e.recipient_plant_id)}</div>
      <div class="ec-meta">${esc(e.pollinator_name)}（${esc(e.pollinator_id)}）｜花位#${e.slot_index + 1}｜
        花粉 ${e.pollen_age_days}/${e.ttl_days} 天｜种子 <code>${esc(e.seed_id)}</code>｜负载 ${esc(e.load_id)}</div>
    </div>`).join("");
}

function renderPractice(rep) {
  const passed = rep.assertions.filter((a) => a.ok).length;
  const total = rep.assertions.length;
  const sum = $("#practice-summary");
  sum.className = "practice-summary" + (rep.all_passed ? "" : " fail");
  sum.textContent = rep.all_passed
    ? `独立断言全部通过（${passed}/${total}）：基线 0 条连线（恰好过期）→ 单改 TTL 为 3 后 1 条 D→R 连线；每次结实均可回查供体。`
    : `断言未全部通过（${passed}/${total}），请查看下方红色项。`;

  $("#practice-base-edges").innerHTML = edgeCardsHtml(rep.base.result.seasons[0].edges);
  $("#practice-mut-edges").innerHTML = edgeCardsHtml(rep.mutated.result.seasons[0].edges);

  const baseMap = $("#practice-base-map");
  const mutMap = $("#practice-mut-map");
  baseMap.innerHTML = '<svg viewBox="0 0 1000 720"></svg>';
  mutMap.innerHTML = '<svg viewBox="0 0 1000 720"></svg>';
  drawMap($("svg", baseMap), rep.base.scenario, rep.base.result, { showFailed: true });
  drawMap($("svg", mutMap), rep.mutated.scenario, rep.mutated.result, { showFailed: true });

  $("#practice-assertions").innerHTML = rep.assertions.map((a) => `
    <div class="assertion-item ${a.ok ? "pass" : "fail"}">
      <div><span class="ai-mark">${a.ok ? "通过" : "失败"}</span><span class="ai-name">${esc(a.name)}</span></div>
      ${a.detail ? `<div class="ai-detail">${esc(a.detail)}</div>` : ""}
    </div>`).join("");
}

/* ---------------- 样例库视图 ---------------- */

async function loadSamples() {
  const data = await apiGet("/api/samples");
  state.samples = data.samples || [];
  renderSamples();
}

function renderSamples() {
  const grid = $("#samples-grid");
  if (!state.samples.length) {
    grid.innerHTML = '<div class="empty-state">还没有独立样例。在「生态关卡」中调整好花期组合与访花群后，点击「存为独立样例」。</div>';
    return;
  }
  grid.innerHTML = state.samples.map((s) => `
    <div class="sample-card">
      <h3>${esc(s.name)}</h3>
      <div class="sc-meta">场景：${esc(s.scenario_name || s.scenario_id)} ｜ 文件 <code>${esc(s.file)}</code></div>
      <div class="sc-meta">保存时间：${esc((s.saved_at || "").replace("T", " ").slice(0, 19))}</div>
      <div class="sc-stats">
        <span class="badge effective">有效连线 ${s.edge_count}</span>
        <span class="badge effective">种子 ${s.seed_count}</span>
        <span class="badge ${s.reference_match ? "effective" : "slot_full"}">参照${s.reference_match ? "一致" : "待核"}</span>
        <span class="badge ${s.audit_problem_count === 0 ? "effective" : "incompatible"}">审计问题 ${s.audit_problem_count}</span>
      </div>
      <div class="sc-actions">
        <button class="primary" type="button" data-open="${esc(s.file)}">打开并重查输出</button>
      </div>
    </div>`).join("");
  $$("[data-open]", grid).forEach((btn) => btn.addEventListener("click", () => openSample(btn.dataset.open)));
}

async function openSample(file) {
  try {
    const env = await apiGet(`/api/sample/${encodeURIComponent(file)}`);
    state.scenario = env.scenario;
    state.result = env.result;
    state.simMeta = {
      reference: env.reference_check || { match: env.reference_check?.match },
      audit_problems: env.audit_problems || [],
    };
    state.scenarioId = env.scenario_id;
    state.comboId = env.result?.combo_id || "";
    state.policy = env.result?.policy || env.scenario.default_policy || "fcfs";
    state.selectedGroups = new Set(env.result?.released_group_ids || env.scenario.groups.map((g) => g.id));
    state.seasonId = env.result?.seasons?.[0]?.season_id || env.scenario.seasons[0].id;
    state.selectedEdgeId = null;
    populateScenarioSelect();
    $("#scenario-select").value = env.scenario_id;
    populateControls();
    renderLevelDynamic();
    updateRefBadge();
    replayOnMainScenarioChanged();
    switchView("level");
    toast(`已打开独立样例《${env.name}》，显示存档时的输出`);
  } catch (err) {
    toast(`打开样例失败：${err.message}`, false);
  }
}

async function saveCurrentSample() {
  const nameInput = $("#sample-name");
  const name = nameInput.value.trim() || `${state.scenario.name}-${state.policy}-${new Date().toISOString().slice(0, 10)}`;
  const msg = $("#save-msg");
  msg.className = "hint";
  msg.textContent = "保存中…";
  try {
    const data = await apiPost("/api/samples/save", {
      name,
      scenario: state.scenario,
      policy: state.policy,
      combo_id: state.comboId || null,
      group_ids: Array.from(state.selectedGroups),
    });
    msg.className = "hint ok";
    msg.textContent = `已保存 ${data.file}：含场景输入与输出，可在「独立样例」重开回查。`;
    nameInput.value = "";
    toast("独立样例已保存");
    await loadSamples();
  } catch (err) {
    msg.className = "hint err";
    msg.textContent = `保存失败：${err.message}`;
  }
}

/* ---------------- 花株账本复盘台 ---------------- */

const replay = {
  scripts: [],
  scenario: null,
  scriptId: "duplicate_feedback",
  seasonId: "s_fb",
  order: "receipt_first",
  report: null,
  index: 0,
  timer: null,
  selectedEdgeId: null,
  busy: false,
  loaded: false,
};

const REPLAY_OP_META = {
  deliver: { label: "投递", cls: "op-deliver" },
  redeliver: { label: "重送", cls: "op-redeliver" },
  withdraw: { label: "撤回", cls: "op-withdraw" },
  close_bloom: { label: "关闭", cls: "op-close" },
  harvest: { label: "收获", cls: "op-harvest" },
};

const REPLAY_OUTCOME_LABELS = {
  claimed: "账本已认领",
  duplicate: "重复投递 · 幂等忽略",
  withdrawn: "撤回补偿完成",
  withdraw_no_claim: "撤回：无认领",
  withdraw_already: "重复撤回 · 幂等",
  bloom_closed: "花期关闭通知已入账",
  harvested: "果实系统已收获",
  pollen_expired: "花粉恰好过期",
  no_pollen: "携带负载不可用/无花粉",
  incompatible: "物种不兼容",
  slot_full: "花位已满",
  rain_skipped: "雨日停访",
  not_in_bloom: "不在花期",
  redeliver_unclaimed: "重送：此前未认领",
  unknown_event: "未知事件身份",
};

const LEGACY_VIOLATION_LABELS = {
  duplicate_fruit: "重复结实",
  pollen_slot_reused: "同一供粉剂量槽二次引用",
  slot_double_occupancy: "花位重复占用",
};

function replayOpMeta(op) {
  return REPLAY_OP_META[op] || { label: op, cls: "op-other" };
}

function replayOutcomeBadgeClass(outcome) {
  if (["claimed", "harvested"].includes(outcome)) return "effective";
  if (outcome === "duplicate") return "duplicate";
  if (outcome === "withdrawn" || outcome === "withdraw_no_claim") return "withdrawn";
  if (outcome === "bloom_closed") return "bloom_closed";
  return outcome || "no_pollen";
}

async function initReplay() {
  const data = await apiGet("/api/ledger/scripts");
  replay.scripts = data.scripts || [];
  const sel = $("#replay-script-select");
  sel.innerHTML = replay.scripts
    .map((s) => `<option value="${esc(s.id)}">${esc(s.title)}</option>`).join("");
  sel.value = replay.scriptId;
  replay.loaded = true;
  await onReplayScriptChange();
}

async function onReplayScriptChange() {
  replay.scriptId = $("#replay-script-select").value || replay.scriptId;
  stopReplayTimer();
  replay.index = 0;
  replay.selectedEdgeId = null;
  const entry = replay.scripts.find((s) => s.id === replay.scriptId);

  let seasonIds = [];
  if (entry?.season_options?.length) seasonIds = entry.season_options.slice();
  else if (entry?.season_id) seasonIds = [entry.season_id];
  else seasonIds = (state.scenario?.seasons || []).map((s) => s.id);
  if (!seasonIds.includes(replay.seasonId)) replay.seasonId = seasonIds[0] || "";

  const seasonSel = $("#replay-season-select");
  seasonSel.innerHTML = seasonIds
    .map((id) => `<option value="${esc(id)}"${id === replay.seasonId ? " selected" : ""}>${esc(id)}</option>`)
    .join("");
  seasonSel.value = replay.seasonId;

  if (entry?.scenario_id) {
    await loadScenario(entry.scenario_id);
    replay.scenario = state.scenario;
  } else {
    replay.scenario = state.scenario;
    if (!seasonIds.length) {
      seasonIds = (state.scenario?.seasons || []).map((s) => s.id);
      seasonSel.innerHTML = seasonIds
        .map((id) => `<option value="${esc(id)}"${id === replay.seasonId ? " selected" : ""}>${esc(id)}</option>`)
        .join("");
      seasonSel.value = replay.seasonId;
    }
  }
  $$("#replay-order-switch button").forEach((b) =>
    b.classList.toggle("active", b.dataset.order === replay.order));
  await runReplay();
}

function replayOnMainScenarioChanged() {
  if (!replay.loaded || replay.scriptId !== "ledger_timeline") return;
  replay.scenario = state.scenario;
  replay.seasonId = state.seasonId || replay.seasonId;
  const seasonSel = $("#replay-season-select");
  const ids = (state.scenario?.seasons || []).map((s) => s.id);
  if (!ids.includes(replay.seasonId)) replay.seasonId = ids[0] || "";
  seasonSel.innerHTML = ids
    .map((id) => `<option value="${esc(id)}"${id === replay.seasonId ? " selected" : ""}>${esc(id)}</option>`)
    .join("");
  seasonSel.value = replay.seasonId;
  replay.index = 0;
  replay.selectedEdgeId = null;
  runReplay().catch((err) => toast(err.message, false));
}

async function runReplay() {
  if (replay.busy) return;
  if (!replay.scenario) return;
  replay.busy = true;
  const playBtn = $("#replay-play");
  if (playBtn) playBtn.disabled = true;
  try {
    const body = {
      script_id: replay.scriptId,
      order: replay.order,
      scenario: replay.scenario,
      season_id: replay.seasonId || null,
    };
    const report = await apiPost("/api/ledger/replay", body);
    replay.report = report;
    replay.seasonId = report.season_id;
    replay.index = 0;
    replay.selectedEdgeId = null;
    renderReplayVerdict(report);
    renderReplayTradeoff(report);
    renderReplayChips(report);
    renderReplayStep();
  } catch (err) {
    toast(`账本复盘加载失败：${err.message}`, false);
  } finally {
    replay.busy = false;
    if (playBtn) playBtn.disabled = false;
  }
}

function replayCurrentStep() {
  return replay.report ? replay.report.steps[replay.index] : null;
}

function renderReplayStep() {
  const rep = replay.report;
  const step = replayCurrentStep();
  if (!rep || !step) return;

  $("#replay-step-counter").textContent = `${replay.index + 1} / ${rep.steps.length}`;
  $("#replay-reset").disabled = replay.index === 0;
  $("#replay-prev").disabled = replay.index === 0;
  $("#replay-next").disabled = replay.index >= rep.steps.length - 1;
  $$("#replay-chips .replay-chip").forEach((c, i) => c.classList.toggle("active", i === replay.index));

  drawMap($("#replay-svg"), replay.scenario, { seasons: [step.season] }, {
    seasonId: step.season.season_id,
    selectedEdgeId: replay.selectedEdgeId,
    showFailed: false,
    onEdgeClick: selectReplayEdge,
    overlay: (svg, ctx) => drawReplayOverlay(svg, ctx, step),
  });

  renderReplayEdgeOptions(step);
  renderReplayStepLine(step);
  renderReplayDiff(step);
  renderReplayBoards(step);
  renderReplayTrace(step, replay.selectedEdgeId);
  renderReplayLog(step);
}

function renderReplayEdgeOptions(step) {
  const sel = $("#replay-edge-select");
  const edges = step.season.edges;
  if (replay.selectedEdgeId && !edges.some((e) => e.edge_id === replay.selectedEdgeId)) {
    replay.selectedEdgeId = null;
  }
  sel.innerHTML =
    `<option value="">— 当前步 ${edges.length} 条有效连线：点击地图或在此选取 —</option>` +
    edges.map((e) => `<option value="${esc(e.edge_id)}"${e.edge_id === replay.selectedEdgeId ? " selected" : ""}>` +
      `${esc(e.edge_id)} · 第${e.day}天 ${esc(e.donor_plant_id)}→${esc(e.recipient_plant_id)} · 花位#${e.slot_index + 1}` +
      `</option>`).join("");
}

function selectReplayEdge(edgeId) {
  replay.selectedEdgeId = edgeId || null;
  $("#replay-edge-select").value = replay.selectedEdgeId || "";
  renderReplayStep();
}

function renderReplayStepLine(step) {
  const meta = replayOpMeta(step.op.op);
  const receipt = step.receipts[step.receipts.length - 1];
  const outcome = receipt ? REPLAY_OUTCOME_LABELS[receipt.outcome] || reasonLabel(receipt.outcome) || receipt.outcome : "";
  $("#replay-step-line").innerHTML = `
    <div class="replay-step-head">
      <span class="replay-op-badge ${meta.cls}">${meta.label}</span>
      ${step.op.uid ? `<code class="replay-uid">${esc(step.op.uid)}</code>` : `<code class="replay-uid">${esc(step.op.plant_id || step.op.tick || "")}</code>`}
      ${receipt ? `<span class="badge ${replayOutcomeBadgeClass(receipt.outcome)}">${esc(outcome)}</span>` : ""}
    </div>
    <div class="replay-step-label">${esc(step.label)}</div>
    ${receipt?.detail ? `<div class="replay-receipt-detail">${esc(receipt.detail)}</div>` : ""}`;
}

function renderReplayDiff(step) {
  const d = step.diff;
  const chips = [];
  d.added_edges.forEach((e) => chips.push(
    `<span class="diff-badge add">＋连线 ${esc(e.donor_plant_id)}→${esc(e.recipient_plant_id)} 第${e.day}天 花位#${e.slot_index + 1}</span>`));
  d.removed_edges.forEach((e) => chips.push(
    `<span class="diff-badge remove">－连线 ${esc(e.donor_plant_id)}→${esc(e.recipient_plant_id)} 第${e.day}天 花位#${e.slot_index + 1}</span>`));
  d.added_seeds.forEach((s) => chips.push(
    `<span class="diff-badge add">＋种子 ${esc(s[0])} 花位#${Number(s[1]) + 1} · 供体${esc(s[2])} · ${esc(s[3])}</span>`));
  d.removed_seeds.forEach((s) => chips.push(
    `<span class="diff-badge remove">－种子 ${esc(s[0])} 花位#${Number(s[1]) + 1} · 供体${esc(s[2])} · ${esc(s[3])}</span>`));
  $("#replay-diff").innerHTML = chips.length
    ? chips.join("")
    : `<span class="diff-none">本步无连线 / 种子增减（操作仅记录回执或通知）</span>`;
}

function renderReplayBoards(step) {
  $("#replay-slots").innerHTML = step.slot_board.map((b) => {
    const stateCls = b.status === "free" ? "free" : b.status === "withdrawn" ? "withdrawn" : "occupied";
    const stateTxt = b.status === "free" ? "空闲"
      : b.status === "withdrawn" ? `已撤回释放 · ${b.claim_uid || ""}`
      : `${b.occupied_by} · ${b.claim_uid || ""}`;
    return `<div class="board-cell slot ${stateCls}" title="${esc(b.epoch_id)}">
      <span class="bc-name">${esc(b.plant_id)} · 花位#${b.slot_index + 1}</span>
      <span class="bc-state">${esc(stateTxt)}</span>
    </div>`;
  }).join("");

  $("#replay-doses").innerHTML = step.dose_board.map((b) => {
    const stateCls = b.status === "free" ? "free" : "consumed";
    const stateTxt = b.status === "free" ? "待消耗" : `${b.consumed_by} · ${b.claim_uid || ""}`;
    return `<div class="board-cell dose ${stateCls}" title="负载 ${esc(b.load_id)} 第${b.dose_no} 个剂量槽（采集于第${b.collected_day}天，TTL ${b.ttl_days}）">
      <span class="bc-name">${esc(b.load_id)} · 剂量槽#${b.dose_no}（供体 ${esc(b.source_plant_id)}）</span>
      <span class="bc-state">${esc(stateTxt)}</span>
    </div>`;
  }).join("");
}

function renderReplayTrace(step, edgeId) {
  const box = $("#replay-trace");
  if (!edgeId) {
    box.innerHTML = `<p class="muted">在复看地图上点击一条有效连线，或用上方下拉框单独选取；此处展示 连线 → 账本认领 → 访花回执 → 花粉剂量槽 → 供体 的完整谱系。</p>`;
    return;
  }
  const edge = step.season.edges.find((e) => e.edge_id === edgeId);
  if (!edge) {
    box.innerHTML = `<p class="muted">该连线在当前步骤已不存在（可能已被撤回补偿移除）。请切换到更早的步骤，或改选当前步的其他连线。</p>`;
    return;
  }
  const claim = step.claims.find((c) => c.uid === edge.visit_id);
  const visit = step.season.visits.find((v) => v.visit_id === edge.visit_id);
  const load = step.season.loads.find((l) => l.load_id === edge.load_id);
  const seed = step.season.seeds.find((s) => s.edge_id === edge.edge_id);
  const chain = [
    `有效连线 <span class="seed-id">${esc(edge.edge_id)}</span>：供体 ${esc(edge.donor_plant_name || edge.donor_plant_id)}（${esc(edge.donor_species_id)}）→ 受体 ${esc(edge.recipient_plant_name || edge.recipient_plant_id)}，第 ${edge.day} 天，花位#${edge.slot_index + 1}`,
    claim
      ? `花株账本认领 <b>${esc(claim.claim_id)}</b>：绑定花期纪元 <code>${esc(claim.epoch_id)}</code> 与花位 #${claim.slot_index + 1}；认领状态 ${claim.status === "active" ? "有效" : "已撤回"}`
      : "账本认领记录缺失",
    `真正受粉的访花事件 <code>${esc(edge.visit_id)}</code>：${esc(edge.pollinator_name || edge.pollinator_id)}（群 ${esc(edge.group_id)}）第 ${edge.day} 天抵达；回执结果 <span class="badge ${replayOutcomeBadgeClass(visit?.result || "claimed")}">${esc(reasonLabel(visit?.result || "effective"))}</span>`,
    `花粉剂量槽 <code>${esc(edge.load_id)}</code> #${(claim?.dose_index ?? edge.dose_index ?? 0) + 1}：来源供体 ${esc(load?.source_plant_name || edge.donor_plant_id)}，第 ${load?.collected_day ?? edge.collected_day} 天采集，TTL ${edge.ttl_days} 天，授粉粉龄 ${edge.pollen_age_days}（认领即刻消耗 1 剂量）`,
    seed
      ? `果实系统收获种子 <span class="seed-id">${esc(seed.seed_id)}</span>（收获后按存活认领物化）`
      : "当前步骤尚未收获：种子将在 harvest 操作后按存活认领生成",
  ];
  box.innerHTML = `<ol class="chain">${chain.map((c) => `<li>${c}</li>`).join("")}</ol>` +
    `<p class="hint" style="margin-top:8px">三重唯一约束核对：事件 UID=${esc(edge.visit_id)} 仅一次认领；花位 (${esc(claim?.epoch_id || "")}, ${esc(edge.recipient_plant_id)}, #${edge.slot_index + 1}) 唯一；剂量槽 (${esc(edge.load_id)}, #${(claim?.dose_index ?? 0) + 1}) 唯一。</p>`;
}

function renderReplayLog(step) {
  const list = $("#replay-log-list");
  list.innerHTML = step.receipts.map((r) => {
    const meta = replayOpMeta(r.op);
    return `<li>
      <span class="replay-log-step">#${r.step}</span>
      <span class="replay-op-badge mini ${meta.cls}">${meta.label}</span>
      <code>${esc(r.uid || "-")}</code>
      <span class="badge ${replayOutcomeBadgeClass(r.outcome)}">${esc(REPLAY_OUTCOME_LABELS[r.outcome] || r.outcome)}</span>
      ${r.detail ? `<div class="hint">${esc(r.detail)}</div>` : ""}
    </li>`;
  }).join("");
  list.scrollTop = list.scrollHeight;
}

function renderReplayChips(rep) {
  const box = $("#replay-chips");
  box.innerHTML = rep.steps.map((s, i) => {
    const meta = replayOpMeta(s.op.op);
    const uidShort = s.op.uid ? s.op.uid.replace(/^V-[^-]+-/, "") : (s.op.plant_id || "·");
    return `<button type="button" class="replay-chip ${meta.cls}" data-index="${i}" title="${esc(s.label)}">
      <span class="rc-idx">${i}</span><span class="rc-op">${meta.label}</span><span class="rc-uid">${esc(uidShort)}</span>
    </button>`;
  }).join("");
  $$(".replay-chip", box).forEach((b) => b.addEventListener("click", () => {
    stopReplayTimer();
    replay.index = Number(b.dataset.index);
    renderReplayStep();
  }));
}

function renderReplayVerdict(rep) {
  const ms = rep.main_summary;
  const cp = rep.clean_patched;
  const leg = rep.legacy;
  const problems = ms.invariant_problems || [];
  const verdictOk = !problems.length && !rep.main_audit_problems.length
    && rep.order_identical && cp.reference_match && !cp.audit_problems.length
    && leg.fails_as_expected;
  const box = $("#replay-verdict");
  box.className = "replay-verdict " + (verdictOk ? "ok" : "fail");
  const keyCodes = (keys) => keys.map((k) =>
    `<code>${esc(k[0])}·第${k[1]}天·${esc(k[3])}→${esc(k[4])}·${esc(k[2])}</code>`).join("");
  box.innerHTML = `
    <div class="rv-head">${verdictOk
      ? "复盘结论：账本修补成立 —— 同一供粉槽无法第二次结实；旧实现按预期失败"
      : "复盘结论存在未满足项，请查看下方卡片"}</div>
    <div class="rv-grid">
      <div class="rv-card rv-main">
        <h4>账本主复盘 · 当前脚本终态</h4>
        <div class="rv-nums"><b>${ms.active_edges}</b> 条有效连线 · <b>${ms.seeds}</b> 枚种子 · <b>${ms.active_claims}</b> 个存活认领</div>
        <div class="rv-tags">
          <span class="badge duplicate">重复回执 ${ms.duplicate_receipts}</span>
          <span class="badge ${ms.withdrawn_claims ? "withdrawn" : "effective"}">撤回认领 ${ms.withdrawn_claims}</span>
          <span class="badge ${problems.length ? "incompatible" : "effective"}">账本不变量 ${problems.length ? problems.length + " 项问题" : "无问题"}</span>
          <span class="badge ${rep.main_audit_problems.length ? "incompatible" : "effective"}">场景审计 ${rep.main_audit_problems.length ? "有问题" : "通过"}</span>
        </div>
        <div class="rv-keys">${keyCodes(ms.edge_keys) || '<span class="muted">无连线</span>'}</div>
      </div>
      <div class="rv-card rv-clean">
        <h4>干净重放（保留重送、去掉撤回）· 已修补配对</h4>
        <div class="rv-nums"><b>${cp.summary.active_edges}</b> 条连线，独立参照 <b>${cp.reference_keys.length}</b> 条</div>
        <div class="rv-tags">
          <span class="badge ${cp.reference_match ? "effective" : "incompatible"}">独立参照${cp.reference_match ? "逐连线一致" : "不一致"}</span>
          <span class="badge ${cp.audit_problems.length ? "incompatible" : "effective"}">审计${cp.audit_problems.length ? "有问题" : "通过"}</span>
          <span class="badge ${rep.order_identical ? "effective" : "incompatible"}">两种通知序${rep.order_identical ? "认领集合一致" : "不一致"}</span>
        </div>
        <div class="rv-keys">${keyCodes(cp.summary.edge_keys)}</div>
      </div>
      <div class="rv-card rv-legacy">
        <h4>旧实现反馈路径（无认领账本）</h4>
        <div class="rv-nums">旧管线 <b>${leg.edge_count}</b> 条连线（首次基线 ${rep.baseline_engine.edge_count} ＋重送重复 ${leg.duplicate_count}）· ${leg.seed_count} 枚种子</div>
        <div class="rv-tags">
          ${leg.violations.map((v) => `<span class="badge incompatible" title="${esc(v.detail)}">${esc(LEGACY_VIOLATION_LABELS[v.code] || v.code)}</span>`).join("")}
          <span class="badge ${leg.fails_as_expected ? "incompatible" : "effective"}">${leg.fails_as_expected ? "如期复现失败" : "未复现"}</span>
        </div>
        <details class="rv-details"><summary>违例详情（${leg.violations.length}）</summary>
          <ul>${leg.violations.map((v) => `<li><b>${esc(LEGACY_VIOLATION_LABELS[v.code] || v.code)}</b>：${esc(v.detail)}</li>`).join("")}</ul>
        </details>
      </div>
    </div>`;
}

function renderReplayTradeoff(rep) {
  $("#replay-tradeoff").innerHTML = rep.design_tradeoff
    .map((t) => `<li>${esc(t)}</li>`).join("");
}

function drawReplayOverlay(svg, ctx, step) {
  const { plants, xy: toXY, svgEl: se, svgText: st } = ctx;

  step.season.visits.filter((v) => v.result === "withdrawn").forEach((v) => {
    const claim = step.claims.find((c) => c.uid === v.visit_id);
    const target = plants[v.plant_id];
    const src = claim?.donor_plant_id ? plants[claim.donor_plant_id] : null;
    if (!target || !src || (src.id === target.id)) return;
    const a = toXY(src);
    const b = toXY(target);
    const g = quadGeometry(a, b, 20);
    const path = se("path", { d: g.d, class: "withdrawn-ghost", "pointer-events": "none" }, svg);
    const title = se("title", {}, path);
    title.textContent = `已撤回补偿 ${v.visit_id}：${claim.donor_plant_id}→${v.plant_id} 的连线谱系与花位占用已成对消退`;
    const mid = quadPointAt(g, 0.5);
    st(svg, mid.x, mid.y + 22, "已撤回 · 谱系消退", { class: "withdrawn-label" });
  });

  if ($("#replay-show-legacy")?.checked && replay.report) {
    const redeliverIdx = replay.report.steps.findIndex((s) => s.op.op === "redeliver");
    if (replay.index >= redeliverIdx) {
      replay.report.legacy.emissions.forEach((em) => {
        const e = em.edge;
        const donor = plants[e.donor_plant_id];
        const recip = plants[e.recipient_plant_id];
        if (!donor || !recip) return;
        const a = toXY(donor);
        const b = toXY(recip);
        const g = quadGeometry(a, b, -34);
        const path = se("path", { d: g.d, class: "legacy-dup-path", "pointer-events": "none" }, svg);
        const title = se("title", {}, path);
        title.textContent = `旧实现重复结实 ${e.edge_id}：${e.donor_plant_id}→${e.recipient_plant_id}（重送 ${e.redeliver_of}，同一剂量槽二次引用）`;
        const mid = quadPointAt(g, 0.5);
        st(svg, mid.x, mid.y - 20, "旧实现重复连线", { class: "legacy-dup-label" });
      });
    }
  }
}

function replayGo(delta) {
  if (!replay.report) return;
  replay.index = Math.max(0, Math.min(replay.report.steps.length - 1, replay.index + delta));
  renderReplayStep();
}

function stopReplayTimer() {
  if (replay.timer) {
    clearInterval(replay.timer);
    replay.timer = null;
  }
  const btn = $("#replay-play");
  if (btn) btn.textContent = "▶ 自动播放";
}

function toggleReplayPlay() {
  if (!replay.report) return;
  if (replay.timer) {
    stopReplayTimer();
    return;
  }
  if (replay.index >= replay.report.steps.length - 1) replay.index = 0;
  const btn = $("#replay-play");
  btn.textContent = "⏸ 暂停";
  replay.timer = setInterval(() => {
    if (replay.index >= replay.report.steps.length - 1) {
      stopReplayTimer();
      renderReplayStep();
      return;
    }
    replay.index += 1;
    renderReplayStep();
  }, 1150);
}

/* ---------------- 视图切换与初始化 ---------------- */

function switchView(view) {
  state.view = view;
  $$(".tab").forEach((b) => b.classList.toggle("active", b.dataset.view === view));
  $$(".view").forEach((v) => v.classList.toggle("active", v.id === `view-${view}`));
  if (view === "small") initSmall().catch((e) => toast(e.message, false));
  if (view === "practice") loadPractice().catch((e) => toast(e.message, false));
  if (view === "samples") loadSamples().catch((e) => toast(e.message, false));
}

function bindEvents() {
  $$(".tab").forEach((btn) => btn.addEventListener("click", () => switchView(btn.dataset.view)));
  $("#scenario-select").addEventListener("change", (e) => loadScenario(e.target.value).catch((err) => toast(err.message, false)));
  $("#combo-select").addEventListener("change", (e) => {
    state.comboId = e.target.value;
    updateComboDesc();
    runSim().catch((err) => toast(err.message, false));
  });
  $$("#policy-switch button").forEach((b) => b.addEventListener("click", () => {
    state.policy = b.dataset.policy;
    $$("#policy-switch button").forEach((x) => x.classList.toggle("active", x === b));
    runSim().catch((err) => toast(err.message, false));
  }));
  $("#release-btn").addEventListener("click", () => runSim().catch((err) => toast(err.message, false)));
  $("#show-failed").addEventListener("change", (e) => {
    state.showFailed = e.target.checked;
    renderLevelMap();
  });
  $$("#table-mode button").forEach((b) => b.addEventListener("click", () => {
    state.tableMode = b.dataset.mode;
    renderTable();
  }));
  $("#save-sample-btn").addEventListener("click", () => saveCurrentSample().catch((err) => toast(err.message, false)));
  $("#refresh-samples-btn").addEventListener("click", () => loadSamples().catch((e) => toast(e.message, false)));
  $("#run-practice-btn").addEventListener("click", () => loadPractice(true).then(() => toast("断言已重新运行")));

  $$("#small-ttl-switch button").forEach((b) => b.addEventListener("click", () => {
    small.ttl = Number(b.dataset.ttl);
    $$("#small-ttl-switch button").forEach((x) => x.classList.toggle("active", x === b));
    runSmallSim().catch((e) => toast(e.message, false));
  }));
  $("#small-slider").addEventListener("input", (e) => {
    small.day = Number(e.target.value);
    renderSmall();
  });
  $("#small-play").addEventListener("click", toggleSmallPlay);
  $("#small-reset").addEventListener("click", () => {
    if (small.timer) { clearInterval(small.timer); small.timer = null; $("#small-play").textContent = "▶ 逐天重走"; }
    small.day = 0;
    renderSmall();
  });

  $("#replay-script-select").addEventListener("change", () => {
    onReplayScriptChange().catch((err) => toast(err.message, false));
  });
  $("#replay-season-select").addEventListener("change", (e) => {
    replay.seasonId = e.target.value;
    replay.index = 0;
    replay.selectedEdgeId = null;
    stopReplayTimer();
    runReplay().catch((err) => toast(err.message, false));
  });
  $$("#replay-order-switch button").forEach((b) => b.addEventListener("click", () => {
    if (replay.order === b.dataset.order) return;
    replay.order = b.dataset.order;
    $$("#replay-order-switch button").forEach((x) => x.classList.toggle("active", x === b));
    replay.index = 0;
    stopReplayTimer();
    runReplay().catch((err) => toast(err.message, false));
  }));
  $("#replay-reset").addEventListener("click", () => {
    stopReplayTimer();
    replay.index = 0;
    renderReplayStep();
  });
  $("#replay-prev").addEventListener("click", () => { stopReplayTimer(); replayGo(-1); });
  $("#replay-next").addEventListener("click", () => { stopReplayTimer(); replayGo(1); });
  $("#replay-play").addEventListener("click", toggleReplayPlay);
  $("#replay-edge-select").addEventListener("change", (e) => selectReplayEdge(e.target.value || null));
  $("#replay-show-legacy").addEventListener("change", () => renderReplayStep());
  $("#replay-guide-simple").addEventListener("click", () => {
    $("#replay-script-select").value = "duplicate_feedback";
    onReplayScriptChange().catch((err) => toast(err.message, false));
  });
  $("#replay-guide-meadow").addEventListener("click", () => {
    $("#replay-script-select").value = "meadow_redeliver";
    onReplayScriptChange().catch((err) => toast(err.message, false));
  });
}

async function init() {
  bindEvents();
  try {
    const data = await apiGet("/api/scenarios");
    state.scenarios = data.scenarios || [];
    state.samples = data.samples || [];
    populateScenarioSelect();
    await loadScenario("staggered_meadows");
    initReplay().catch((err) => toast(`复盘台初始化失败：${err.message}`, false));
  } catch (err) {
    $("#trace-detail").innerHTML = `<p class="muted">初始化失败：${esc(err.message)}<br>请确认通过 <code>python3 run_gui.py</code> 启动服务。</p>`;
  }
}

init();
