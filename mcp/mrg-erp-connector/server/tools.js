// Tool catalogue. `toolset` must match the toolsets returned by erp_ai.api.core.whoami;
// a tool is only offered to users whose ERP roles unlock its toolset.
import { z } from "zod";

const date = (what) => z.string().regex(/^\d{4}-\d{2}-\d{2}$/, "Use YYYY-MM-DD").optional().describe(what);
const company = z
  .string()
  .optional()
  .describe('Company name or short hint: "SKADA" or "MRG". Leave empty for all companies the user can see.');
const project = z
  .string()
  .optional()
  .describe('Project ID (e.g. "1160", "SKD-46"), project number, or part of the project name.');

export const TOOLS = [
  // ---------------------------------------------------------------- core
  {
    name: "whoami",
    toolset: "core",
    method: "erp_ai.api.core.whoami",
    title: "Who am I in the ERP",
    description: "Shows which ERP user the connector runs as, their roles, companies, projects and which report areas they can use. Call this first if unsure what the user may see.",
    input: {},
  },
  {
    name: "find_records",
    toolset: "core",
    method: "erp_ai.api.core.find_records",
    title: "Search ERP records",
    description:
      'Search any ERP document type the user can read (e.g. "Purchase Order", "Purchase Invoice", "Payment Entry", "Project", "Employee", "Daily Progress Record", "Post Dated Cheques"). Use ERP field names in filters. Prefer the specific report tools when one fits.',
    input: {
      doctype: z.string().describe('ERP document type, e.g. "Purchase Order".'),
      filters: z
        .union([z.record(z.string(), z.any()), z.array(z.array(z.any()))])
        .optional()
        .describe('E.g. {"supplier": "X", "transaction_date": [">=", "2026-11-01"], "docstatus": 1} or [["field","op",value]].'),
      fields: z.array(z.string()).optional().describe("Field names to return (default: list-view fields)."),
      order_by: z.string().optional().describe('E.g. "posting_date desc".'),
      limit: z.number().int().min(1).max(500).optional().describe("Max rows (default 50)."),
    },
  },
  {
    name: "count_records",
    toolset: "core",
    method: "erp_ai.api.core.count_records",
    title: "Count ERP records",
    description: "Count documents of a type matching filters (same filter format as find_records).",
    input: {
      doctype: z.string(),
      filters: z.union([z.record(z.string(), z.any()), z.array(z.array(z.any()))]).optional(),
    },
  },
  {
    name: "get_record",
    toolset: "core",
    method: "erp_ai.api.core.get_record",
    title: "Open one ERP record",
    description: "Open one document with its line items, e.g. a Purchase Order, PDC or DPR, by its ID.",
    input: { doctype: z.string(), name: z.string().describe('Document ID, e.g. "SKD-LPO-00494" or "PDC-1255".') },
  },
  {
    name: "list_reports",
    toolset: "core",
    method: "erp_ai.api.core.list_reports",
    title: "List ERP reports",
    description: "List the ERP reports the user may run (ERPNext standard plus the company's own). Use with report_filters and run_report.",
    input: { search: z.string().optional().describe('Part of the report name, e.g. "Payable".'), module: z.string().optional() },
  },
  {
    name: "report_filters",
    toolset: "core",
    method: "erp_ai.api.core.report_filters",
    title: "Report filters",
    description: "Show a report's filters (names, types, which are required) before running it.",
    input: { report_name: z.string() },
  },
  {
    name: "run_report",
    toolset: "core",
    method: "erp_ai.api.core.run_report",
    title: "Run an ERP report",
    description: "Run any ERP report the user may access, with filters. Returns columns and rows (max 500).",
    input: {
      report_name: z.string(),
      filters: z.record(z.string(), z.any()).optional().describe('E.g. {"company": "SKADA CONSTRUCTION L.L.C", "from_date": "2026-11-01", "to_date": "2026-11-30"}'),
      limit: z.number().int().min(1).max(500).optional(),
    },
  },
  {
    name: "cheques_to_sign",
    toolset: "core",
    method: "erp_ai.api.accounts.cheques_to_sign",
    title: "Cheques waiting for signature",
    description: 'Pay cheques marked "To Sign" in the ERP, with totals per signatory. Default is the cheques waiting for the current user; for the CEO this also includes cheques with no signatory chosen yet. Accounts users and the CEO can ask for "all" or another signatory. Also reports open cheques entered before signing was tracked.',
    input: {
      company,
      signatory: z.string().optional().describe('"me" (default), "all", or the signatory\'s ERP email.'),
      limit: z.number().int().min(1).max(500).optional(),
    },
  },
  // ---------------------------------------------------------------- site
  {
    name: "dpr_summary",
    toolset: "site",
    method: "erp_ai.api.site.dpr_summary",
    title: "DPR summary",
    description:
      "How many Daily Progress Records (DPRs) were made, work quantity done and cost (material, labour, etc.), grouped by project, date, person who entered them, BOQ line or company. Default is today.",
    input: {
      from_date: date("Start date (default today)."),
      to_date: date("End date (default today)."),
      company,
      project,
      group_by: z.enum(["project", "date", "created_by", "boq_item", "company"]).optional(),
      created_by: z.string().optional().describe('"me" or a user email, to count one person\'s DPRs.'),
      date_basis: z.enum(["work_date", "entered_on"]).optional().describe("work_date = the DPR's date (default); entered_on = when it was keyed in."),
      list_limit: z.number().int().min(0).max(500).optional().describe("How many individual DPRs to list (default 30, 0 for none)."),
    },
  },
  {
    name: "manpower",
    toolset: "site",
    method: "erp_ai.api.site.manpower",
    title: "Manpower on site",
    description: "Workers on site from Daily Roster: worker-days per project, date, engineer or company. Default is today.",
    input: { from_date: date("Start date."), to_date: date("End date."), company, project, group_by: z.enum(["project", "date", "engineer", "company"]).optional() },
  },
  {
    name: "dpr_missing",
    toolset: "site",
    method: "erp_ai.api.site.dpr_missing",
    title: "Missing DPRs",
    description: "Project-days where a Daily Roster exists but no DPR was made (and DPRs without a roster). Default is the last 7 days.",
    input: { from_date: date("Start date."), to_date: date("End date."), company, project },
  },
  {
    name: "material_consumption",
    toolset: "site",
    method: "erp_ai.api.site.material_consumption",
    title: "Material consumption",
    description:
      "Materials issued/consumed at site (Material Issue stock entries from DPRs, bulk issues and auto-consumed consumables): quantity and value by item, project, date, source or warehouse. Default is today.",
    input: {
      from_date: date("Start date."),
      to_date: date("End date."),
      company,
      project,
      item: z.string().optional().describe("Item code or part of the item name."),
      group_by: z.enum(["item", "project", "date", "source", "warehouse"]).optional(),
      warehouse: z.string().optional(),
    },
  },
  {
    name: "labour_cost",
    toolset: "labour",
    method: "erp_ai.api.site.labour_cost",
    title: "Labour cost",
    description:
      "Labour cost per project or per day: Daily Roster worker-days x each worker's daily rate (salary/30) plus overtime from Overtime Slips. Per-employee view only for HR Manager, Accounts Manager and CEO. Default is today.",
    input: { from_date: date("Start date."), to_date: date("End date."), company, project, group_by: z.enum(["project", "date", "employee"]).optional() },
  },
  // ---------------------------------------------------------------- purchase
  {
    name: "pending_approvals",
    toolset: "purchase",
    method: "erp_ai.api.approvals.pending_approvals",
    title: "Pending approvals",
    description:
      'Approvals waiting: manual LPOs, LPO price changes, new catalogue items, buying price requests and quotations. stage "mine" (default) shows what waits for the user\'s role (CEO -> Pending CEO, accounts -> Pending Accounts).',
    input: { company, stage: z.enum(["mine", "Pending CEO", "Pending Accounts", "all"]).optional() },
  },
  // ---------------------------------------------------------------- accounts
  {
    name: "cheques_due",
    toolset: "accounts",
    method: "erp_ai.api.accounts.cheques_due",
    title: "Cheques due",
    description: "Post-dated cheques due in a date range (default next 30 days) plus overdue unpaid ones, by week and bank. Cheques with impossible dates are listed separately.",
    input: {
      from_date: date("Start date (default today)."),
      to_date: date("End date (default 30 days after start)."),
      company,
      payment_type: z.enum(["Pay", "Receive"]).optional().describe("Pay = cheques we issued (default); Receive = cheques from customers."),
      include_overdue: z.boolean().optional(),
      project,
      party: z.string().optional().describe("Supplier/customer name or part of it."),
      limit: z.number().int().min(1).max(500).optional().describe("How many individual items to list (default 100; totals always cover all)."),
    },
  },
  {
    name: "cheque_lookup",
    toolset: "accounts",
    method: "erp_ai.api.accounts.cheque_lookup",
    title: "Cheque lookup",
    description: "Everything about one cheque number: PDC, payment entry, invoices, projects.",
    input: { cheque_no: z.string() },
  },
  {
    name: "bank_balances",
    toolset: "accounts",
    method: "erp_ai.api.accounts.bank_balances",
    title: "Bank balances",
    description: "Book balance of each bank account from the general ledger, and the last reconciled date in the ERP.",
    input: { company, as_of: date("Balance date (default today).") },
  },
  {
    name: "payables_forecast",
    toolset: "accounts",
    method: "erp_ai.api.accounts.payables_forecast",
    title: "Payables forecast",
    description:
      "Pending payables up to a date: bank payments issued after the last reconciled date that have not cleared, plus Pay PDCs due, by period and bank, with returned cheques and wrong dates flagged.",
    input: {
      to_date: z.string().regex(/^\d{4}-\d{2}-\d{2}$/).describe("Forecast up to this date (YYYY-MM-DD)."),
      company,
      reconciled_till: date("Bank reconciled up to this date (default yesterday)."),
      limit: z.number().int().min(1).max(500).optional().describe("How many individual items to list (default 100; totals always cover all)."),
    },
  },
  // ---------------------------------------------------------------- ceo
  {
    name: "daily_brief",
    toolset: "ceo",
    method: "erp_ai.api.ceo.daily_brief",
    title: "CEO daily brief",
    description:
      "One-call summary of a day (default yesterday): DPRs and site work, manpower, materials issued, labour cost, payments made and received, cheques due in the next 7 days, cheques to sign, approvals waiting for the CEO, bank balances, what looks stuck in project chats (last 3 days), and attendance and expiring employee documents.",
    input: { date: date("Day to summarise (default yesterday)."), company },
  },
  // ---------------------------------------------------------------- hr (HR Manager, HR User and CEO only)
  {
    name: "hr_headcount",
    toolset: "hr",
    method: "erp_ai.api.hr.hr_headcount",
    title: "Headcount",
    description:
      "Active employees grouped by department, designation, branch, nationality, employment type, gender, grade or company, plus who joined and who left in a period (default this month).",
    input: {
      company,
      group_by: z
        .enum(["department", "designation", "branch", "nationality", "employment_type", "gender", "grade", "company"])
        .optional(),
      from_date: date("Joiners/leavers from (default first of this month)."),
      to_date: date("Joiners/leavers to (default today)."),
    },
  },
  {
    name: "attendance_summary",
    toolset: "hr",
    method: "erp_ai.api.hr.attendance_summary",
    title: "Attendance",
    description:
      "Attendance for a day or period (default today): present, absent, on leave, half day, late entries, and employees with no attendance marked on a working day. For a single day it lists everyone not present or late.",
    input: {
      from_date: date("Start date (default today)."),
      to_date: date("End date (default today)."),
      company,
      group_by: z.enum(["status", "date", "department", "employee", "project"]).optional(),
      department: z.string().optional().describe("Part of a department name."),
      employee: z.string().optional().describe("Employee ID or name."),
    },
  },
  {
    name: "leave_summary",
    toolset: "hr",
    method: "erp_ai.api.hr.leave_summary",
    title: "Leave",
    description:
      "Who is on approved leave in a period (default today), leave applications waiting for approval, and, for one employee, their leave balance by leave type.",
    input: {
      from_date: date("Start date (default today)."),
      to_date: date("End date (default today)."),
      company,
      employee: z.string().optional().describe("Employee ID or name, for one person's leave and balance."),
    },
  },
  {
    name: "payroll_summary",
    toolset: "hr",
    method: "erp_ai.api.hr.payroll_summary",
    title: "Payroll",
    description:
      "Payroll for a month (default the latest month with salary slips): salary slips draft/submitted with gross, deductions and net, totals by department/designation/branch/employee, payroll entries, additional salary by component, overtime, employees without a slip, outstanding employee advances.",
    input: {
      month: z
        .string()
        .regex(/^\d{4}-\d{2}$/, "Use YYYY-MM")
        .optional()
        .describe("Month as YYYY-MM."),
      from_date: date("Or a start date (slips whose period starts in the range)."),
      to_date: date("End date."),
      company,
      group_by: z.enum(["department", "designation", "branch", "employee", "payroll_entry"]).optional(),
    },
  },
  {
    name: "hr_document_expiry",
    toolset: "hr",
    method: "erp_ai.api.hr.hr_document_expiry",
    title: "Document expiry",
    description:
      "Active employees whose visa, Emirates ID, passport, medical insurance or driving licence has expired or expires within N days (default 60), with counts per document.",
    input: {
      within_days: z.number().int().min(0).max(366).optional().describe("Look ahead this many days (default 60)."),
      document: z.enum(["all", "visa", "emirates_id", "passport", "medical_insurance", "driving_license"]).optional(),
      company,
      include_expired: z.boolean().optional().describe("Include documents already expired (default true)."),
    },
  },
  {
    name: "employee_profile",
    toolset: "hr",
    method: "erp_ai.api.hr.employee_profile",
    title: "Employee profile",
    description:
      "One employee: job details, document expiry dates, current salary, leave balance, this month's attendance, last salary slip and outstanding advances.",
    input: { employee: z.string().describe("Employee ID or name.") },
  },
  // ---------------------------------------------------------------- raven (project chat; CEO sees every project channel, others only their own)
  {
    name: "project_issues",
    toolset: "raven",
    method: "erp_ai.api.raven.project_issues",
    title: "What is stuck on projects",
    description:
      "Scans project Raven channels (default open projects, last 14 days) for what looks stuck: asks and problems where the @mentioned person has not answered, the same thing raised again, urgent or blocked items, material not received, and project channels that went quiet. Grouped by project, worst first.",
    input: {
      project,
      company,
      days: z.number().int().min(1).max(90).optional().describe("Look back this many days (default 14)."),
      limit: z.number().int().min(1).max(500).optional().describe("Max projects (default 100)."),
    },
  },
  {
    name: "project_update",
    toolset: "raven",
    method: "erp_ai.api.raven.project_update",
    title: "Project update",
    description:
      "One project's picture for the last N days (default 7): project status and dates, chat activity by person, daily activity reports, what looks stuck and who it waits on, the latest 40 messages, and DPRs and manpower from the ERP when the user may see them.",
    input: {
      project: z.string().describe('Project ID (e.g. "1160", "SKD-46"), project number, or part of the project name.'),
      days: z.number().int().min(1).max(90).optional().describe("Look back this many days (default 7)."),
    },
  },
  {
    name: "project_channels",
    toolset: "raven",
    method: "erp_ai.api.raven.project_channels",
    title: "Project channels",
    description:
      "The project Raven channels the user can read, with activity over the last N days (default 7): messages, people, daily reports, days since anyone wrote, flagged and unanswered items, links to the channel and the project.",
    input: {
      company,
      project,
      status: z.enum(["open", "completed", "all"]).optional().describe("Project status (default open)."),
      days: z.number().int().min(1).max(90).optional().describe("Look back this many days (default 7)."),
      sort: z.enum(["attention", "activity", "quiet", "project"]).optional().describe("Default attention."),
      limit: z.number().int().min(1).max(500).optional(),
    },
  },
  {
    name: "project_messages",
    toolset: "raven",
    method: "erp_ai.api.raven.project_messages",
    title: "Read project chat",
    description:
      "Messages of one project's Raven channel, including thread replies, for a period (default the last 3 days), oldest first, with sender, mentions, replies, files, linked ERP documents and a link to each message. Filter by text or sender.",
    input: {
      project: z.string().describe('Project ID (e.g. "1160", "SKD-46"), project number, or part of the project name.'),
      from_date: date("Start date (default 2 days ago)."),
      to_date: date("End date (default today)."),
      search: z.string().optional().describe("Only messages containing this text."),
      sender: z.string().optional().describe("Part of the sender's name or email."),
      include_bots: z.boolean().optional().describe("Include ERP notifications and system messages (default false)."),
      limit: z.number().int().min(1).max(500).optional().describe("Max messages (default 200; newest kept)."),
    },
  },
];

