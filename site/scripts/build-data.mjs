// Reads the repository's committed results and writes trimmed JSON into site/public/data/.
// Every number the page shows comes from here. A missing source file fails the build.
import { readFileSync, writeFileSync, mkdirSync, existsSync } from "node:fs";
import { execSync } from "node:child_process";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const SITE = join(dirname(fileURLToPath(import.meta.url)), "..");
const ROOT = join(SITE, "..");
const OUT = join(SITE, "public", "data");
const REPO = "wi-fi2/tracewise";

function read(rel) {
  const p = join(ROOT, rel);
  if (!existsSync(p)) throw new Error(`build-data: missing source file ${rel}`);
  return JSON.parse(readFileSync(p, "utf8"));
}

const sha = process.env.GITHUB_SHA || execSync("git rev-parse HEAD", { cwd: ROOT }).toString().trim();
const blob = (rel) => `https://github.com/${REPO}/blob/${sha}/${rel}`;

const S = {
  value: "results/value_case.json",
  load: "results/load_stats.json",
  audit: "results/audit.json",
  summary: "results/eval/runs/gemini-3.1-flash-lite/summary-test.json",
  replay: "results/eval/runs/gemini-3.1-flash-lite/step-limit-replay.json",
  sample: "results/site/exception_sample.json",
  questions: "results/site/eval_questions.json",
};
const value = read(S.value);
const load = read(S.load);
const audit = read(S.audit);
const summary = read(S.summary);
const sample = read(S.sample);
const qs = read(S.questions);
read(S.replay);

const int = (n) => Math.round(n).toLocaleString("en-US");
const eur = (n) => `EUR ${int(n)}`;
const pct1 = (x) => (100 * x).toFixed(1);
const pts = (x) => `${x > 0 ? "+" : x < 0 ? "−" : ""}${Math.abs(100 * x).toFixed(1)}`;
const p3 = (p) => (p < 0.001 ? "<0.001" : p.toFixed(3));

const facts = {};
function fact(key, text, src) {
  if (facts[key]) throw new Error(`duplicate fact ${key}`);
  if (text === undefined || text === null || String(text).includes("NaN") || String(text).includes("undefined"))
    throw new Error(`fact ${key} has no value`);
  facts[key] = { text: String(text), src: blob(src), file: src };
}

// Log and load
fact("events", int(load.load.events), S.load);
fact("cases", int(load.load.cases), S.load);
fact("xes_mb", int(load.xes_bytes / 1e6), S.load);
fact("load_s", load.wall_seconds.toFixed(1), S.load);
fact("peak_mb", load.peak_rss_mb.toFixed(1), S.load);
fact("tied_cases", int(load.cases_with_tied_timestamps), S.load);
fact("tied_pairs", int(load.adjacent_equal_timestamps), S.load);
fact("inversions", int(load.inversions_in_file_order), S.load);

// Exceptions in the full log
const flags = ["invoice_before_po", "paid_before_gr", "invoice_before_gr", "rework", "any_flag"];
for (const f of flags) {
  fact(`${f}_n`, int(value[f].n_cases), S.value);
  fact(`${f}_eur`, eur(value[f].po_value_eur), S.value);
}
fact("invoice_before_gr_scope", int(value.invoice_before_gr.n_cases_in_scope), S.value);
fact("all_cases_eur", eur(value.all_cases.po_value_eur), S.value);
fact("i2c_median", value.invoice_to_clear_days.median.toFixed(1), S.value);
fact("i2c_p90", value.invoice_to_clear_days.p90.toFixed(1), S.value);
fact("i2c_n", int(value.invoice_to_clear_days.n_cases), S.value);

// Audit
const lw = audit.log_wide;
const smp = audit.samples;
fact("audit_ibp", `${smp.invoice_before_po.n_genuine} of ${smp.invoice_before_po.n_read}`, S.audit);
fact("audit_first_def", `${smp["clear_before_gr (first definition)"].n_genuine} of ${smp["clear_before_gr (first definition)"].n_read}`, S.audit);
fact("audit_pbg", `${smp.paid_before_gr.n_genuine} of ${smp.paid_before_gr.n_read}`, S.audit);
fact("audit_rework", `${smp.rework.n_genuine} of ${smp.rework.n_read}`, S.audit);
fact("first_def_n", int(lw.clear_before_gr_first_definition.n_cases), S.audit);
fact("ibp_vendors", int(lw.invoice_before_po.n_vendors), S.audit);
fact("ibp_pre2017", int(lw.invoice_before_po.invoice_dated_before_2017.n_cases), S.audit);
fact("pbg_block_release", int(lw.paid_before_gr.with_manual_block_release_before_clearing), S.audit);

