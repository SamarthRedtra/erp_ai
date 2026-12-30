"""What each Site Assistant command shows. Runs as the person who asked.

Each function takes the request (parsed command + ``projects``) and returns an ``Answer``.
Site answers never contain prices or costs, because they can be shown in the project's group.
"""

from collections import defaultdict
from dataclasses import dataclass, field
from html import escape
from io import BytesIO

import frappe
from frappe import _
from frappe.utils import add_days, cint, date_diff, flt, formatdate, getdate, today

from erp_ai.api import approvals as approvals_api
from erp_ai.api import raven, site
from erp_ai.api._base import (
	EXCLUSIVE_TOOLSETS,
	FULL_ACCESS,
	TOOLSETS,
	doc_url,
	project_labels,
	resolve_companies,
	user_roles,
)
from erp_ai.api.dpr_bot import REPORT, _projects_in_scope
from erp_ai.api.hr import DOCUMENTS, EMPLOYEE_FIELDS, _employees

ROWS = 30  # longer lists are cut in the chat
EXPIRING_DAYS = 60
ROSTER_DAYS = 60  # how far back to look for the latest roster
DOCUMENT_NUMBERS = {
	"visa": ("custom_visa_status", "Visa status"),
	"emirates_id": ("custom_emirates_id", "Emirates ID no."),
	"passport": ("passport_number", "Passport no."),
	"medical_insurance": ("health_insurance_no", "Insurance no."),
	"driving_license": ("custom_driving_license_no", "Licence no."),
}


@dataclass
class Command:
	fn: object
	toolset: str | None  # whose roles may use it (erp_ai.api._base.TOOLSETS); None: the command checks the person itself
	example: str
	about: str
	private: bool = False  # always answered in the asker's personal chat
	one_project: bool = False  # needs exactly one project
	takes_name: bool = False  # words left over are an item or a person, not a project


@dataclass
class Answer:
	html: str
	files: list = field(default_factory=list)  # [(file name, bytes)]


def may_use(command, roles=None):
	if command.toolset is None:
		return True
	roles = roles or user_roles()
	needed = TOOLSETS[command.toolset]
	if command.toolset == "raven":  # reading project chat: membership is checked per channel
		return True
	return bool(roles & needed) or (
		command.toolset not in EXCLUSIVE_TOOLSETS and bool(roles & FULL_ACCESS)
	)


# ---------------------------------------------------------------- html


def table(headers, rows, limit=ROWS):
	"""Cells are escaped; pass ("text", "url") for a link."""
	if not rows:
		return ""

	def cell(value):
		if isinstance(value, tuple):
			return f'<a href="{escape(value[1])}">{escape(str(value[0]))}</a>'
		return escape("" if value is None else str(value))

	head = "".join(f"<th>{escape(h)}</th>" for h in headers)
	body = "".join("<tr>" + "".join(f"<td>{cell(v)}</td>" for v in row) + "</tr>" for row in rows[:limit])
	more = f"<p>… and {len(rows) - limit} more.</p>" if len(rows) > limit else ""
	return f"<table><tbody><tr>{head}</tr>{body}</tbody></table>{more}"


def title(text, note=""):
	return f"<p><strong>{escape(text)}</strong>{('<br>' + escape(note)) if note else ''}</p>"


def quantity(value):
	return f"{flt(value, 2):,.2f}".rstrip("0").rstrip(".")


def _d(value):
	return formatdate(value, "dd-MM-yyyy") if value else ""


def _when(start, end):
	return _d(start) if start == end else f"{_d(start)} to {_d(end)}"


def _short(text, size=300):
	text = " ".join((text or "").split())
	return text[:size] + ("…" if len(text) > size else "")


def _where(req):
	if not req.projects:
		return "all your projects"
	labels = project_labels(req.projects)
	return ", ".join(f"{p} {labels.get(p, '')}".strip() for p in req.projects[:3]) + (
		f" and {len(req.projects) - 3} more" if len(req.projects) > 3 else ""
	)