// Ready-made checks, offered as prompts (same text as erp_ai/mcp_server.py PROMPTS).
export const PROMPTS = [
  {
    name: "project_update",
    toolset: "raven",
    title: "Project update",
    description: "Where one project stands and what is stuck, from its Raven channel and the ERP.",
    args: {
      project: z.string().describe('Project ID or name, e.g. "1188" or "UNEC".'),
      days: z.string().optional().describe("How many days back (default 7)."),
    },
    text: ({ project, days = "7" }) => `Give me an update on project ${project} for the last ${days} days.
Use project_update, and project_messages when you need more of the conversation to understand an item.
Report briefly:
1. Where the work stands: status, dates, latest daily activity, DPRs and manpower.
2. What is stuck or waiting: what, who raised it, who it is waiting on and since when, with a link to the message. Read each flagged message and leave out anything that was resolved later.
3. Problems or disputes raised.
4. What I should push, decide or follow up, and with whom.`,
  },
  {
    name: "stuck_projects",
    toolset: "raven",
    title: "What is stuck",
    description: "Scan all your open projects' Raven channels for anything stuck, waiting or urgent.",
    args: { days: z.string().optional().describe("How many days back (default 7).") },
    text: ({ days = "7" }) => `Check all my open projects for anything stuck in the last ${days} days.
Use project_issues, then project_messages for the projects that look worst to confirm each item.
Give me a short list ranked by urgency: project, what is stuck, who it is waiting on, since when, and a link to the message. Leave out anything that later messages show was resolved.
Then list the open projects whose channel has gone quiet, with how many days.`,
  },
];

