"""Aamaliya (the bot that collects the daily site report): status, reports and controls.

dpr_status, site_daily_reports, my_dprs, site_attendance, dpr_explain and dpr_questions are read-only (toolset "site").
dpr_open and dpr_answer do what the person can do in Aamaliya's Raven chat: start the day's
report (empty) and answer the bot's question, as themselves and only on their own sites.
dpr_bot_settings changes the bot; it is in the "ai_team" toolset, which only full access
(CEO / System Manager) opens. Running a step and closing questions are generic (api/ai_team.py).
"""

from html import unescape

import frappe
from frappe import _
from frappe.utils import cint, flt, getdate, strip_html, today

from erp_ai.api._base import (
	ToolDenied,
	as_list,
	between,
	cap,
	date_range,
	doc_url,
	list_url,
	match_projects,
	resolve_companies,
	resolve_projects,
	tool,
)

REPORT = "Site Daily Report"


def _engine():
	if not frappe.db.exists("DocType", REPORT):
		raise ToolDenied(_("Aamaliya is not installed on this site yet (update construction_management)."))
	from construction_management.dpr_bot import engine

	return engine


def _projects_in_scope(project=None, company=None):
	"""Project names to show, limited to the user's companies and project access."""
	filters = {"company": ["in", resolve_companies(company) or [""]]}
	projects = resolve_projects(project)
	if projects is not None:
		filters["name"] = ["in", projects or [""]]
	return frappe.get_all("Project", filters=filters, pluck="name")


@tool("site")
def dpr_status(date=None, project=None, company=None):
	engine = _engine()
	day = getdate(date or today())
	scope = _projects_in_scope(project, company)
	data = engine.status_data(day, scope)
	for row in data["projects"]:
		row["url"] = doc_url(REPORT, row["report"])
	data["settings"] = engine.settings_view()
	data["open_in_erp"] = list_url(REPORT, {"report_date": str(day)})
	notes = []
	if not data["enabled"]:
		notes.append("Aamaliya is switched off: nobody is being asked.")
	elif data["pilot_mode"]:
		notes.append("Pilot mode: only the pilot projects in the settings are asked.")
	if not data["projects"]:
		notes.append("No site was asked for this day (no rostered project, a skip day, or before the ask time).")
	if data["settings"]["enabled"] and day == getdate(today()) and not data["ceo_report_sent_at"]:
		notes.append(f"The CEO report goes out at {data['settings']['ceo_report_time']}; reports can still come in.")
	data["notes"] = notes
	return data


@tool("site")
def site_daily_reports(project=None, from_date=None, to_date=None, company=None, status=None, limit=None):
	_engine()
	from_d, to_d = date_range(from_date, to_date, default_days=6)
	filters = {"report_date": ["between", [from_d, to_d]]}
	filters["project"] = ["in", _projects_in_scope(project, company) or [""]]
	status = (status or "Submitted").strip().title()
	if status != "All":
		filters["status"] = status
	reports = frappe.get_all(
		REPORT,
		filters=filters,
		fields=[
			"name", "project", "project_name", "report_date", "status", "on_time", "roster_workers",
			"staff_on_site", "labour_worked", "subcontractor_workers", "equipment_used", "work_done",
			"plan_for_tomorrow", "blockers", "needs_from_office", "total_overheads", "quality_flags",
			"submitted_by", "submitted_at",
		],
		order_by="report_date desc, project asc",
	)
	names = [r.name for r in reports]
	children = {}
	for doctype, fields in (
		("Site Daily Report Material", ["parent", "item_code", "item_name", "qty", "uom", "source"]),
		("Site Daily Report Overhead", ["parent", "category", "description", "amount"]),
		("Site Daily Report Photo", ["parent", "caption"]),
		("Site Daily Report Check", ["parent", "check", "severity", "detail", "question", "needs_answer", "answer", "answered_by", "answer_status", "question_ref"]),
	):
		for row in frappe.get_all(doctype, filters={"parent": ["in", names or [""]], "parenttype": REPORT}, fields=fields, order_by="idx"):
			children.setdefault((doctype, row.pop("parent")), []).append(row)
	rows = []
	for r in reports:
		materials = children.get(("Site Daily Report Material", r.name), [])
		rows.append(
			{
				"report": r.name,
				"url": doc_url(REPORT, r.name),
				"project": r.project,
				"project_name": r.project_name,
				"date": str(r.report_date),
				"status": r.status,
				"on_time": bool(r.on_time) if r.status == "Submitted" else None,
				"manpower": {
					"roster_workers": cint(r.roster_workers),
					"labour_worked": cint(r.labour_worked),
					"subcontractor_workers": cint(r.subcontractor_workers),
					"staff_on_site": cint(r.staff_on_site),
				},
				"equipment_used": r.equipment_used,
				"work_done": r.work_done,
				"plan_for_tomorrow": r.plan_for_tomorrow,
				"blockers": r.blockers,
				"needs_from_office": r.needs_from_office,
				"materials": [{**m, "qty": flt(m["qty"])} for m in materials],
				"overheads": [{**o, "amount": flt(o["amount"], 2)} for o in children.get(("Site Daily Report Overhead", r.name), [])],
				"total_overheads": flt(r.total_overheads, 2),
				"photos": len(children.get(("Site Daily Report Photo", r.name), [])),
				"points_to_check": [f for f in (r.quality_flags or "").splitlines() if f.strip()],
				"checks": [
					{
						"check": c["check"],
						"severity": c["severity"],
						"detail": c["detail"],
						"question": c["question"] if cint(c["needs_answer"]) else None,
						"answer": c["answer"] or None,
						"answered_by": c["answered_by"],
						"answer_status": c["answer_status"] if cint(c["needs_answer"]) else None,
						"question_id": c["question_ref"],
					}
					for c in children.get(("Site Daily Report Check", r.name), [])
				],
				"submitted_by": r.submitted_by,
				"submitted_at": str(r.submitted_at) if r.submitted_at else None,
			}
		)
	out = cap(rows, limit)
	out["open_in_erp"] = list_url(REPORT, {"report_date": between(from_d, to_d)})
	out["notes"] = [
		"Site Daily Reports are what site engineers send through Aamaliya: manpower, work done, material used, overheads and issues. They are separate from the BOQ-line DPR (dpr_summary).",
		"Materials marked 'Issued in ERP' are the day's Material Issue stock entries (stock unit); 'Reported by site' lines are what the engineer added.",
		"checks = what Aamaliya found unusual against the project's own last days (material or overheads far above the usual, new material, labour off the roster, the same blocker again, material used but not issued in the ERP). Questions carry the engineer's answer, or none yet.",
	]
	return out