// The hero exhibit: the first hand-audited after-the-fact PO
const ex = smp.invoice_before_po.cases[0];
fact("ex_case", ex.case_id, S.audit);
fact("ex_invoice", ex.invoice_date, S.audit);
fact("ex_po", ex.po_created.slice(0, 10), S.audit);
fact("ex_days", int(ex.days_before), S.audit);

// Evaluation
const A = summary.arms;
const arms = { flat: "Flat CSV in the prompt", sql: "Text-to-SQL agent", pm: "Process-mining-tool agent" };
fact("n_q", int(summary.n_questions), S.summary);
fact("n_templates", int(summary.n_templates), S.summary);
for (const a of Object.keys(arms)) {
  const r = A[a];
  fact(`${a}_k`, `${r.correct_supported.k}/${r.correct_supported.n}`, S.summary);
  fact(`${a}_pct`, `${pct1(r.correct_supported.rate)}%`, S.summary);
  fact(`${a}_ci`, `${pct1(r.correct_supported.ci95[0])}–${pct1(r.correct_supported.ci95[1])}%`, S.summary);
  fact(`${a}_correct`, `${r.correct.k}/${r.correct.n}`, S.summary);
  fact(`${a}_supported`, `${r.supported.k}/${r.supported.n}`, S.summary);
  fact(`${a}_noans`, int(r.no_answer), S.summary);
  fact(`${a}_steps`, r.mean_steps.toFixed(1), S.summary);
}
const ps = summary.paired["pm-sql"];
fact("pmsql_diff", `${pts(ps.diff)} pts`, S.summary);
fact("pmsql_ci", `${pts(ps.ci95[0])} to ${pts(ps.ci95[1])} pts`, S.summary);
fact("pmsql_ci_t", `${pts(ps.ci95_template_bootstrap[0])} to ${pts(ps.ci95_template_bootstrap[1])} pts`, S.summary);
fact("pmsql_disc", `${ps.mcnemar.correct_supported.b_only} vs ${ps.mcnemar.correct_supported.a_only}`, S.summary);
fact("pmsql_p", p3(ps.mcnemar.correct_supported.p_exact), S.summary);
fact("pmsql_disc_ans", `${ps.mcnemar.correct.b_only} vs ${ps.mcnemar.correct.a_only}`, S.summary);
fact("pmsql_p_ans", p3(ps.mcnemar.correct.p_exact), S.summary);
const nr = Object.keys(summary.not_run);
fact("not_run_n", int(nr.length), S.summary);
fact("not_run_ids", `${nr[0]} to ${nr[nr.length - 1].split("-").pop()}`, S.summary);
fact("not_run_sql", `${summary.not_run_scores.sql.k}/${summary.not_run_scores.sql.n}`, S.summary);
fact("not_run_flat", `${summary.not_run_scores.flat.k}/${summary.not_run_scores.flat.n}`, S.summary);
fact("pm_n", `${A.pm.correct_supported.n}`, S.summary);

// From the recorded outputs: how often the PM agent used a process-mining tool at all
const head = qs.questions.filter((q) => q.in_headline);
const pmToolQs = head.filter((q) => (q.arms.pm.evidence || []).some((e) => e.tool !== "sql"));
const pmToolCalls = {};
for (const q of head) for (const e of q.arms.pm.evidence || []) if (e.tool !== "sql") pmToolCalls[e.tool] = (pmToolCalls[e.tool] || 0) + 1;
fact("pm_tool_qs", `${pmToolQs.length} of ${head.length}`, S.questions);
fact("pm_tool_calls", Object.entries(pmToolCalls).map(([t, n]) => `${n} <code>${t}</code>`).join(", "), S.questions);
const pmOnly = head.filter((q) => q.arms.pm.correct_supported && !q.arms.sql.correct_supported).length;
const sqlOnly = head.filter((q) => q.arms.sql.correct_supported && !q.arms.pm.correct_supported).length;
if (pmOnly !== ps.mcnemar.correct_supported.a_only || sqlOnly !== ps.mcnemar.correct_supported.b_only)
  throw new Error("per-question scores disagree with summary-test.json");
