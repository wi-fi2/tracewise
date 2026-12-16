// The exception queue and "Ask, replayed". Loaded lazily; reads JSON written by scripts/build-data.mjs.
type Ev = [number, string, string, number | null];
interface Case {
  id: string; v: string; cat: string; val: number | null; f: string[]; i2c: number | null;
  m: { po: string | null; gr: string | null; ir: string | null; vi: string | null; clear: string | null };
  ev: Ev[];
}
interface Queue {
  src: string; file: string; flag_counts: Record<string, number>; flag_descriptions: Record<string, string>;
  flag_sql: Record<string, string>; queue_sql: string; events_sql: string; full: Record<string, number>; cases: Case[];
}
interface Evidence { tool: string; sql: string | null; n: number; err: string | null }
interface ArmOut {
  not_run?: boolean; answer?: string | null; ids?: string[]; why?: string | null; steps?: number; error?: string | null;
  ok?: boolean; sup?: boolean; cs?: boolean; prov?: boolean | null; ev?: Evidence[];
}
interface Question { id: string; t: string; q: string; gold: string; support: string[]; head: boolean; arms: Record<string, ArmOut> }
interface Questions { src: string; file: string; model: string; questions: Question[] }

const FLAG_SHORT: Record<string, string> = {
  invoice_before_po: "PO after invoice",
  rework: "Changed",
  paid_before_gr: "Paid before GR",
  invoice_before_gr: "Invoice before GR",
};
const FLAG_NAMES: Record<string, string> = {
  invoice_before_po: "After-the-fact PO",
  rework: "Price or quantity changed",
  paid_before_gr: "Paid before goods received",
  invoice_before_gr: "Invoice before goods receipt",
};
const ARM_NAMES: Record<string, string> = { flat: "Flat CSV", sql: "Text-to-SQL agent", pm: "Process-mining-tool agent" };
const PAGE = 20;

const esc = (s: unknown) => String(s ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
const eur = (n: number | null) => (n == null ? "n/a" : `EUR ${Math.round(n).toLocaleString("en-US")}`);
const fmtInt = (n: number) => n.toLocaleString("en-US");

export async function mount(root: HTMLElement) {
  const [queue, questions] = await Promise.all([
    fetch(root.dataset.queue!).then((r) => { if (!r.ok) throw new Error("queue"); return r.json() as Promise<Queue>; }),
    fetch(root.dataset.questions!).then((r) => { if (!r.ok) throw new Error("questions"); return r.json() as Promise<Questions>; }),
  ]);
  root.innerHTML = `
<div class="tabs" role="tablist" aria-label="Views">
  <button role="tab" id="tab-q" aria-controls="panel-q" aria-selected="true">Exception queue</button>
  <button role="tab" id="tab-a" aria-controls="panel-a" aria-selected="false" tabindex="-1">Ask, replayed</button>
</div>
<div role="tabpanel" id="panel-q" aria-labelledby="tab-q"></div>
<div role="tabpanel" id="panel-a" aria-labelledby="tab-a" hidden></div>`;
  const tabs = [...root.querySelectorAll<HTMLButtonElement>('[role="tab"]')];
  const select = (i: number, focus = false) => {
    tabs.forEach((t, j) => {
      t.setAttribute("aria-selected", String(i === j));
      t.tabIndex = i === j ? 0 : -1;
      document.getElementById(t.getAttribute("aria-controls")!)!.hidden = i !== j;
    });
    if (focus) tabs[i].focus();
  };
  tabs.forEach((t, i) => {
    t.addEventListener("click", () => select(i));
    t.addEventListener("keydown", (e) => {
      if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
        e.preventDefault();
        select((i + (e.key === "ArrowRight" ? 1 : tabs.length - 1)) % tabs.length, true);
      }
    });
  });
  queueView(document.getElementById("panel-q")!, queue);
  askView(document.getElementById("panel-a")!, questions);
}

/* ---------------- Exception queue ---------------- */