def _scope(req):
	"""Projects to filter on: the asked ones, else what the user may see (None = no limit)."""
	from erp_ai.api._base import resolve_projects

	return req.projects or resolve_projects(None)


def _range(req, days):
	"""The asked period, else the last ``days`` days."""
	if req.from_date:
		return req.from_date, req.to_date
	end = getdate(today())
	return add_days(end, 1 - days), end


# ---------------------------------------------------------------- employees


def _document_state(value, today_d):
	if not value:
		return "not recorded", None
	d = getdate(value)
	if d.year < 2000 or d.year > today_d.year + 15:
		return f"{_d(d)} (check date)", None
	left = date_diff(d, today_d)
	if left < 0:
		return f"❌ {_d(d)} expired", left
	return (f"⚠️ {_d(d)} ({left} days)" if left <= EXPIRING_DAYS else _d(d)), left


def latest_roster_day(projects):
	"""Date of the newest roster in the last ROSTER_DAYS days, or None."""
	filters = {
		"docstatus": 1,
		"company": ["in", resolve_companies(None)],
		"date": ["between", [add_days(today(), -ROSTER_DAYS), today()]],
	}
	if projects is not None:
		filters["project"] = ["in", projects or [""]]
	return frappe.db.get_value("Daily Roster", filters, "date", order_by="date desc")


def site_workers(projects):
	"""(everybody on these projects' rosters in the 7 days up to the newest roster, that roster's date)."""
	end = latest_roster_day(projects)
	if not end:
		return set(), None
	rosters = site._rosters(add_days(end, -6), end, resolve_companies(None), projects)
	return {e for r in rosters for e in r.employees}, end


def documents(req):
	"""Employees with their visa, Emirates ID, passport, insurance and licence."""
	number_fields = [f for f, _l in DOCUMENT_NUMBERS.values()]
	extra = {}
	scope = "all active employees"
	if req.projects and not req.everyone and not req.extra:
		workers, roster_day = site_workers(req.projects)
		if not workers:
			return Answer(
				title("Employee documents", _where(req))
				+ f"<p>No workers on a Daily Roster in the last {ROSTER_DAYS} days. "
				"For everyone: <em>AI documents all employees</em>.</p>"
			)
		extra["name"] = ["in", sorted(workers)]
		scope = f"workers on {_where(req)}, rosters of the week up to {_d(roster_day)}"
	staff = _employees(
		resolve_companies(None),
		extra_filters=extra,
		fields=[*EMPLOYEE_FIELDS, *[f for f, _l in DOCUMENTS.values()], *number_fields],
	)
	if req.extra:
		words = req.extra.lower().split()
		staff = [e for e in staff if all(w in f"{e.name} {e.employee_name}".lower() for w in words)]
		scope = f"name contains “{req.extra}”"
		if not staff:
			return Answer(f"<p>No active employee matches “{escape(req.extra)}”.</p>")
		if len(staff) <= 3 and not (req.expired or req.expiring):
			return Answer("".join(_one_employee(e) for e in staff))

	today_d = getdate(today())
	wanted = req.documents or list(DOCUMENTS)
	within = req.days or EXPIRING_DAYS
	rows = []
	for e in staff:
		states = {k: _document_state(e.get(DOCUMENTS[k][0]), today_d) for k in DOCUMENTS}
		left = [states[k][1] for k in wanted if states[k][1] is not None]
		worst = min(left) if left else 99999
		if (req.expired or req.expiring) and not any(
			(req.expired and x < 0) or (req.expiring and 0 <= x <= within) for x in left
		):
			continue
		rows.append((worst, e, states))
	rows.sort(key=lambda r: (r[0], r[1].employee_name or ""))
	if not rows:
		return Answer(title("Employee documents", scope) + "<p>Nobody to show.</p>")

	what = "expired" if req.expired else f"expiring in {within} days" if req.expiring else "most urgent first"
	counts = [
		f"{DOCUMENTS[k][1]}: {sum(1 for r in rows if r[2][k][1] is not None and r[2][k][1] < 0)} expired, "
		f"{sum(1 for r in rows if not r[1].get(DOCUMENTS[k][0]))} not recorded"
		for k in wanted
	]
	html = title(f"Employee documents: {len(rows)} people", f"{scope}; {what}")
	html += "<ul>" + "".join(f"<li>{escape(c)}</li>" for c in counts) + "</ul>"
	html += table(
		["Employee", *[DOCUMENTS[k][1] for k in wanted]],
		[
			((e.employee_name or e.name, doc_url("Employee", e.name)), *[states[k][0] for k in wanted])
			for _w, e, states in rows
		],
	)
	html += "<p>The Excel has everyone with document numbers. For one person: <em>AI documents</em> and the name.</p>"
	header = ["Employee ID", "Name", "Designation", "Department", "Company"]
	for k in wanted:
		header += [DOCUMENT_NUMBERS[k][1], f"{DOCUMENTS[k][1]} expiry", f"{DOCUMENTS[k][1]} days left"]
	sheet = [header]
	for _w, e, states in rows:
		line = [e.name, e.employee_name, e.designation, e.department, e.company]
		for k in wanted:
			line += [e.get(DOCUMENT_NUMBERS[k][0]), _d(e.get(DOCUMENTS[k][0])), states[k][1]]
		sheet.append(line)
	return Answer(html, [(f"Employee documents {today_d}.xlsx", _excel(sheet))])