export const INSTRUCTIONS = `You are connected to MRG AI ERP, the MRG Group ERP (ERPNext) for two companies: SKADA CONSTRUCTION L.L.C ("SKADA") and M R G INSULATION WORKS L.L.C ("MRG"). Amounts are AED.
Every answer comes from the ERP with the signed-in user's own permissions; if a tool is refused, say the user's ERP role does not allow it.

Glossary:
- DPR = Daily Progress Record (one per BOQ line, site and day; area_covered = quantity of work done).
- Daily Roster = who worked on which project each day (manpower).
- LPO = Purchase Order. Receive Note / GRN = Purchase Receipt.
- BOQ Bill and BOQ Item = the contract's bill of quantities lines; most costs carry project, BOQ Bill and BOQ Item.
- PDC = Post Dated Cheque. Pay = cheque we issued; Receive = cheque from a customer. Pending = not yet converted to a payment.
- Material consumption = Material Issue stock entries (from DPRs, bulk issue tool, auto-consumed consumables).
- Labour cost = Daily Roster worker-days x daily rate (salary/30) + overtime (Overtime Slips). DPR labour was only entered Feb-Sep 2026.
- Approvals run Pending Accounts -> Pending CEO.
- Raven = the company chat. Every project has its own Raven channel ("<project ID>-<short name>") where the site team posts daily activity, material requests, inspections and problems.
- HR: employees are on SKADA's payroll. Attendance = submitted Attendance records (biometric check-ins feed them). Visa, Emirates ID, passport, medical insurance and driving licence expiry dates are on the Employee record. HR tools are only offered to HR Manager, HR User and CEO; never pass HR details to anyone else.

Guidance:
- Dates are YYYY-MM-DD; "today" is in whoami. Resolve "yesterday", "this week", "last month" yourself.
- Prefer the specific tools (dpr_summary, manpower, material_consumption, labour_cost, cheques_due, payables_forecast, pending_approvals, daily_brief, and for HR: hr_headcount, attendance_summary, leave_summary, payroll_summary, hr_document_expiry, employee_profile). Use find_records / run_report for anything else.
- Project chat: project_issues = what looks stuck across projects; project_update = one project's full picture (chat, daily reports, DPRs, manpower); project_channels = which project channels are active, quiet or need attention; project_messages = read a project's conversation. Stuck flags come from keyword and @mention rules, so read the message before calling something stuck, and drop anything later messages show was resolved. Say what is stuck, who raised it, who it is waiting on and since when, and link the message with its url. Quote chat briefly; do not paste whole conversations. The CEO sees every project channel; others only the channels they are a member of; direct messages are never available.
- If a result says truncated, tell the user the list is partial.
- Read the notes returned with each result and mention any that affect the answer (e.g. missing data, wrong cheque dates).
- Show money with thousands separators and 2 decimals. Keep answers short; offer a table, Excel or PDF if the user wants detail.
- Results carry links into the ERP: "url" on each document and "open_in_erp" on lists and summaries. When you name a document or give a total, make it a markdown link with that URL (e.g. [PDC-1255](url), or "open in ERP") so the user can open it in one click. Never invent or edit these links.
- These tools are read-only. Nothing can be approved, paid or changed from here.`;