function queueView(el: HTMLElement, data: Queue) {
  const flags = Object.keys(FLAG_NAMES);
  el.innerHTML = `
<div class="controls">
  <label>Flag
    <select id="q-flag">
      <option value="">Any flag (${fmtInt(data.cases.length)})</option>
      ${flags.map((f) => `<option value="${f}">${FLAG_NAMES[f]} (${fmtInt(data.flag_counts[f])})</option>`).join("")}
    </select>
  </label>
  <label>Sort
    <select id="q-sort">
      <option value="value-desc">PO item value, largest first</option>
      <option value="value-asc">PO item value, smallest first</option>
      <option value="days-desc">Invoice to clear, longest first</option>
    </select>
  </label>
</div>
<p class="readout" id="q-readout" aria-live="polite"></p>
<div class="queue">
  <div class="qlist" id="q-list"></div>
  <div class="detail" id="q-detail" tabindex="-1"></div>
</div>
<p class="small">Sample: whole purchase orders from the committed subset of the log; <a href="${esc(data.src)}">${esc(data.file)}</a>. Data CC BY 4.0, BPI Challenge 2019.</p>`;
  const flagSel = el.querySelector<HTMLSelectElement>("#q-flag")!;
  const sortSel = el.querySelector<HTMLSelectElement>("#q-sort")!;
  const list = el.querySelector<HTMLElement>("#q-list")!;
  const detail = el.querySelector<HTMLElement>("#q-detail")!;
  const readout = el.querySelector<HTMLElement>("#q-readout")!;
  let shown = PAGE;
  let current: string | null = null;

  const rows = () => {
    const f = flagSel.value;
    const r = data.cases.filter((c) => !f || c.f.includes(f));
    const s = sortSel.value;
    const key = (c: Case) => (s.startsWith("days") ? c.i2c : c.val);
    r.sort((a, b) => {
      const x = key(a), y = key(b);
      if (x == null && y == null) return a.id < b.id ? -1 : 1;
      if (x == null) return 1;
      if (y == null) return -1;
      return (s.endsWith("asc") ? x - y : y - x) || (a.id < b.id ? -1 : 1);
    });
    return r;
  };

  const render = (announce = true) => {
    const r = rows();
    const f = flagSel.value;
    if (!r.length) {
      list.innerHTML = `<p class="empty">No case in the sample has this flag. In the full log it has ${fmtInt(data.full[f] ?? 0)}. Pick another flag to read cases.</p>`;
      if (announce) readout.textContent = `0 sample cases flagged ${FLAG_NAMES[f]}.`;
      detail.innerHTML = `<p class="empty">Nothing to open under this flag.</p>`;
      return;
    }
    const page = r.slice(0, shown);
    list.innerHTML = `<table><caption class="visually-hidden">Flagged cases</caption>
<thead><tr><th scope="col">Case</th><th scope="col" class="fcol">Flags</th><th scope="col" class="num">${sortSel.value.startsWith("days") ? "Invoice to clear" : "PO item value"}</th></tr></thead>
<tbody>${page.map((c) => `<tr${c.id === current ? ' aria-current="true"' : ""}>
<td><button class="case-btn" data-id="${esc(c.id)}">${esc(c.id)}</button><span class="mflags">${c.f.map((x) => esc(FLAG_SHORT[x])).join(", ")}</span></td>
<td class="fcol">${c.f.map((x) => `<span class="flagtag ${x === "rework" ? "ink" : "red"}" title="${esc(FLAG_NAMES[x])}">${esc(FLAG_SHORT[x])}</span>`).join("")}</td>
<td class="num">${sortSel.value.startsWith("days") ? (c.i2c == null ? "not cleared" : `${c.i2c.toFixed(2)} d`) : eur(c.val)}</td></tr>`).join("")}</tbody></table>
${r.length > shown ? `<button class="btn more" id="q-more">Show ${Math.min(PAGE, r.length - shown)} more of ${fmtInt(r.length - shown)} left</button>` : ""}`;
    if (announce) readout.textContent = `${fmtInt(r.length)} sample cases${f ? ` flagged ${FLAG_NAMES[f]}` : " with any flag"}, showing ${Math.min(shown, r.length)}.`;
    if (!current || !r.some((c) => c.id === current)) open(r[0].id, false);
  };

  const open = (id: string, focus: boolean) => {
    current = id;
    const c = data.cases.find((x) => x.id === id)!;
    list.querySelectorAll("tr[aria-current]").forEach((t) => t.removeAttribute("aria-current"));
    list.querySelector(`button[data-id="${CSS.escape(id)}"]`)?.closest("tr")?.setAttribute("aria-current", "true");
    const cs = getComputedStyle(detail);
    const width = detail.clientWidth - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight);
    detail.innerHTML = caseDetail(c, data, flagSel.value, sortSel.value, width);
    const tgl = detail.querySelector<HTMLButtonElement>(".tl-toggle")!;
    tgl.addEventListener("click", () => {
      const showTable = tgl.getAttribute("aria-pressed") !== "true";
      tgl.setAttribute("aria-pressed", String(showTable));
      tgl.textContent = showTable ? "Show the timeline" : "Show the events as a table";
      detail.querySelector<HTMLElement>(".tl-svg")!.hidden = showTable;
      detail.querySelector<HTMLElement>(".tl-table")!.hidden = !showTable;
    });
    if (focus) {
      readout.textContent = `Opened case ${id}: ${c.ev.length} events.`;
      detail.focus({ preventScroll: window.innerWidth > 900 });
      if (window.innerWidth <= 900) detail.scrollIntoView({ block: "start" });
    }
  };

  list.addEventListener("click", (e) => {
    const t = e.target as HTMLElement;
    const b = t.closest<HTMLButtonElement>(".case-btn");
    if (b) open(b.dataset.id!, true);
    if (t.id === "q-more") {
      shown += PAGE;
      render();
      list.querySelectorAll<HTMLButtonElement>(".case-btn")[shown - PAGE]?.focus();
    }
  });
  flagSel.addEventListener("change", () => { shown = PAGE; current = null; render(); });
  sortSel.addEventListener("change", () => { shown = PAGE; current = null; render(); });
  render(false);
  readout.textContent = `${fmtInt(data.cases.length)} flagged cases in the sample. Pick a flag, then open a case.`;
}