def _one_employee(e):
	today_d = getdate(today())
	rows = [
		(label, e.get(DOCUMENT_NUMBERS[k][0]) or "-", _document_state(e.get(f), today_d)[0])
		for k, (f, label) in DOCUMENTS.items()
	]
	about = ", ".join(x for x in (e.name, e.designation, e.department, e.get("custom_nationality")) if x)
	html = title(e.employee_name or e.name, about) + table(["Document", "Number / status", "Expiry"], rows)
	files = frappe.get_all(
		"File",
		filters={"attached_to_doctype": "Employee", "attached_to_name": e.name, "is_folder": 0},
		fields=["file_name", "file_url"],
		order_by="creation desc",
		limit=20,
	)
	if files:
		base = frappe.utils.get_url()
		items = "".join(
			f'<li><a href="{escape(f.file_url if f.file_url.startswith("http") else base + f.file_url)}">'
			f"{escape(f.file_name or f.file_url)}</a></li>"
			for f in files
			if f.file_url
		)
		html += f"<p>Files on the employee record:</p><ul>{items}</ul>"
	else:
		html += "<p>No scanned files on the employee record.</p>"
	return html + f'<p><a href="{escape(doc_url("Employee", e.name))}">Open employee</a></p>'


def _excel(rows):
	from frappe.utils.xlsxutils import make_xlsx

	# A leading = would be read as a formula.
	safe = [[f"'{v}" if isinstance(v, str) and v[:1] in "=+@" and v else v for v in row] for row in rows]
	out: BytesIO = make_xlsx(safe, "Documents")
	return out.getvalue()


def attendance(req):
	"""Who is absent or on leave on a day."""
	day = req.to_date or getdate(today())
	filters = {"docstatus": 1, "attendance_date": day, "company": ["in", resolve_companies(None)]}
	of = ""
	if req.projects:
		filters["employee"] = ["in", sorted(site_workers(req.projects)[0]) or [""]]
		of = f"Workers on the latest rosters of {_where(req)}"
	rows = frappe.get_all(
		"Attendance",
		filters=filters,
		fields=["employee", "employee_name", "status", "leave_type", "department"],
		order_by="status, employee_name",
	)
	if not rows:
		return Answer(title(f"Attendance {_d(day)}", of) + "<p>No attendance is recorded for this day yet.</p>")
	counts = defaultdict(int)
	for r in rows:
		counts[r.status] += 1
	away = [r for r in rows if r.status in ("Absent", "On Leave", "Half Day")]
	return Answer(
		title(f"Attendance {_d(day)}", "; ".join(filter(None, [of, ", ".join(f"{k}: {v}" for k, v in sorted(counts.items()))])))
		+ table(
			["Employee", "Status", "Leave type", "Department"],
			[(r.employee_name or r.employee, r.status, r.leave_type, r.department) for r in away],
			60,
		)
	)


