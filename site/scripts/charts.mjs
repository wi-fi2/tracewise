// Static SVG for the page, drawn at build time from facts.json so the hero and the results chart
// need no JavaScript. Styling comes from the page's CSS classes.
const esc = (s) => String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");

function hero({ facts: f }) {
  const days = Number(f.ex_days.text.replace(/,/g, ""));
  const x0 = 60, x1 = 580, y = 104;
  const ticks = [];
  for (let d = 0; d <= days; d++) {
    const x = x0 + ((x1 - x0) * d) / days;
    ticks.push(`<line x1="${x.toFixed(1)}" x2="${x.toFixed(1)}" y1="${y - 5}" y2="${y + 5}" class="tick"/>`);
  }
  return `<svg class="exhibit" viewBox="0 0 640 240" role="img" aria-labelledby="hx-t hx-d">
<title id="hx-t">Case ${esc(f.ex_case.text)}: invoice dated before its purchase order</title>
<desc id="hx-d">The vendor invoice is dated ${esc(f.ex_invoice.text)}. The purchase order item it bills was created on ${esc(f.ex_po.text)}, ${esc(f.ex_days.text)} days later.</desc>
<rect x="${x0}" y="${y - 16}" width="${x1 - x0}" height="32" class="hl-band"/>
<line x1="20" x2="620" y1="${y}" y2="${y}" class="axis"/>
${ticks.join("")}
<g transform="translate(${x0} ${y})"><path d="M0 -10 L10 0 L0 10 L-10 0 Z" class="mark-red"/></g>
<text x="${x0}" y="${y - 30}" class="lbl lbl-red" text-anchor="start">Invoice dated ${esc(f.ex_invoice.text)}</text>
<text x="${x0}" y="${y - 62}" class="lbl-sm" text-anchor="start">1. Vendor creates invoice</text>
<circle cx="${x1}" cy="${y}" r="9" class="mark-ink"/>
<text x="${x1}" y="${y + 46}" class="lbl" text-anchor="end">PO item created ${esc(f.ex_po.text)}</text>
<text x="${x1}" y="${y + 78}" class="lbl-sm" text-anchor="end">2. Create Purchase Order Item</text>
<text x="${(x0 + x1) / 2}" y="${y + 122}" class="lbl lbl-days" text-anchor="middle">${esc(f.ex_days.text)} days with no order behind the invoice</text>
</svg>`;
}

function evalBars({ results }) {
  const W = 680, top = 8, row = 64;
  const H = top + row * results.arms.length + 28;
  const sx = (v) => W * v;
  const grid = [0, 0.25, 0.5, 0.75, 1].map((v) =>
    `<line x1="${sx(v)}" x2="${sx(v)}" y1="${top}" y2="${H - 26}" class="grid"/><text x="${Math.min(Math.max(sx(v), 14), W - 22)}" y="${H - 4}" class="lbl-sm" text-anchor="middle">${v * 100}%</text>`).join("");
  const order = ["sql", "pm", "flat"];
  const rows = order.map((k, i) => {
    const a = results.arms.find((r) => r.key === k);
    const y = top + i * row;
    const by = y + 30;
    return `<g class="bar-row bar-${k}">
<text x="0" y="${y + 18}" class="lbl">${esc(a.name)}</text>
<text x="${W}" y="${y + 18}" class="lbl" text-anchor="end">${a.k}/${a.n} (${(100 * a.rate).toFixed(1)}%)</text>
<rect x="0" y="${by}" width="${sx(a.rate).toFixed(1)}" height="20" class="bar"/>
${["ci-halo", "ci"].map((c) => `<path d="M${sx(a.lo).toFixed(1)} ${by + 10}H${sx(a.hi).toFixed(1)}M${sx(a.lo).toFixed(1)} ${by + 3}V${by + 17}M${sx(a.hi).toFixed(1)} ${by + 3}V${by + 17}" class="${c}"/>`).join("")}
</g>`;
  }).join("");
  return `<svg class="chart" viewBox="0 0 ${W} ${H}" role="img" aria-labelledby="ev-t ev-d">
<title id="ev-t">Held-out questions answered correctly with gold-matching citations, by arm</title>
<desc id="ev-d">${results.arms.map((a) => `${esc(a.name)}: ${a.k} of ${a.n}, ${(100 * a.rate).toFixed(1)}%, 95% interval ${(100 * a.lo).toFixed(1)} to ${(100 * a.hi).toFixed(1)}%`).join(". ")}.</desc>
${grid}${rows}
</svg>`;
}

function templates({ results }) {
  const names = { flat: "Flat CSV", sql: "Text-to-SQL", pm: "PM tools" };
  const head = `<tr><th scope="col">Template (held out)</th>${["flat", "sql", "pm"].map((a) => `<th scope="col" class="num">${names[a]}</th>`).join("")}</tr>`;
  const rows = Object.entries(results.by_template).map(([t, r]) =>
    `<tr><th scope="row"><code>${esc(t)}</code></th>${["flat", "sql", "pm"].map((a) => `<td class="num">${esc(r[a])}</td>`).join("")}</tr>`).join("");
  return `<table><caption>Correct with gold-matching citations, per question template. <a href="${results.src}">Source</a></caption><thead>${head}</thead><tbody>${rows}</tbody></table>`;
}

function evalTable({ results }) {
  const rows = results.arms.map((a) => `<tr><th scope="row">${esc(a.name)}</th><td class="num">${a.k}/${a.n}</td><td class="num">${(100 * a.rate).toFixed(1)}%</td><td class="num">${(100 * a.lo).toFixed(1)}–${(100 * a.hi).toFixed(1)}%</td></tr>`).join("");
  return `<table><caption>The chart's values. <a href="${results.src}">Source</a></caption><thead><tr><th scope="col">Arm</th><th scope="col" class="num">Questions</th><th scope="col" class="num">Rate</th><th scope="col" class="num">95% CI</th></tr></thead><tbody>${rows}</tbody></table>`;
}

export function charts(data) {
  return { hero: hero(data), eval: evalBars(data), templates: templates(data), evaltable: evalTable(data) };
}
