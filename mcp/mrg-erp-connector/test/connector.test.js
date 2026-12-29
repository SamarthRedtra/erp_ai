import assert from "node:assert/strict";
import { test } from "node:test";

import { ErpClient, frappeErrorMessage, normaliseBaseUrl } from "../server/erp.js";
import { buildServer } from "../server/index.js";
import { TOOLS } from "../server/tools.js";

const quiet = () => {};
function fakeFetch(routes) {
  return async (url, init) => {
    const method = url.split("/api/method/")[1];
    const [status, body] = routes[method] ?? [404, { exception: "frappe.exceptions.DoesNotExistError: not found" }];
    return { ok: status < 400, status, text: async () => JSON.stringify(body), init };
  };
}
const env = { ERP_BASE_URL: "https://erp.example.com", ERP_API_KEY: "k", ERP_API_SECRET: "s" };

test("base URL must be https unless local", () => {
  assert.equal(normaliseBaseUrl("erp.mrggroup.ae/"), "https://erp.mrggroup.ae");
  assert.throws(() => normaliseBaseUrl("http://erp.mrggroup.ae"), /https/);
  assert.equal(normaliseBaseUrl("http://127.0.0.1:8002"), "http://127.0.0.1:8002");
});

test("frappe errors become one readable sentence", () => {
  const msgs = JSON.stringify([JSON.stringify({ message: "Company X is <b>not</b> available" })]);
  assert.equal(frappeErrorMessage({ _server_messages: msgs }, 417), "Company X is not available");
  assert.equal(frappeErrorMessage({ exception: "erp_ai.api._base.ToolDenied: Your ERP roles do not include access to accounts reports." }, 403),
    "Your ERP roles do not include access to accounts reports.");
  assert.match(frappeErrorMessage({ exc_type: "AuthenticationError" }, 401), /API key/);
});

test("only tools for the user's toolsets are offered", async () => {
  const fetchImpl = fakeFetch({ "erp_ai.api.core.whoami": [200, { message: { user: "a@b", roles: ["Site Engineer"], toolsets: ["core", "site"] } }] });
  const { tools } = await buildServer(env, { fetchImpl, log: quiet });
  assert.ok(tools.includes("dpr_summary") && tools.includes("find_records"));
  assert.ok(!tools.includes("cheques_due") && !tools.includes("daily_brief") && !tools.includes("labour_cost"));
});

test("project chat tools and prompts come with the raven toolset", async () => {
  const whoami = (toolsets) => fakeFetch({ "erp_ai.api.core.whoami": [200, { message: { user: "a@b", roles: [], toolsets } }] });
  const without = await buildServer(env, { fetchImpl: whoami(["core"]), log: quiet });
  assert.ok(!without.tools.includes("project_issues"));
  assert.deepEqual(without.prompts, []);
  const withRaven = await buildServer(env, { fetchImpl: whoami(["core", "raven"]), log: quiet });
  assert.ok(withRaven.tools.includes("project_issues") && withRaven.tools.includes("project_update"));
  assert.deepEqual(withRaven.prompts, ["project_update", "stuck_projects"]);
});

test("DPR Assistant: status for site users, AI team tools only with the ai_team toolset", async () => {
  const whoami = (toolsets) => fakeFetch({ "erp_ai.api.core.whoami": [200, { message: { user: "a@b", roles: [], toolsets } }] });
  const site = await buildServer(env, { fetchImpl: whoami(["core", "site"]), log: quiet });
  assert.ok(site.tools.includes("dpr_status") && site.tools.includes("site_daily_reports"));
  for (const name of ["dpr_open", "my_dprs", "site_attendance", "dpr_explain", "dpr_questions", "dpr_answer"]) assert.ok(site.tools.includes(name), name);
  assert.ok(!site.tools.some((t) => t === "dpr_bot_settings" || t.startsWith("ai_employee")));
  assert.deepEqual(site.prompts, ["dpr_followup"]);
  const ceo = await buildServer(env, { fetchImpl: whoami(["core", "site", "ai_team"]), log: quiet });
  for (const name of ["dpr_bot_settings", "ai_employees", "ai_employee_questions", "ai_employee_activity", "ai_employee_run", "ai_employee_resolve"]) {
    assert.ok(ceo.tools.includes(name), name);
  }
  assert.deepEqual(ceo.prompts, ["dpr_followup", "ai_team_report"]);
  const writes = TOOLS.filter((t) => t.readOnly === false).map((t) => t.name).sort();
  assert.deepEqual(writes, ["additional_salary_add", "additional_salary_submit", "ai_employee_resolve", "ai_employee_run", "arrears_set_reason", "attendance_approve", "dpr_add", "dpr_answer", "dpr_approve", "dpr_bot_settings", "dpr_fill", "dpr_open", "dpr_send"]);
});

test("bad keys leave only connection_status", async () => {
  const fetchImpl = fakeFetch({ "erp_ai.api.core.whoami": [401, { exc_type: "AuthenticationError" }] });
  const { tools } = await buildServer(env, { fetchImpl, log: quiet });
  assert.deepEqual(tools, ["connection_status"]);
});

test("client sends the token header and drops empty arguments", async () => {
  let seen;
  const client = new ErpClient({ ...{ baseUrl: env.ERP_BASE_URL, apiKey: "k", apiSecret: "s" }, fetchImpl: async (url, init) => {
    seen = { url, init };
    return { ok: true, status: 200, text: async () => JSON.stringify({ message: { ok: 1 } }) };
  } });
  assert.deepEqual(await client.call("erp_ai.api.site.manpower", { company: "MRG", project: "", to_date: undefined }), { ok: 1 });
  assert.equal(seen.url, "https://erp.example.com/api/method/erp_ai.api.site.manpower");
  assert.equal(seen.init.headers.Authorization, "token k:s");
  assert.deepEqual(JSON.parse(seen.init.body), { company: "MRG" });
});