def _chat():
	_engine()
	from construction_management.dpr_bot import chat

	return chat


def _one_project(project):
	found = resolve_projects(project) if project else []
	if len(found or []) != 1:
		frappe.throw(
			_("Which project? {0}").format(", ".join(found[:10])) if found else _("Give the project ID, for example 1160.")
		)
	return found[0]


def _plain(html):
	"""Text of the chat's HTML lines."""
	html = (html or "").replace("<br>", " | ").replace("</li>", "\n").replace("</p>", "\n")
	return unescape(strip_html(html)).strip()


@tool("site")
def dpr_open(project, date=None):
	chat = _chat()
	project = _one_project(project)
	message = _plain(chat.open_dpr(project, date))
	report = frappe.db.get_value(
		REPORT, {"project": project, "report_date": getdate(date or today())},
		["name", "report_date", "status", "attendance_status", "dpr_status"], as_dict=True,
	)  # fmt: skip
	return {
		"project": project,
		"date": str(report.report_date),
		"status": report.status,
		"already_sent": report.status == "Submitted",
		"attendance_approval": report.attendance_status or None,
		"dpr_approval": report.dpr_status or None,
		"form": _engine().form_url(report.name),
		"message": message,
	}


@tool("site")
def my_dprs():
	_chat()
	from construction_management.dpr_bot import api, engine

	rows = [
		{
			"project": r["project_label"],
			"date": r["report_date_label"],
			"status": "sent" if r["status"] == "Submitted" else "not sent",
			"waits_for_my_approval": r["waiting"],
			"form": engine.form_url(r["name"]),
		}
		for r in api.my_site_reports()
	]
	return {
		"rows": rows,
		"not_sent": sum(1 for r in rows if r["status"] == "not sent"),
		"waiting_for_my_approval": sum(1 for r in rows if r["waits_for_my_approval"]),
		"notes": [f"Reports of the last {api.EDIT_DAYS} days, and everything that waits for this person's approval."],
	}


@tool("site")
def site_attendance(date=None, project=None):
	_engine()
	from construction_management.dpr_bot import api, approvals, engine

	if not approvals.can_approve(approvals.ATTENDANCE):
		raise ToolDenied(_("Only the attendance approvers, the CEO and System Managers can see this."))
	day = getdate(date or today())
	data = api.attendance_overview(str(day))
	names = resolve_projects(project)
	sites = [s for s in data["sites"] if names is None or s["project"] in names]
	for site in sites:
		if site.get("name"):
			site["url"] = engine.form_url(site.pop("name"))
	return {
		"date": data["date"],
		"sites": sites,
		"totals_all_sites": data["totals"],
		"other_days_waiting": data["waiting_days"],
		"approve_here": engine.attendance_url(day),
		"notes": [
			"checkin per person: done = the site report created it, create = would be created if the approver ticks it, skip = not possible, with the reason.",
			"Approving and creating check-ins is done by the approver on the approve_here page.",
		],
	}


