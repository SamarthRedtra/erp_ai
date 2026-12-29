// Read-only smoke test after deploying erp_ai: calls every tool the user may use and prints one line each.
// Usage: ERP_BASE_URL=https://erp.mrggroup.ae ERP_API_KEY=... ERP_API_SECRET=... node scripts/smoke.mjs
import { ErpClient } from "../server/erp.js";
import { TOOLS } from "../server/tools.js";

const client = new ErpClient({
  baseUrl: process.env.ERP_BASE_URL,
  apiKey: process.env.ERP_API_KEY,
  apiSecret: process.env.ERP_API_SECRET,
  siteHost: process.env.ERP_SITE_HOST,
});
const today = new Date().toISOString().slice(0, 10);
const monthStart = `${today.slice(0, 8)}01`;
const SAMPLE_ARGS = {
  find_records: { doctype: "Project", limit: 2 },
  count_records: { doctype: "Project" },
  get_record: null, // needs a document id
  list_reports: { search: "Payable" },
  report_filters: { report_name: "Accounts Payable" },
  run_report: null, // filters differ per report
  dpr_summary: { from_date: monthStart, to_date: today, list_limit: 0 },
  manpower: { from_date: monthStart, to_date: today },
  dpr_missing: {},
  material_consumption: { from_date: monthStart, to_date: today, group_by: "project" },
  labour_cost: { from_date: monthStart, to_date: today },
  pending_approvals: {},
  cheques_due: {},
  cheques_to_sign: {},
  cheque_lookup: null,
  bank_balances: {},
  payables_forecast: { to_date: `${today.slice(0, 4)}-12-31` },
  daily_brief: {},
  group_messages: null, // needs a group
  site_workers: null, // the next three need a project
  site_stock: null,
  project_details: null,
  dpr_open: null, // starts a report
  dpr_explain: null, // needs a project
  dpr_answer: null, // saves an answer
  dpr_form: null, // needs a project with a report
  dpr_fill: null, // the rest change something
  dpr_send: null,
  attendance_approve: null,
  dpr_approve: null,
  additional_salary_add: null,
  additional_salary_submit: null,
  arrears_set_reason: null,
};

const me = await client.call("erp_ai.api.core.whoami");
console.log(`connected as ${me.user}; toolsets ${me.toolsets.join(", ")}; companies ${me.companies.join(" | ")}`);
let failed = 0;
for (const tool of TOOLS) {
  if (!me.toolsets.includes(tool.toolset) || SAMPLE_ARGS[tool.name] === null) continue;
  const started = Date.now();
  try {
    const out = await client.call(tool.method, SAMPLE_ARGS[tool.name] ?? {});
    const size = JSON.stringify(out).length;
    console.log(`ok    ${tool.name.padEnd(22)} ${String(Date.now() - started).padStart(5)} ms  ${size} bytes`);
  } catch (e) {
    failed += 1;
    console.log(`FAIL  ${tool.name.padEnd(22)} ${e.message}`);
  }
}
process.exit(failed ? 1 : 0);
