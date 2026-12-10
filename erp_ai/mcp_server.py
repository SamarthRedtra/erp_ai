"""Remote MCP server for claude.ai (web, mobile) and any MCP client that can reach the ERP.

Endpoint:  https://<site>/api/method/erp_ai.mcp_server.handle

Transport: MCP "Streamable HTTP", stateless, JSON responses only (no SSE stream).
Auth:      Frappe's built-in OAuth 2 provider. claude.ai discovers it through
           /.well-known/oauth-protected-resource and /.well-known/oauth-authorization-server,
           registers itself (dynamic client registration) and the user signs in with their ERP login.
           API-key auth ("Authorization: token key:secret") also works for desktop clients.

Every tool runs the same erp_ai.api endpoint the desktop connector uses, so role checks,
company/project scope and the MCP Request Log audit apply unchanged. All tools are read-only.
"""

import inspect
import json

import frappe
from frappe.utils import cstr, strip_html
from werkzeug.wrappers import Response

import erp_ai
from erp_ai.api import accounts, approvals, ceo, core, hr, raven, site
from erp_ai.api._base import allowed_toolsets

SUPPORTED_PROTOCOL_VERSIONS = ["2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05"]

INSTRUCTIONS = """You are connected to MRG AI ERP, the MRG Group ERP (ERPNext) for two companies: SKADA CONSTRUCTION L.L.C ("SKADA") and M R G INSULATION WORKS L.L.C ("MRG"). Amounts are AED.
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
- Show money with thousands separators and 2 decimals. Keep answers short; offer a table if the user wants detail.
- Results carry links into the ERP: "url" on each document and "open_in_erp" on lists and summaries. When you name a document or give a total, make it a markdown link with that URL (e.g. [PDC-1255](url), or "open in ERP") so the user can open it in one click. Never invent or edit these links.
- These tools are read-only. Nothing can be approved, paid or changed from here."""

# ---------------------------------------------------------------- tool catalogue (JSON Schema)

DATE = {"type": "string", "pattern": r"^\d{4}-\d{2}-\d{2}$"}


def _date(description):
	return {**DATE, "description": description}


COMPANY = {
	"type": "string",
	"description": 'Company name or short hint: "SKADA" or "MRG". Leave empty for all companies the user can see.',
}
PROJECT = {
	"type": "string",
	"description": 'Project ID (e.g. "1160", "SKD-46"), project number, or part of the project name.',
}
FILTERS = {
	"description": 'E.g. {"supplier": "X", "transaction_date": [">=", "2026-11-01"], "docstatus": 1} or [["field","op",value]].',
	"anyOf": [{"type": "object"}, {"type": "array", "items": {"type": "array"}}],
}


def _enum(values, description=None):
	out = {"type": "string", "enum": values}
	if description:
		out["description"] = description
	return out


def _int(minimum, maximum, description=None):
	out = {"type": "integer", "minimum": minimum, "maximum": maximum}
	if description:
		out["description"] = description
	return out


LIMIT = _int(1, 500, "How many individual items to list (default 100; totals always cover all).")