const INVOICE = ["Vendor creates invoice", "Record Invoice Receipt"];

function evidenceIdx(c: Case): Set<number> {
  // Events that make the case's flags true, per the definitions in the case_kpis view.
  const red = new Set<number>();
  const t = (s: string | null) => (s ? s.slice(0, 16) : null);
  const po = t(c.m.po), gr = t(c.m.gr);
  for (const [i, a, ts] of c.ev) {
    if (c.f.includes("invoice_before_po") && INVOICE.includes(a) && po && ts < po) red.add(i);
    if (c.f.includes("rework") && (a === "Change Price" || a === "Change Quantity")) red.add(i);
    if (c.f.includes("paid_before_gr") && a === "Clear Invoice" && (!gr || ts < gr)) red.add(i);
    if (c.f.includes("invoice_before_gr") && a === "Record Invoice Receipt" && (!gr || ts < gr)) red.add(i);
  }
  if (c.f.includes("invoice_before_po")) {
    const first = c.ev.find((e) => e[1] === "Create Purchase Order Item");
    if (first) red.add(first[0]);
  }
  return red;
}

function timeline(c: Case, red: Set<number>, width: number): string {
  const W = Math.round(width), x = 92, wide = W > 440;
  let y = 18;
  let prev: number | null = null;
  const parts: string[] = [];
  const pts: { y: number; e: Ev; gap: string }[] = [];
  for (const e of c.ev) {
    const ms = Date.parse(e[2].replace(" ", "T") + ":00Z");
    let gap = "";
    if (prev != null) {
      const days = (ms - prev) / 864e5;
      y += 24 + Math.min(60, Math.sqrt(Math.max(0, days)) * 6);
      if (days >= 1) gap = `+${Math.round(days)} d`;
    }
    prev = ms;
    pts.push({ y, e, gap });
  }
  const H = y + 22;
  parts.push(`<line x1="${x}" x2="${x}" y1="10" y2="${H - 8}" class="axis"/>`);
  let lastDate = "";
  for (const p of pts) {
    const r = red.has(p.e[0]);
    const date = p.e[2].slice(0, 10);
    if (date !== lastDate) parts.push(`<text x="${x - 14}" y="${p.y + 4}" class="date" text-anchor="end">${date}</text>`);
    lastDate = date;
    parts.push(r
      ? `<path d="M${x} ${p.y - 6} L${x + 6} ${p.y} L${x} ${p.y + 6} L${x - 6} ${p.y} Z" class="ev red"/>`
      : `<circle cx="${x}" cy="${p.y}" r="4" class="ev"/>`);
    parts.push(`<text x="${x + 14}" y="${p.y + 4}" class="evl${r ? " red" : ""}">${esc(p.e[1])}${r && wide ? " (flag evidence)" : ""}</text>`);
  }
  return `<svg class="timeline" viewBox="0 0 ${W} ${H}" role="img" aria-label="Event timeline for case ${esc(c.id)}: ${c.ev.length} events; red diamonds mark the events behind its flags">${parts.join("")}</svg>`;
}