# ---------------------------------------------------------------- site


def roster(req):
	"""Workers on the Daily Roster: names for one project and day, else numbers."""
	start, end = _range(req, 1)
	rosters = site._rosters(start, end, resolve_companies(None), _scope(req))
	note = ""
	if not rosters and not req.from_date:
		latest = latest_roster_day(_scope(req))
		if latest:
			start = end = latest
			rosters = site._rosters(start, end, resolve_companies(None), _scope(req))
			note = "No roster for today yet; this is the latest one."
	if not rosters:
		return Answer(title("Manpower", _where(req)) + f"<p>No Daily Roster for {_when(start, end)}.</p>")
	total = quantity(sum(r.workers for r in rosters))
	head = title(f"Manpower {_when(start, end)}: {total}" + ("" if start == end else " worker-days"), _where(req))
	if note:
		head += f"<p>{escape(note)}</p>"
	if len({r.project for r in rosters}) == 1 and start == end and req.projects:
		names = [e for r in rosters for e in r.employees]
		people = {
			e.name: e
			for e in frappe.get_all(
				"Employee", filters={"name": ["in", names or [""]]}, fields=["name", "employee_name", "designation"]
			)
		}
		engineers = sorted({r.custom_engineer_name for r in rosters if r.custom_engineer_name})
		head += f"<p>Engineer: {escape(', '.join(engineers) or 'not set')}</p>"
		return Answer(
			head
			+ table(
				["#", "Worker", "Designation"],
				[
					(i, people[n].employee_name if n in people else n, people[n].designation if n in people else "")
					for i, n in enumerate(dict.fromkeys(names), 1)
				],
				100,
			)
		)
	labels = project_labels({r.project for r in rosters})
	grouped = defaultdict(float)
	for r in rosters:
		name = f"{r.project} {labels.get(r.project, '')}" if start == end else _d(r.date)
		grouped[name] += r.workers
	return Answer(
		head + table(["Project" if start == end else "Date", "Workers"], [(k, quantity(v)) for k, v in grouped.items()], 60)
	)


def work(req):
	"""Work done from submitted DPRs, per BOQ line (quantities, no costs)."""
	start, end = _range(req, 7)
	rows = site._dpr_rows(start, end, resolve_companies(None), _scope(req))
	head = title(f"Work done {_when(start, end)}: {len(rows)} DPRs", _where(req))
	if not rows:
		return Answer(head + "<p>No submitted DPR in this period.</p>")
	if not req.projects:
		labels = project_labels({r.project for r in rows})
		counts = defaultdict(int)
		for r in rows:
			counts[r.project] += 1
		return Answer(
			head
			+ table(["Project", "DPRs"], [(f"{p} {labels.get(p, '')}", n) for p, n in sorted(counts.items())], 60)
			+ "<p>Add a project to see the work lines.</p>"
		)
	labels = site._boq_labels(r.boq_item for r in rows)
	lines = defaultdict(lambda: [0.0, None])
	for r in rows:
		line = lines[r.boq_item]
		line[0] += flt(r.area_covered)
		line[1] = max(line[1] or r.date, r.date)
	return Answer(
		head
		+ table(
			["Work", "Quantity", "Last DPR"],
			[(_short(labels.get(k) or k or "(no BOQ line)", 120), quantity(q), _d(d)) for k, (q, d) in lines.items()],
		)
	)