TOOLS = [
	# core
	dict(name="whoami", toolset="core", fn=core.whoami, title="Who am I in the ERP",
		description="Shows which ERP user is signed in, their roles, companies, projects and which report areas they can use. Call this first if unsure what the user may see.",
		properties={}),
	dict(name="find_records", toolset="core", fn=core.find_records, title="Search ERP records",
		description='Search any ERP document type the user can read (e.g. "Purchase Order", "Purchase Invoice", "Payment Entry", "Project", "Employee", "Daily Progress Record", "Post Dated Cheques"). Use ERP field names in filters. Prefer the specific report tools when one fits.',
		properties={
			"doctype": {"type": "string", "description": 'ERP document type, e.g. "Purchase Order".'},
			"filters": FILTERS,
			"fields": {"type": "array", "items": {"type": "string"}, "description": "Field names to return (default: list-view fields)."},
			"order_by": {"type": "string", "description": 'E.g. "posting_date desc".'},
			"limit": _int(1, 500, "Max rows (default 50)."),
		}, required=["doctype"]),
	dict(name="count_records", toolset="core", fn=core.count_records, title="Count ERP records",
		description="Count documents of a type matching filters (same filter format as find_records).",
		properties={"doctype": {"type": "string"}, "filters": FILTERS}, required=["doctype"]),
	dict(name="get_record", toolset="core", fn=core.get_record, title="Open one ERP record",
		description="Open one document with its line items, e.g. a Purchase Order, PDC or DPR, by its ID.",
		properties={"doctype": {"type": "string"}, "name": {"type": "string", "description": 'Document ID, e.g. "SKD-LPO-00494" or "PDC-1255".'}},
		required=["doctype", "name"]),
	dict(name="list_reports", toolset="core", fn=core.list_reports, title="List ERP reports",
		description="List the ERP reports the user may run (ERPNext standard plus the company's own). Use with report_filters and run_report.",
		properties={"search": {"type": "string", "description": 'Part of the report name, e.g. "Payable".'}, "module": {"type": "string"}}),
	dict(name="report_filters", toolset="core", fn=core.report_filters, title="Report filters",
		description="Show a report's filters (names, types, which are required) before running it.",
		properties={"report_name": {"type": "string"}}, required=["report_name"]),
	dict(name="run_report", toolset="core", fn=core.run_report, title="Run an ERP report",
		description="Run any ERP report the user may access, with filters. Returns columns and rows (max 500).",
		properties={
			"report_name": {"type": "string"},
			"filters": {"type": "object", "description": 'E.g. {"company": "SKADA CONSTRUCTION L.L.C", "from_date": "2026-11-01", "to_date": "2026-11-30"}'},
			"limit": _int(1, 500),
		}, required=["report_name"]),
	dict(name="cheques_to_sign", toolset="core", fn=accounts.cheques_to_sign, title="Cheques waiting for signature",
		description='Pay cheques marked "To Sign" in the ERP, with totals per signatory. Default is the cheques waiting for the current user; for the CEO this also includes cheques with no signatory chosen yet. Accounts users and the CEO can ask for "all" or another signatory. Also reports open cheques entered before signing was tracked.',
		properties={"company": COMPANY, "signatory": {"type": "string", "description": '"me" (default), "all", or the signatory\'s ERP email.'}, "limit": LIMIT}),
	# site
	dict(name="dpr_summary", toolset="site", fn=site.dpr_summary, title="DPR summary",
		description="How many Daily Progress Records (DPRs) were made, work quantity done and cost (material, labour, etc.), grouped by project, date, person who entered them, BOQ line or company. Default is today.",
		properties={
			"from_date": _date("Start date (default today)."),
			"to_date": _date("End date (default today)."),
			"company": COMPANY,
			"project": PROJECT,
			"group_by": _enum(["project", "date", "created_by", "boq_item", "company"]),
			"created_by": {"type": "string", "description": '"me" or a user email, to count one person\'s DPRs.'},
			"date_basis": _enum(["work_date", "entered_on"], "work_date = the DPR's date (default); entered_on = when it was keyed in."),
			"list_limit": _int(0, 500, "How many individual DPRs to list (default 30, 0 for none)."),
		}),
	dict(name="manpower", toolset="site", fn=site.manpower, title="Manpower on site",
		description="Workers on site from Daily Roster: worker-days per project, date, engineer or company. Default is today.",
		properties={"from_date": _date("Start date."), "to_date": _date("End date."), "company": COMPANY, "project": PROJECT,
			"group_by": _enum(["project", "date", "engineer", "company"])}),
	dict(name="dpr_missing", toolset="site", fn=site.dpr_missing, title="Missing DPRs",
		description="Project-days where a Daily Roster exists but no DPR was made (and DPRs without a roster). Default is the last 7 days.",
		properties={"from_date": _date("Start date."), "to_date": _date("End date."), "company": COMPANY, "project": PROJECT}),
	dict(name="material_consumption", toolset="site", fn=site.material_consumption, title="Material consumption",
		description="Materials issued/consumed at site (Material Issue stock entries from DPRs, bulk issues and auto-consumed consumables): quantity and value by item, project, date, source or warehouse. Default is today.",
		properties={"from_date": _date("Start date."), "to_date": _date("End date."), "company": COMPANY, "project": PROJECT,
			"item": {"type": "string", "description": "Item code or part of the item name."},
			"group_by": _enum(["item", "project", "date", "source", "warehouse"]), "warehouse": {"type": "string"}}),
	dict(name="labour_cost", toolset="labour", fn=site.labour_cost, title="Labour cost",
		description="Labour cost per project or per day: Daily Roster worker-days x each worker's daily rate (salary/30) plus overtime from Overtime Slips. Per-employee view only for HR Manager, Accounts Manager and CEO. Default is today.",
		properties={"from_date": _date("Start date."), "to_date": _date("End date."), "company": COMPANY, "project": PROJECT,
			"group_by": _enum(["project", "date", "employee"])}),
	# purchase
	dict(name="pending_approvals", toolset="purchase", fn=approvals.pending_approvals, title="Pending approvals",
		description='Approvals waiting: manual LPOs, LPO price changes, new catalogue items, buying price requests and quotations. stage "mine" (default) shows what waits for the user\'s role (CEO -> Pending CEO, accounts -> Pending Accounts).',
		properties={"company": COMPANY, "stage": _enum(["mine", "Pending CEO", "Pending Accounts", "all"])}),
	# accounts
	dict(name="cheques_due", toolset="accounts", fn=accounts.cheques_due, title="Cheques due",
		description="Post-dated cheques due in a date range (default next 30 days) plus overdue unpaid ones, by week and bank. Cheques with impossible dates are listed separately.",
		properties={"from_date": _date("Start date (default today)."), "to_date": _date("End date (default 30 days after start)."),
			"company": COMPANY, "payment_type": _enum(["Pay", "Receive"], "Pay = cheques we issued (default); Receive = cheques from customers."),
			"include_overdue": {"type": "boolean"}, "project": PROJECT,
			"party": {"type": "string", "description": "Supplier/customer name or part of it."}, "limit": LIMIT}),
	dict(name="cheque_lookup", toolset="accounts", fn=accounts.cheque_lookup, title="Cheque lookup",
		description="Everything about one cheque number: PDC, payment entry, invoices, projects.",
		properties={"cheque_no": {"type": "string"}}, required=["cheque_no"]),
	dict(name="bank_balances", toolset="accounts", fn=accounts.bank_balances, title="Bank balances",
		description="Book balance of each bank account from the general ledger, and the last reconciled date in the ERP.",
		properties={"company": COMPANY, "as_of": _date("Balance date (default today).")}),
	dict(name="payables_forecast", toolset="accounts", fn=accounts.payables_forecast, title="Payables forecast",
		description="Pending payables up to a date: bank payments issued after the last reconciled date that have not cleared, plus Pay PDCs due, by period and bank, with returned cheques and wrong dates flagged.",
		properties={"to_date": _date("Forecast up to this date (YYYY-MM-DD)."), "company": COMPANY,
			"reconciled_till": _date("Bank reconciled up to this date (default yesterday)."), "limit": LIMIT},
		required=["to_date"]),
	# ceo
	dict(name="daily_brief", toolset="ceo", fn=ceo.daily_brief, title="CEO daily brief",
		description="One-call summary of a day (default yesterday): DPRs and site work, manpower, materials issued, labour cost, payments made and received, cheques due in the next 7 days, cheques to sign, approvals waiting for the CEO, bank balances, what looks stuck in project chats (last 3 days), and attendance and expiring employee documents.",
		properties={"date": _date("Day to summarise (default yesterday)."), "company": COMPANY}),
	# hr (HR Manager, HR User and CEO only)
	dict(name="hr_headcount", toolset="hr", fn=hr.hr_headcount, title="Headcount",
		description="Active employees grouped by department, designation, branch, nationality, employment type, gender, grade or company, plus who joined and who left in a period (default this month).",
		properties={"company": COMPANY, "group_by": _enum(["department", "designation", "branch", "nationality", "employment_type", "gender", "grade", "company"]),
			"from_date": _date("Joiners/leavers from (default first of this month)."), "to_date": _date("Joiners/leavers to (default today).")}),
	dict(name="attendance_summary", toolset="hr", fn=hr.attendance_summary, title="Attendance",
		description="Attendance for a day or period (default today): present, absent, on leave, half day, late entries, and employees with no attendance marked on a working day. For a single day it lists everyone not present or late.",
		properties={"from_date": _date("Start date (default today)."), "to_date": _date("End date (default today)."), "company": COMPANY,
			"group_by": _enum(["status", "date", "department", "employee", "project"]), "department": {"type": "string", "description": "Part of a department name."},
			"employee": {"type": "string", "description": "Employee ID or name."}}),
	dict(name="leave_summary", toolset="hr", fn=hr.leave_summary, title="Leave",
		description="Who is on approved leave in a period (default today), leave applications waiting for approval, and, for one employee, their leave balance by leave type.",
		properties={"from_date": _date("Start date (default today)."), "to_date": _date("End date (default today)."), "company": COMPANY,
			"employee": {"type": "string", "description": "Employee ID or name, for one person's leave and balance."}}),
	dict(name="payroll_summary", toolset="hr", fn=hr.payroll_summary, title="Payroll",
		description="Payroll for a month (default the latest month with salary slips): salary slips draft/submitted with gross, deductions and net, totals by department/designation/branch/employee, payroll entries, additional salary by component, overtime, employees without a slip, outstanding employee advances.",
		properties={"month": {"type": "string", "pattern": r"^\d{4}-\d{2}$", "description": "Month as YYYY-MM."},
			"from_date": _date("Or a start date (slips whose period starts in the range)."), "to_date": _date("End date."), "company": COMPANY,
			"group_by": _enum(["department", "designation", "branch", "employee", "payroll_entry"])}),
	dict(name="hr_document_expiry", toolset="hr", fn=hr.hr_document_expiry, title="Document expiry",
		description="Active employees whose visa, Emirates ID, passport, medical insurance or driving licence has expired or expires within N days (default 60), with counts per document.",
		properties={"within_days": _int(0, 366, "Look ahead this many days (default 60)."),
			"document": _enum(["all", "visa", "emirates_id", "passport", "medical_insurance", "driving_license"]),
			"company": COMPANY, "include_expired": {"type": "boolean", "description": "Include documents already expired (default true)."}}),
	dict(name="employee_profile", toolset="hr", fn=hr.employee_profile, title="Employee profile",
		description="One employee: job details, document expiry dates, current salary, leave balance, this month's attendance, last salary slip and outstanding advances.",
		properties={"employee": {"type": "string", "description": "Employee ID or name."}}, required=["employee"]),
	# raven (project chat; CEO sees every project channel, others only their own)
	dict(name="project_issues", toolset="raven", fn=raven.project_issues, title="What is stuck on projects",
		description="Scans project Raven channels (default open projects, last 14 days) for what looks stuck: asks and problems where the @mentioned person has not answered, the same thing raised again, urgent or blocked items, material not received, and project channels that went quiet. Grouped by project, worst first.",
		properties={"project": PROJECT, "company": COMPANY, "days": _int(1, 90, "Look back this many days (default 14)."), "limit": _int(1, 500, "Max projects (default 100).")}),
	dict(name="project_update", toolset="raven", fn=raven.project_update, title="Project update",
		description="One project's picture for the last N days (default 7): project status and dates, chat activity by person, daily activity reports, what looks stuck and who it waits on, the latest 40 messages, and DPRs and manpower from the ERP when the user may see them.",
		properties={"project": PROJECT, "days": _int(1, 90, "Look back this many days (default 7).")}, required=["project"]),
	dict(name="project_channels", toolset="raven", fn=raven.project_channels, title="Project channels",
		description="The project Raven channels the user can read, with activity over the last N days (default 7): messages, people, daily reports, days since anyone wrote, flagged and unanswered items, links to the channel and the project.",
		properties={"company": COMPANY, "project": PROJECT, "status": _enum(["open", "completed", "all"], "Project status (default open)."),
			"days": _int(1, 90, "Look back this many days (default 7)."), "sort": _enum(["attention", "activity", "quiet", "project"], "Default attention."), "limit": _int(1, 500)}),
	dict(name="project_messages", toolset="raven", fn=raven.project_messages, title="Read project chat",
		description="Messages of one project's Raven channel, including thread replies, for a period (default the last 3 days), oldest first, with sender, mentions, replies, files, linked ERP documents and a link to each message. Filter by text or sender.",
		properties={"project": PROJECT, "from_date": _date("Start date (default 2 days ago)."), "to_date": _date("End date (default today)."),
			"search": {"type": "string", "description": "Only messages containing this text."}, "sender": {"type": "string", "description": "Part of the sender's name or email."},
			"include_bots": {"type": "boolean", "description": "Include ERP notifications and system messages (default false)."}, "limit": _int(1, 500, "Max messages (default 200; newest kept).")},
		required=["project"]),
]  # fmt: skip