@tool("site")
def dpr_explain(project, date=None, item=None):
	chat = _chat()
	project = _one_project(project)
	report = chat.report_to_show(project, date)
	if not report:
		return {"project": project, "found": False, "notes": ["No site report and no DPR for this project and day."]}
	request = frappe._dict(left="")
	from_dprs = bool(report.flags.from_dprs)
	out = {
		"project": project,
		"date": str(report.report_date),
		"found": True,
		"source": "DPRs in the ERP" if from_dprs else "Site Daily Report",
		"status": None if from_dprs else report.status,
		"people": _plain(chat._people(report, request)).splitlines(),
		"work": [_plain(line) for line in chat.work_lines(report)],
		"material": [_plain(line) for line in chat.material_lines(report, item or "")],
		"points_to_check": _plain(chat._points(report, item or "")).splitlines(),
		"notes": ["The usual is this project's own average on the days it was used, in the days before this one."],
	}
	if from_dprs:
		out["notes"].append("No site report was sent for this day, so attendance and the bot's questions are not available.")
	else:
		out["url"] = doc_url(REPORT, report.name)
	return out


@tool("site")
def dpr_questions(project=None):
	names = _chat().open_questions(_one_project(project) if project else None)
	rows = frappe.get_all(
		"AI Employee Question",
		filters={"name": ["in", names or [""]]},
		fields=["name as question_id", "project", "reference_name as report", "detail", "question", "status", "answer", "answer_note as why_not_clear", "asked_at"],
		order_by="asked_at desc, number asc",
	)
	for row in rows:
		row.asked_at = str(row.asked_at)
		row.url = doc_url(REPORT, row.report)
	return cap(rows, None)


@tool("site")
def dpr_answer(question_id, answer):
	chat = _chat()
	if not (answer or "").strip():
		frappe.throw(_("Write the reason."))
	if not frappe.db.exists("AI Employee Question", question_id):
		frappe.throw(_("Question {0} not found.").format(question_id))
	question = chat.save_answer(question_id, answer, via="Claude")
	if not question:
		return {"question_id": question_id, "saved": False, "notes": ["This question is already answered or closed."]}
	return {
		"question_id": question_id,
		"saved": True,
		"status": question.status,
		"why_not_clear": question.answer_note or None,
	}


@tool("ai_team")
def dpr_bot_settings(
	enabled=None,
	pilot_mode=None,
	pilot_projects=None,
	require_roster=None,
	skip_days=None,
	ask_time=None,
	follow_up_times=None,
	escalate_on_last_follow_up=None,
	ceo_report_time=None,
	ceo_users=None,
	ask_for_explanations=None,
	baseline_days=None,
	spike_factor=None,
	roster_tolerance_percent=None,
	chat_report=None,
	ai_model=None,
	voice_notes=None,
	voice_model=None,
):
	engine = _engine()
	changes = {
		"enabled": enabled,
		"pilot_mode": pilot_mode,
		"require_roster": require_roster,
		"escalate_on_last_follow_up": escalate_on_last_follow_up,
		"ask_time": ask_time,
		"ceo_report_time": ceo_report_time,
		"follow_up_times": as_list(follow_up_times) if follow_up_times is not None else None,
		"skip_days": as_list(skip_days) if skip_days is not None else None,
		"ask_for_explanations": ask_for_explanations,
		"baseline_days": baseline_days,
		"spike_factor": spike_factor,
		"roster_tolerance_percent": roster_tolerance_percent,
		"chat_report": chat_report,
		"ai_model": ai_model,
		"voice_notes": voice_notes,
		"voice_model": voice_model,
	}
	if pilot_projects is not None:
		projects = []
		for hint in as_list(pilot_projects):
			found = match_projects(hint)
			if len(found) != 1:
				frappe.throw(
					_("Project '{0}' matches {1} projects; use the project ID.").format(hint, len(found))
					if found
					else _("No project matches '{0}'.").format(hint)
				)
			projects.append(found[0])
		changes["pilot_projects"] = projects
	if ceo_users is not None:
		users = []
		for hint in as_list(ceo_users):
			user = hint if frappe.db.exists("User", hint) else frappe.db.get_value(
				"User", {"full_name": ["like", f"%{hint}%"], "enabled": 1, "user_type": "System User"}
			)
			if not user:
				frappe.throw(_("No ERP user matches '{0}'.").format(hint))
			users.append(user)
		changes["ceo_users"] = users
	changes = {k: v for k, v in changes.items() if v is not None}
	settings = engine.update_settings(changes) if changes else engine.settings_view()
	return {
		"changed": sorted(changes),
		"settings": settings,
		"open_in_erp": list_url("DPR Bot Settings"),
	}