for (const a of Object.keys(arms))
  if (head.filter((q) => q.arms[a].correct_supported).length !== A[a].correct_supported.k)
    throw new Error(`per-question scores for ${a} disagree with summary-test.json`);

const vm = head.filter((q) => q.template === "top_variant_count" && q.arms.pm.correct && !q.arms.pm.supported).length;
fact("pm_variant_miscite", int(vm), S.questions);

// The agent's step limit, read from the committed source
const agentSrc = readFileSync(join(ROOT, "src/tracewise/agent.py"), "utf8");
const ms = agentSrc.match(/def ask\([^)]*max_steps: int = (\d+)\)/);
if (!ms) throw new Error("build-data: cannot read max_steps from src/tracewise/agent.py");
fact("max_steps", ms[1], "src/tracewise/agent.py");

// SQL that defines the after-the-fact PO flag
const escHtml = (t) => t.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
fact("sql_ibp", escHtml(sample.flag_sql.invoice_before_po), S.sample);
fact("audit_n", int(smp.paid_before_gr.n_read), S.audit);

// Sample
fact("sample_cases", int(sample.n_cases), S.sample);
fact("sample_events", int(sample.n_events), S.sample);
fact("sample_flagged", int(sample.cases.length), S.sample);
fact("sample_share", ((100 * sample.n_cases) / load.load.cases).toFixed(1), S.sample);

const results = {
  arms: Object.entries(arms).map(([k, name]) => ({
    key: k, name, k: A[k].correct_supported.k, n: A[k].correct_supported.n, rate: A[k].correct_supported.rate,
    lo: A[k].correct_supported.ci95[0], hi: A[k].correct_supported.ci95[1],
  })),
  by_template: summary.by_template,
  src: blob(S.summary),
};

// Trimmed interactive data
const queue = {
  src: blob(S.sample), file: S.sample,
  flag_counts: sample.flag_counts, flag_descriptions: sample.flag_descriptions, flag_sql: sample.flag_sql,
  queue_sql: sample.queue_sql, events_sql: sample.events_sql,
  full: Object.fromEntries(["invoice_before_po", "paid_before_gr", "invoice_before_gr", "rework"].map((f) => [f, value[f].n_cases])),
  cases: sample.cases.map((c) => ({
    id: c.case_id, v: c.vendor, cat: c.item_category, val: c.po_value, f: c.flags, i2c: c.invoice_to_clear_days,
    m: c.milestones, ev: c.events.map((e) => [e.idx, e.activity, e.ts.slice(0, 16), e.net_worth]),
  })),
};
const questions = {
  src: blob(S.questions), file: S.questions, model: qs.model,
  questions: qs.questions.map((q) => ({
    id: q.id, t: q.template, q: q.question, gold: q.gold.answer, support: q.gold.support, head: q.in_headline,
    arms: Object.fromEntries(Object.entries(q.arms).map(([a, r]) => [a, r.not_run ? { not_run: true } : {
      answer: r.answer, ids: r.case_ids, why: r.explanation, steps: r.steps, error: r.error,
      ok: r.correct, sup: r.supported, cs: r.correct_supported, prov: r.provenance,
      ev: r.evidence.map((e) => ({ tool: e.tool, sql: e.sql, n: e.n_case_ids, err: e.error })),
    }])),
  })),
};

mkdirSync(OUT, { recursive: true });
const meta = { sha, sha7: sha.slice(0, 7), repo: REPO };
writeFileSync(join(OUT, "facts.json"), JSON.stringify({ meta, facts, results }));
writeFileSync(join(OUT, "queue.json"), JSON.stringify(queue));
writeFileSync(join(OUT, "questions.json"), JSON.stringify(questions));
console.log(`build-data: ${Object.keys(facts).length} facts, ${queue.cases.length} sample cases, ${questions.questions.length} questions @ ${meta.sha7}`);