def missing(req):
	"""Roster days without a DPR."""
	start, end = _range(req, 7)
	rows = site.dpr_missing_data(start, end, resolve_companies(None), _scope(req))["roster_days_without_dpr"]["rows"]
	head = title(f"DPR missing {_when(start, end)}: {len(rows)}", f"{_where(req)}; days with a roster but no submitted DPR")
	if not rows:
		return Answer(head + "<p>Nothing missing.</p>")
	return Answer(
		head
		+ table(
			["Date", "Project", "Engineer", "Workers"],
			[(_d(r["date"]), r["project"], r["engineer"], quantity(r["workers"])) for r in rows],
			60,
		)
	)


def report(req):
	"""Daily site reports: the latest one for a project, else who has sent one."""
	if not frappe.db.exists("DocType", REPORT):
		frappe.throw(_("Site daily reports are not set up on this site."))
	if req.projects:
		filters = {"project": ["in", req.projects], "status": "Submitted"}
		if req.from_date:
			filters["report_date"] = ["between", [req.from_date, req.to_date]]
		reports = frappe.get_all(
			REPORT,
			filters=filters,
			fields=[
				"project", "report_date", "labour_worked", "subcontractor_workers", "work_done",
				"plan_for_tomorrow", "equipment_used", "blockers", "needs_from_office",
			],
			order_by="report_date desc",
			limit=7 if req.from_date else 1,
		)  # fmt: skip
		if not reports:
			return Answer(title("Site report", _where(req)) + "<p>No site report was submitted.</p>")
		labels = project_labels(req.projects)
		return Answer(
			"".join(
				title(f"Site report {_d(r.report_date)}", f"{r.project} {labels.get(r.project, '')}")
				+ table(
					["", ""],
					[
						(label, _short(str(value), 700))
						for label, value in (
							("Labour", f"{cint(r.labour_worked)} own, {cint(r.subcontractor_workers)} subcontractor"),
							("Work done", r.work_done),
							("Plan for tomorrow", r.plan_for_tomorrow),
							("Equipment", r.equipment_used),
							("Blockers", r.blockers),
							("Needed from office", r.needs_from_office),
						)
						if value
					],
				)
				for r in reports
			)
		)
	from construction_management.dpr_bot.engine import status_data

	day = req.to_date or getdate(today())
	rows = status_data(day, _projects_in_scope())["projects"]
	head = title(f"Site reports {_d(day)}: {sum(1 for r in rows if r['status'] == 'Submitted')} of {len(rows)} sent")
	return Answer(
		head
		+ (
			table(["Project", "Status", "Engineer"], [(r["label"], r["status"], ", ".join(r["engineers"])) for r in rows], 60)
			or "<p>No site was asked for a report on this day.</p>"
		)
	)


def _matches(row, words):
	return not words or all(w in f"{row.item_code} {row.item_name}".lower() for w in words.lower().split())


def material(req):
	"""Material issued to site (quantities only)."""
	start, end = _range(req, 7)
	entries = {
		e.name: e
		for e in frappe.get_all(
			"Stock Entry",
			filters={
				"docstatus": 1,
				"purpose": "Material Issue",
				"company": ["in", resolve_companies(None)],
				"posting_date": ["between", [start, end]],
			},
			fields=["name", "project", "posting_date"],
		)
	}
	allowed = set(req.projects)
	totals = {}
	for line in frappe.get_all(
		"Stock Entry Detail",
		filters={"parenttype": "Stock Entry", "parent": ["in", list(entries) or [""]]},
		fields=["parent", "item_code", "item_name", "transfer_qty", "stock_uom", "project"],
	):
		entry = entries[line.parent]
		if (line.project or entry.project) not in allowed or not _matches(line, req.extra):
			continue
		row = totals.setdefault((line.item_code, line.stock_uom), [line.item_name, 0.0, entry.posting_date])
		row[1] += flt(line.transfer_qty)
		row[2] = max(row[2], entry.posting_date)
	head = title(f"Material used {_when(start, end)}", _where(req) + (f"; item “{req.extra}”" if req.extra else ""))
	rows = sorted(totals.items(), key=lambda kv: kv[1][0] or "")
	return Answer(
		head
		+ (
			table(["Item", "Quantity", "Last issued"], [(n, f"{quantity(q)} {uom or ''}", _d(d)) for (_c, uom), (n, q, d) in rows], 50)
			or "<p>No material issue found.</p>"
		)
	)