function caseDetail(c: Case, data: Queue, flag: string, sort: string, width: number): string {
  const red = evidenceIdx(c);
  let q = data.queue_sql;
  if (flag) q = q.replace(/FROM case_kpis WHERE [^\n]+/, `FROM case_kpis WHERE ${flag}`);
  if (sort === "value-asc") q = q.replace("ORDER BY po_value DESC NULLS LAST", "ORDER BY po_value ASC NULLS LAST");
  if (sort === "days-desc") q = q.replace("ORDER BY po_value DESC NULLS LAST", "ORDER BY invoice_to_clear_days DESC NULLS LAST");
  const evSql = data.events_sql.replace("?", `'${c.id}'`);
  return `<h3>${esc(c.id)}</h3>
<p class="meta">${esc(c.v)}<br>${esc(c.cat)}<br>PO item value ${eur(c.val)}${c.i2c != null ? `<br>Invoice to clear ${c.i2c.toFixed(2)} days` : ""}</p>
<p>${c.f.map((f) => `<span class="flagtag ${f === "rework" ? "ink" : "red"}">${esc(FLAG_NAMES[f])}</span>`).join("")}</p>
<button class="btn tl-toggle" aria-pressed="false">Show the events as a table</button>
<div class="tl-svg">${timeline(c, red, width)}</div>
<div class="tl-table table-scroll" hidden><table class="evtable"><caption>Events of ${esc(c.id)}, in timestamp then file order</caption>
<thead><tr><th scope="col">Time</th><th scope="col">Activity</th><th scope="col" class="num">Net worth, EUR</th></tr></thead>
<tbody>${c.ev.map((e) => `<tr${red.has(e[0]) ? ' class="red"' : ""}><td class="mono">${esc(e[2])}</td><td>${esc(e[1])}${red.has(e[0]) ? " (flag evidence)" : ""}</td><td class="num">${e[3] == null ? "" : Math.round(e[3]).toLocaleString("en-US")}</td></tr>`).join("")}</tbody></table></div>
<div class="sqlblock">
  ${c.f.map((f) => `<h4>Defines ${esc(FLAG_NAMES[f])} (case_kpis view)</h4><pre><code>${esc(data.flag_sql[f])}</code></pre>`).join("")}
  <h4>Selects the queue</h4><pre><code>${esc(q)}</code></pre>
  <h4>Reads this case's events</h4><pre><code>${esc(evSql)}</code></pre>
</div>`;
}

/* ---------------- Ask, replayed ---------------- */

function verdict(a: ArmOut): [string, boolean] {
  if (a.not_run) return ["Not run: the daily quota ran out", false];
  if (a.cs) return ["Correct, citations match the gold", true];
  if (a.ok && !a.sup) return ["Right answer, citations do not match", false];
  if (a.answer == null) return ["No final answer", false];
  return ["Wrong answer", false];
}