TOOLS_BY_NAME = {t["name"]: t for t in TOOLS}

# ---------------------------------------------------------------- prompts (ready-made checks)

PROMPTS = [
	dict(name="project_update", toolset="raven", title="Project update",
		description="Where one project stands and what is stuck, from its Raven channel and the ERP.",
		arguments=[{"name": "project", "description": 'Project ID or name, e.g. "1188" or "UNEC".', "required": True},
			{"name": "days", "description": "How many days back (default 7).", "required": False}],
		text="""Give me an update on project {project} for the last {days} days.
Use project_update, and project_messages when you need more of the conversation to understand an item.
Report briefly:
1. Where the work stands: status, dates, latest daily activity, DPRs and manpower.
2. What is stuck or waiting: what, who raised it, who it is waiting on and since when, with a link to the message. Read each flagged message and leave out anything that was resolved later.
3. Problems or disputes raised.
4. What I should push, decide or follow up, and with whom."""),
	dict(name="stuck_projects", toolset="raven", title="What is stuck",
		description="Scan all your open projects' Raven channels for anything stuck, waiting or urgent.",
		arguments=[{"name": "days", "description": "How many days back (default 7).", "required": False}],
		text="""Check all my open projects for anything stuck in the last {days} days.
Use project_issues, then project_messages for the projects that look worst to confirm each item.
Give me a short list ranked by urgency: project, what is stuck, who it is waiting on, since when, and a link to the message. Leave out anything that later messages show was resolved.
Then list the open projects whose channel has gone quiet, with how many days."""),
]  # fmt: skip
PROMPT_DEFAULTS = {"days": "7"}
PROMPTS_BY_NAME = {p["name"]: p for p in PROMPTS}