def stock_rows(warehouse, item=None):
	"""Items with a quantity in a warehouse, by name."""
	bins = frappe.get_all(
		"Bin", filters={"warehouse": warehouse, "actual_qty": [">", 0]}, fields=["item_code", "actual_qty", "stock_uom"]
	)
	names = dict(
		frappe.get_all(
			"Item",
			filters={"name": ["in", [b.item_code for b in bins] or [""]]},
			fields=["name", "item_name"],
			as_list=True,
		)
	)
	for b in bins:
		b.item_name = names.get(b.item_code) or b.item_code
	return sorted((b for b in bins if _matches(b, item)), key=lambda b: b.item_name)


def may_see_stock():
	"""The rule of the DPR Assistant: everybody the command is for, but not the engineers of the sites."""
	try:
		from construction_management.dpr_bot.api import sees_stock
	except ImportError:
		return True
	return sees_stock()


def stock(req):
	"""What the project's warehouse holds now. Site engineers are asked for their count instead of being told."""
	if not may_see_stock():
		return Answer(title("Stock at site") + "<p>The office keeps the stock figures. Please tell your own count of the material on site.</p>")
	warehouse = frappe.db.get_value("Project", req.projects[0], "site_location")
	head = title("Stock at site", _where(req) + (f"; {warehouse}" if warehouse else ""))
	if not warehouse:
		return Answer(head + "<p>This project has no site warehouse set (Project, Site Location).</p>")
	bins = stock_rows(warehouse, req.extra)
	return Answer(
		head
		+ (
			table(["Item", "In stock"], [(b.item_name, f"{quantity(b.actual_qty)} {b.stock_uom or ''}") for b in bins], 60)
			or "<p>Nothing in stock.</p>"
		)
	)


def lpo_rows(companies, projects, item=None):
	"""LPO lines not fully received, oldest required date first; projects None = no limit."""
	orders = {
		o.name: o
		for o in frappe.get_all(
			"Purchase Order",
			filters={
				"docstatus": 1,
				"status": ["in", ["To Receive", "To Receive and Bill"]],
				"company": ["in", companies],
			},
			fields=["name", "supplier_name", "project", "transaction_date"],
		)
	}
	today_d = getdate(today())
	rows = []
	for i in frappe.get_all(
		"Purchase Order Item",
		filters={"parenttype": "Purchase Order", "parent": ["in", list(orders) or [""]], "docstatus": 1},
		fields=["parent", "item_code", "item_name", "qty", "received_qty", "uom", "project", "schedule_date"],
		order_by="schedule_date asc",
	):
		order = orders[i.parent]
		pending = flt(i.qty) - flt(i.received_qty)
		line_project = i.project or order.project
		if pending <= 0 or (projects is not None and line_project not in projects) or not _matches(i, item):
			continue
		rows.append(
			{
				"item": i.item_name,
				"project": line_project,
				"pending": flt(pending, 3),
				"ordered": flt(i.qty, 3),
				"uom": i.uom,
				"supplier": order.supplier_name,
				"lpo": i.parent,
				"order_date": order.transaction_date,
				"required_by": i.schedule_date,
				"days_late": max(date_diff(today_d, i.schedule_date), 0) if i.schedule_date else 0,
			}
		)
	return rows


