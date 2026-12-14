"""AI employees (Raven bots that do a recurring job, e.g. the DPR Assistant): what they did, what
people did not explain, and controls.

All tools here are in the "ai_team" toolset, which only full access (CEO / System Manager) opens.
ai_employee_run and ai_employee_resolve post into Raven.
"""

import frappe
from frappe import _
from frappe.utils import add_days, getdate, today

from erp_ai.api._base import (
	ToolDenied,
	cap,
	date_range,
	doc_url,
	list_url,
	match_projects,
	project_scope,
	tool,
)

QUESTION = "AI Employee Question"
ACTIVITY = "AI Employee Activity"
STATUSES = {
	"not_explained": ["Open", "Not Clear", "Escalated"],
	"escalated": ["Escalated"],
	"not_clear": ["Not Clear"],
	"open": ["Open"],
	"answered": ["Answered"],
	"resolved": ["Resolved"],
	"all": None,
}


def _framework():
	if not frappe.db.exists("DocType", QUESTION):
		raise ToolDenied(_("AI employees are not installed on this site yet (update construction_management)."))
	from construction_management.ai_employees import questions, registry

	return registry, questions


def _one_project(project):
	if not project:
		return None
	found = match_projects(project)
	scope = project_scope()
	if scope is not None:
		found = [p for p in found if p in scope]
	if len(found) != 1:
		frappe.throw(_("Use one project ID; '{0}' matches {1} projects.").format(project, len(found)))
	return found[0]


def _employee_key(registry, employee):
	return registry.get_employee(employee).key if employee else None


@tool("ai_team")
def ai_employees(date=None):
	registry, _questions = _framework()
	day = getdate(date or today())
	team = []
	for employee in registry.get_employees().values():
		info = employee.describe(day)
		info["settings_url"] = list_url(info["settings"]) if info.get("settings") else None
		team.append(info)
	return {
		"date": str(day),
		"employees": team,
		"open_in_erp": list_url(QUESTION, {"status": ["in", STATUSES["not_explained"]]}),
		"notes": [
			"Each AI employee is a Raven bot with a job. 'today' is its own summary for the day; open_escalations = "
			"points that went to the CEO and are not closed; waiting_for_answers = questions people have not answered "
			"properly yet.",
			"Use ai_employee_questions for the points themselves and ai_employee_activity for what each bot did.",
		],
	}


@tool("ai_team")
def ai_employee_questions(employee=None, status=None, project=None, from_date=None, to_date=None, limit=None):
	registry, questions = _framework()
	status = (status or "not_explained").strip().lower().replace(" ", "_")
	if status not in STATUSES:
		frappe.throw(_("status must be one of {0}").format(", ".join(STATUSES)))
	filters = {}
	if STATUSES[status]:
		filters["status"] = ["in", STATUSES[status]]
	key = _employee_key(registry, employee)
	if key:
		filters["employee"] = key
	name = _one_project(project)
	if name:
		filters["project"] = name
	else:
		scope = project_scope()
		if scope is not None:
			filters["project"] = ["in", scope or [""]]
	if from_date or to_date or status in ("answered", "resolved", "all"):
		from_d, to_d = date_range(from_date, to_date, default_days=6)
		filters["asked_at"] = ["between", [f"{from_d} 00:00:00", f"{to_d} 23:59:59"]]
	rows = []
	for q in frappe.get_all(QUESTION, filters=filters, fields=["*"], order_by="asked_at desc"):
		row = questions.as_row(q)
		row["url"] = doc_url(QUESTION, q.name)
		if q.reference_name:
			row["reference_url"] = doc_url(q.reference_doctype, q.reference_name)
		rows.append(row)
	out = cap(rows, limit)
	out["open_in_erp"] = list_url(QUESTION, {k: v for k, v in filters.items() if k != "asked_at"})
	out["notes"] = [
		"A question is what a bot asked a person (e.g. the DPR Assistant asking a site engineer why material was far "
		"above the usual). Open = no answer; Not Clear = the answer gave no real reason (why_not_clear says why; the "
		"bot asked again once); Escalated = still not explained at the deadline, sent to the CEO's personal chat; "
		"Answered = a real reason was given; Resolved = closed by the CEO or a manager.",
		"raven_url opens the conversation in Raven. Judge the answers yourself too: the bot only filters out empty "
		"and vague ones.",
	]
	return out


@tool("ai_team")
def ai_employee_activity(employee=None, project=None, from_date=None, to_date=None, limit=None):
	registry, _questions = _framework()
	from_d, to_d = date_range(from_date or add_days(today(), -1), to_date)
	filters = {"creation": ["between", [f"{from_d} 00:00:00", f"{to_d} 23:59:59"]]}
	key = _employee_key(registry, employee)
	if key:
		filters["employee"] = key
	name = _one_project(project)
	if name:
		filters["project"] = name
	else:
		scope = project_scope()
		if scope is not None:
			filters["project"] = ["in", scope or [""]]
	from construction_management.ai_employees.raven import full_name, message_url

	rows = [
		{
			"at": str(a.creation),
			"employee": a.employee,
			"action": a.action,
			"project": a.project,
			"detail": a.detail,
			"person": full_name(a.user) if a.user else None,
			"reference": [a.reference_doctype, a.reference_name] if a.reference_name else None,
			"raven_url": message_url(a.raven_message) if a.raven_message else None,
		}
		for a in frappe.get_all(
			ACTIVITY,
			filters=filters,
			fields=["creation", "employee", "action", "project", "detail", "user", "reference_doctype",
				"reference_name", "raven_message"],
			order_by="creation desc",
		)
	]
	out = cap(rows, limit)
	out["open_in_erp"] = list_url(ACTIVITY)
	out["notes"] = ["Newest first. Each line is one thing a bot did or saw: asked, reminded, got an answer, escalated, reported."]
	return out


@tool("ai_team")
def ai_employee_run(employee, step, project=None, date=None):
	registry, _questions = _framework()
	bot = registry.get_employee(employee)
	if step not in bot.steps:
		frappe.throw(_("{0} can run: {1}").format(bot.title, ", ".join(bot.steps)))
	result = bot.run(step, date, _one_project(project))
	result["employee"] = bot.key
	result["today"] = bot.status(result.get("date"), None).get("summary")
	return result


@tool("ai_team")
def ai_employee_resolve(question, note):
	_registry, questions = _framework()
	if not frappe.db.exists(QUESTION, question):
		frappe.throw(_("No question {0}. Use question_id from ai_employee_questions.").format(question))
	project = frappe.db.get_value(QUESTION, question, "project")
	scope = project_scope()
	if project and scope is not None and project not in scope:
		raise ToolDenied(_("That question is for a project you cannot see."))
	if not (note or "").strip():
		frappe.throw(_("Say how it was handled (the note is posted in the project channel)."))
	result = questions.resolve(question, note, frappe.session.user)
	result["url"] = doc_url(QUESTION, question)
	return result