def _prompt_definition(p):
	return {
		"name": p["name"],
		"title": p["title"],
		"description": p["description"],
		"arguments": p["arguments"],
	}


def _get_prompt(msg_id, params):
	prompt = PROMPTS_BY_NAME.get((params or {}).get("name"))
	if not prompt or prompt["toolset"] not in allowed_toolsets():
		return _error(msg_id, -32602, f"Unknown or not permitted prompt: {(params or {}).get('name')}")
	args = {**PROMPT_DEFAULTS, **{k: str(v) for k, v in ((params or {}).get("arguments") or {}).items() if v}}
	missing = [a["name"] for a in prompt["arguments"] if a.get("required") and not args.get(a["name"])]
	if missing:
		return _error(msg_id, -32602, f"Missing argument(s): {', '.join(missing)}")
	text = prompt["text"].format(**{a["name"]: args.get(a["name"], "") for a in prompt["arguments"]})
	return _result(
		msg_id,
		{
			"description": prompt["description"],
			"messages": [{"role": "user", "content": {"type": "text", "text": text}}],
		},
	)


def _tool_definition(t):
	schema = {"type": "object", "properties": t["properties"], "additionalProperties": False}
	if t.get("required"):
		schema["required"] = t["required"]
	return {
		"name": t["name"],
		"title": t["title"],
		"description": t["description"],
		"inputSchema": schema,
		"annotations": {"title": t["title"], "readOnlyHint": True, "openWorldHint": False},
	}