def lpo(req):
	"""Ordered material not fully received (no prices)."""
	rows = [
		(
			r["item"],
			f"{quantity(r['pending'])} of {quantity(r['ordered'])} {r['uom'] or ''}",
			r["supplier"],
			(r["lpo"], doc_url("Purchase Order", r["lpo"])),
			f"{'⚠️ ' if r['days_late'] else ''}{_d(r['required_by'])}",
		)
		for r in lpo_rows(resolve_companies(None), req.projects, req.extra)
	]
	head = title(f"LPO material not received: {len(rows)} lines", _where(req) + (f"; item “{req.extra}”" if req.extra else ""))
	return Answer(
		head + (table(["Item", "Pending", "Supplier", "LPO", "Required by"], rows) or "<p>Nothing pending.</p>")
	)


def issues(req):
	"""What looks stuck in the project chat, and blockers from site reports."""
	days = req.days or (date_diff(today(), req.from_date) + 1 if req.from_date else 14)
	html = title(f"Open points, last {days} days", _where(req))
	found = False
	for project in req.projects or [None]:
		for p in raven.issues_data(project, None, days, 10)["projects"]:
			found = True
			html += f"<p><strong>{escape(p['project'])}</strong></p><ul>"
			for i in p["issues"][:10] if req.projects else p["issues"][:3]:
				waiting = f" Waiting on {escape(', '.join(i['waiting_on']))}." if i.get("waiting_on") else ""
				html += (
					f"<li>{escape(i['at'][:10])} {escape(i['from'])}: {escape(_short(i['text'], 180))}{waiting} "
					f'<a href="{escape(i["url"])}">open</a></li>'
				)
			html += "</ul>"
	return Answer(html + ("" if found else "<p>Nothing looks stuck in the chat.</p>"))


def project(req):
	"""Dates, progress and team of one project (no money)."""
	p = frappe.get_doc("Project", req.projects[0])
	rows = [
		("Status", p.status),
		("Progress", f"{quantity(p.percent_complete)}%"),
		("Company", p.company),
		("Customer", p.customer),
		("Start", _d(p.expected_start_date)),
		("Planned end", _d(p.expected_end_date)),
		("Site warehouse", p.get("site_location")),
	]
	team = [(t.role, t.employee_name, t.designation) for t in p.get("custom_project_team") or []]
	return Answer(
		title(_where(req))
		+ table(["", ""], [r for r in rows if r[1]])
		+ (table(["Role", "Name", "Designation"], team) or "<p>No project team is entered.</p>")
		+ f'<p><a href="{escape(doc_url("Project", p.name))}">Open project</a></p>'
	)


def approvals(req):
	"""What waits for the asker's approval."""
	stages = approvals_api._my_stages(user_roles())
	data = approvals_api.pending_approvals_data(resolve_companies(None), stages or ["__none__"], frappe.session.user)
	return Answer(
		title(f"Waiting for your approval: {data['count']}")
		+ (
			table(
				["Type", "Document", "For", "Amount (AED)", "Date"],
				[(i["kind"], (i["document"], i["url"]), i["what"], f"{flt(i['amount']):,.2f}", _d(i["date"])) for i in data["items"]["rows"]],
			)
			or "<p>Nothing is waiting for you.</p>"
		)
	)


def help_text(req=None, hr=None):
	"""Only the commands this person may use. ``hr``: those of the HR Assistant, or of the Site Assistant (False)."""
	roles = user_roles()
	rows = [
		(c.example, c.about)
		for key, c in COMMANDS.items()
		if may_use(c, roles) and (key != "stock" or may_see_stock()) and hr in (None, c.toolset == "hr")
	]
	return Answer(
		title("HR Assistant" if hr else "Site Assistant", "Here is what you can ask:")
		+ table(["Type", "You get"], rows)
		+ "<p>In your own chat with me: choose the project above the message box and tap a question, or type one. "
		"The word AI is not needed there. For another project add <em>project 1188</em>. You can add <em>today</em>, <em>yesterday</em>, "
		"<em>this week</em>, <em>last 10 days</em> or a date such as <em>18-12-2026</em>.</p>"
	)