function askView(el: HTMLElement, data: Questions) {
  const head = data.questions.filter((q) => q.head);
  const disagree = (q: Question) => q.head && !!q.arms.pm.cs !== !!q.arms.sql.cs;
  const nDis = head.filter(disagree).length;
  const templates = [...new Set(data.questions.map((q) => q.t))];
  const start = data.questions.find((q) => q.t === "top_variant_count" && q.arms.pm.ok && !q.arms.pm.sup) ?? data.questions[0];
  el.innerHTML = `
<div class="controls">
  <label>Held-out question
    <select id="a-q"></select>
  </label>
  <label class="check"><span>Filter</span>
    <select id="a-filter">
      <option value="all">All ${data.questions.length} questions</option>
      <option value="dis">The ${nDis} the two agents scored differently</option>
    </select>
  </label>
</div>
<p class="visually-hidden" id="a-readout" aria-live="polite"></p>
<div id="a-body"></div>
<p class="small">Recorded outputs of <code>${esc(data.model)}</code> at temperature 0, scored by <code>tracewise.evaluate.score</code>; <a href="${esc(data.src)}">${esc(data.file)}</a>. Questions marked "left out" were not run in every arm and are not in the headline.</p>`;
  const qSel = el.querySelector<HTMLSelectElement>("#a-q")!;
  const fSel = el.querySelector<HTMLSelectElement>("#a-filter")!;
  const body = el.querySelector<HTMLElement>("#a-body")!;
  const readout = el.querySelector<HTMLElement>("#a-readout")!;

  const fill = () => {
    const keep = fSel.value === "dis" ? disagree : () => true;
    const cur = qSel.value || start.id;
    qSel.innerHTML = templates.map((t) => {
      const qs = data.questions.filter((q) => q.t === t && keep(q));
      return qs.length ? `<optgroup label="${esc(t)}">${qs.map((q) => `<option value="${esc(q.id)}">${esc(q.id)}${q.head ? "" : " (left out)"}</option>`).join("")}</optgroup>` : "";
    }).join("");
    qSel.value = [...qSel.options].some((o) => o.value === cur) ? cur : qSel.options[0].value;
  };

  const show = () => {
    const q = data.questions.find((x) => x.id === qSel.value)!;
    const gold = new Set(q.support);
    body.innerHTML = `<div class="qhead">
<p class="qtext">${esc(q.q)}</p>
<p class="gold">Gold answer, computed in Python: <strong class="mono">${esc(q.gold)}</strong>. Supporting cases: <span class="mono">${q.support.length > 6 ? `${q.support.slice(0, 6).map(esc).join(", ")} and ${q.support.length - 6} more` : q.support.map(esc).join(", ")}</span>.${q.head ? "" : " Left out of the headline: not run in every arm."}</p>
</div>
<div class="arms">${["flat", "sql", "pm"].map((k) => armCard(k, q.arms[k], gold)).join("")}</div>`;
    readout.textContent = `${q.id}: ` + ["flat", "sql", "pm"].map((k) => `${ARM_NAMES[k]}, ${verdict(q.arms[k])[0]}`).join("; ") + ".";
  };

  qSel.addEventListener("change", show);
  fSel.addEventListener("change", () => { fill(); show(); });
  fill();
  qSel.value = start.id;
  show();
}

function armCard(k: string, a: ArmOut, gold: Set<string>): string {
  const [v, good] = verdict(a);
  if (a.not_run) return `<div class="arm"><h4>${ARM_NAMES[k]}</h4><p class="verdict">${v}</p></div>`;
  const ids = a.ids ?? [];
  const ev = a.ev ?? [];
  return `<div class="arm">
<h4>${ARM_NAMES[k]}</h4>
<p class="verdict ${good ? "ok" : "bad"}">${v}</p>
<div class="answer">${a.answer == null ? "no answer" : esc(a.answer)}</div>
${a.why ? `<p class="why">${esc(a.why)}</p>` : ""}
${a.answer == null && a.error ? `<p class="why">${esc(a.error)}</p>` : ""}
<p class="small">${ids.length} cited case ID${ids.length === 1 ? "" : "s"}${k !== "flat" ? `; ${a.prov ? "all seen in its own tool output" : "not all seen in its own tool output"}` : ""}; ${a.steps} model call${a.steps === 1 ? "" : "s"}.</p>
${ids.length ? `<ul class="cites">${ids.map((id) => `<li class="${gold.has(id) ? "in" : "out"}">${esc(id)}<span class="visually-hidden">${gold.has(id) ? ", supports the gold answer" : ", not in the gold support set"}</span></li>`).join("")}</ul>` : ""}
${k === "flat" ? `<p class="why">No tools: one call with every event in scope pasted into the prompt as CSV.</p>` : ev.length ? `<details><summary>${ev.length} tool call${ev.length === 1 ? "" : "s"} and their SQL</summary>${ev.map((e, i) => `<p class="toolname">${i + 1}. ${esc(e.tool)}${e.err ? " (error)" : `, ${e.n} case ID${e.n === 1 ? "" : "s"} returned`}</p><pre><code>${esc(e.sql ?? e.err ?? "")}</code></pre>`).join("")}</details>` : ""}
</div>`;
}