# ---------------------------------------------------------------- JSON-RPC


def _http(status, body=None, headers=None):
	response = Response(status=status)
	if body is not None:
		response.mimetype = "application/json"
		response.data = frappe.as_json(body, indent=None)
	for key, value in (headers or {}).items():
		response.headers[key] = value
	return response


def _unauthorized():
	from frappe.integrations.oauth2 import get_resource_url

	return _http(
		401,
		{"error": "unauthorized", "error_description": "Sign in to the ERP to use this connector."},
		{
			"WWW-Authenticate": f'Bearer resource_metadata="{get_resource_url()}/.well-known/oauth-protected-resource"'
		},
	)


def _error(msg_id, code, message):
	return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}


def _result(msg_id, result):
	return {"jsonrpc": "2.0", "id": msg_id, "result": result}


def _last_message(exc):
	"""Readable text for an ERP exception (frappe.throw puts it in message_log)."""
	text = ""
	for entry in reversed(frappe.local.message_log or []):
		message = entry.get("message") if isinstance(entry, dict) else entry
		if message:
			text = cstr(message)
			break
	frappe.local.message_log = []
	text = text or cstr(exc) or exc.__class__.__name__
	if isinstance(exc, frappe.PermissionError) and not cstr(exc) and not text.strip():
		text = "Not permitted for your ERP user."
	return strip_html(text).strip()