def fill(req):
	"""The DPR form of the group's (or named) project; the DPR Assistant checks the site team."""
	from construction_management.dpr_bot import chat

	return Answer(chat.open_dpr(req.projects[0], req.from_date))


COMMANDS = {
	"fill": Command(fill, None, "AI DPR", "the DPR form of the day, or who sent it already", one_project=True),
	"documents": Command(documents, "hr", "AI show documents", "employees with visa, Emirates ID, passport, insurance and licence, plus Excel. Also: AI documents Ahmed, AI expired visa, AI documents expiring 30 days, AI documents all employees", private=True, takes_name=True),
	"attendance": Command(attendance, "hr", "AI absent today", "who is absent or on leave", private=True),
	"roster": Command(roster, "site", "AI manpower", "who is on site, from the Daily Roster"),
	"work": Command(work, "site", "AI work done this week", "work quantities from the DPRs"),
	"missing": Command(missing, "site", "AI missing DPR", "roster days without a DPR"),
	"report": Command(report, "site", "AI site report", "latest daily site report"),
	"material": Command(material, "site", "AI material used last 7 days", "material issued; add an item name to filter", takes_name=True, one_project=True),
	"stock": Command(stock, "site", "AI stock", "what the site warehouse holds; add an item name to filter", takes_name=True, one_project=True),
	"lpo": Command(lpo, "site", "AI pending LPO", "ordered material not received yet; late ones marked", takes_name=True, one_project=True),
	"issues": Command(issues, "raven", "AI issues", "what looks stuck or unanswered in the project chat"),
	"project": Command(project, "site", "AI project details", "status, dates and team", one_project=True),
	"approvals": Command(approvals, "purchase", "AI approvals", "what waits for your approval", private=True),
}  # fmt: skip

# Buttons in the person's own chat with the bots: (command, text). The project is chosen beside them.
MENU = [
	("roster", "Manpower today"),
	("work", "Work done this week"),
	("report", "Site report"),
	("missing", "Missing DPR"),
	("stock", "Stock"),
	("material", "Material used last 7 days"),
	("lpo", "Pending LPO"),
	("issues", "Issues"),
	("project", "Project details"),
	("approvals", "Approvals"),
	("attendance", "Absent today"),
	("documents", "Show documents"),
	("documents", "Expired documents"),
	("documents", "Documents expiring in 30 days"),
	("documents", "AI documents "),  # ends with a space: put in the message box, where the names are offered
]
MENU_LABELS = {"AI documents ": "Documents of one person"}

# Offered in Raven's message box when a message starts with "AI" (command, text, what you get).
# A text that ends with a space waits for a name or an item.
SUGGESTIONS = [
	("fill", "AI DPR", "Fill today's DPR, if it is not sent yet"),
	("fill", "AI DPR yesterday", "Fill yesterday's DPR"),
	("roster", "AI manpower today", "Who is on site"),
	("work", "AI work done this week", "Work quantities from the DPRs"),
	("report", "AI site report", "Latest daily site report"),
	("missing", "AI missing DPR", "Days with a roster but no DPR"),
	("stock", "AI stock ", "What the site warehouse holds; add an item or just send"),
	("material", "AI material used last 7 days", "Material issued to site"),
	("lpo", "AI pending LPO", "Ordered material not received yet"),
	("issues", "AI issues", "What looks stuck in the project chat"),
	("project", "AI project details", "Status, dates and team"),
	("documents", "AI show documents", "Documents of this site's workers, with Excel"),
	("documents", "AI documents all employees", "Documents of everyone, with Excel"),
	("documents", "AI documents ", "One person: add the name"),
	("documents", "AI expired documents all employees", "Only people with an expired document"),
	("documents", "AI documents expiring 30 days all employees", "Documents to renew soon"),
	("attendance", "AI absent today", "Who is absent or on leave"),
	("approvals", "AI approvals", "What waits for your approval"),
	("help", "AI help", "Everything you can ask"),
]