def _call_tool(params):
	name = (params or {}).get("name")
	args = (params or {}).get("arguments") or {}
	tool = TOOLS_BY_NAME.get(name)
	if not tool or tool["toolset"] not in allowed_toolsets():
		return {
			"content": [{"type": "text", "text": f"Unknown or not permitted tool: {name}"}],
			"isError": True,
		}
	if not isinstance(args, dict):
		return {"content": [{"type": "text", "text": "arguments must be an object"}], "isError": True}
	accepted = set(inspect.signature(tool["fn"]).parameters)
	unknown = sorted(set(args) - accepted)
	if unknown:
		return {
			"content": [{"type": "text", "text": f"Unknown argument(s): {', '.join(unknown)}"}],
			"isError": True,
		}
	try:
		result = tool["fn"](**args)
	except Exception as e:
		return {"content": [{"type": "text", "text": _last_message(e)}], "isError": True}
	return {"content": [{"type": "text", "text": frappe.as_json(result, indent=1)}], "isError": False}


def _dispatch(message):
	if not isinstance(message, dict) or message.get("jsonrpc") != "2.0" or "method" not in message:
		return _error(message.get("id") if isinstance(message, dict) else None, -32600, "Invalid Request")
	msg_id = message.get("id")
	method = message["method"]
	params = message.get("params") or {}
	is_notification = "id" not in message

	if method == "initialize":
		requested = params.get("protocolVersion")
		version = requested if requested in SUPPORTED_PROTOCOL_VERSIONS else SUPPORTED_PROTOCOL_VERSIONS[0]
		return _result(
			msg_id,
			{
				"protocolVersion": version,
				"capabilities": {"tools": {"listChanged": False}, "prompts": {"listChanged": False}},
				"serverInfo": {"name": "mrg-ai-erp", "title": "MRG AI ERP", "version": erp_ai.__version__},
				"instructions": INSTRUCTIONS,
			},
		)
	if method == "ping":
		return _result(msg_id, {})
	if method == "tools/list":
		allowed = set(allowed_toolsets())
		return _result(msg_id, {"tools": [_tool_definition(t) for t in TOOLS if t["toolset"] in allowed]})
	if method == "tools/call":
		return _result(msg_id, _call_tool(params))
	if method == "prompts/list":
		allowed = set(allowed_toolsets())
		return _result(
			msg_id, {"prompts": [_prompt_definition(p) for p in PROMPTS if p["toolset"] in allowed]}
		)
	if method == "prompts/get":
		return _get_prompt(msg_id, params)
	if method == "resources/list":
		return _result(msg_id, {"resources": []})
	if is_notification:
		return None  # e.g. notifications/initialized, notifications/cancelled
	return _error(msg_id, -32601, f"Method not found: {method}")


@frappe.whitelist(allow_guest=True, methods=["GET", "POST", "DELETE"])
def handle():
	"""MCP Streamable HTTP endpoint."""
	request = frappe.request
	if request.method != "POST":
		# No server-initiated stream and no sessions: GET/DELETE are not supported.
		return _http(405, {"error": "Use POST"}, {"Allow": "POST"})

	if frappe.session.user == "Guest":
		return _unauthorized()

	try:
		payload = json.loads(request.get_data(as_text=True) or "null")
	except ValueError:
		return _http(400, _error(None, -32700, "Parse error"))

	if isinstance(payload, list):
		replies = [r for r in (_dispatch(m) for m in payload) if r is not None]
		return _http(200, replies) if replies else _http(202)

	reply = _dispatch(payload)
	return _http(202) if reply is None else _http(200, reply)
