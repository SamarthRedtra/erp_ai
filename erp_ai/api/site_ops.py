"""The Site Assistant's site and document commands as connector tools (they share its queries).

ID, passport and policy numbers are not returned: connector answers leave the ERP. The tools say
whether a number is recorded and link to the employee. Site answers contain no prices or costs.
"""

import frappe
from frappe import _
from frappe.utils import cint, date_diff, flt, getdate, today

from erp_ai.api import site
from erp_ai.api._base import (
	cap,
	choice,
	doc_url,
	list_url,
	project_labels,
	resolve_companies,
	resolve_projects,
	tool,
)
from erp_ai.api.hr import DOCUMENTS, EMPLOYEE_FIELDS, _employee_row, _employees, _resolve_employee
from erp_ai.site_assistant.commands import (
	DOCUMENT_NUMBERS,
	ROSTER_DAYS,
	latest_roster_day,
	lpo_rows,
	site_workers as roster_week_workers,
	stock_rows,
)

DOCUMENT_STATUSES = ["expired", "expiring", "valid", "not_recorded", "date_looks_wrong"]


def _need_project(project):
	if not str(project or "").strip():
		frappe.throw(_("Which project? Give its ID, number or name."))
	return resolve_projects(project)


def _label(project, labels):
	return f"{project} - {labels.get(project, '')}".rstrip(" -")


# ---------------------------------------------------------------- employee documents


def document_status(value, within_days, today_d):
	"""(status, days left) of one expiry date."""
	if not value:
		return "not_recorded", None
	d = getdate(value)
	if d.year < 2000 or d.year > today_d.year + 15:
		return "date_looks_wrong", None
	left = date_diff(d, today_d)
	return ("expired" if left < 0 else "expiring" if left <= within_days else "valid"), left


@tool("hr")
def employee_documents(
	project=None, employee=None, document=None, status=None, within_days=60, company=None, limit=None
):
	"""Each employee with all their documents: one person, a site's workers, or everybody."""
	within_days = min(max(cint(within_days), 0), 366)
	kinds = list(DOCUMENTS)
	if document and document.strip().lower() != "all":
		kinds = [choice(document, kinds, "visa")]
	status = choice(status, ["all", *DOCUMENT_STATUSES], "all")
	companies = resolve_companies(company)
	filters, notes, scope = {}, [], "all active employees"
	if employee:
		emp = _resolve_employee(employee, companies)
		filters["name"] = emp
		scope = emp
	elif project:
		projects = resolve_projects(project)
		workers, day = roster_week_workers(projects)
		filters["name"] = ["in", sorted(workers) or [""]]
		scope = "workers on " + ", ".join(_label(p, project_labels(projects)) for p in projects)
		notes.append(
			f"Workers come from the Daily Rosters of the week up to {day}."
			if day
			else f"No Daily Roster for this project in the last {ROSTER_DAYS} days, so nobody is listed."
		)
	numbers = {k: DOCUMENT_NUMBERS[k][0] for k in kinds if k != "visa"}  # visa has a status, not a number
	staff = _employees(
		companies,
		active_only=not employee,
		extra_filters=filters,
		fields=[*EMPLOYEE_FIELDS, "custom_visa_status", *[DOCUMENTS[k][0] for k in kinds], *numbers.values()],
	)
	today_d = getdate(today())
	summary = {DOCUMENTS[k][1]: dict.fromkeys(DOCUMENT_STATUSES, 0) for k in kinds}
	rows = []
	for e in staff:
		documents, soonest = [], None
		for k in kinds:
			field, label = DOCUMENTS[k]
			state, left = document_status(e.get(field), within_days, today_d)
			summary[label][state] += 1
			if status != "all" and state != status:
				continue
			row = {"document": label, "status": state, "expiry_date": str(e.get(field)) if e.get(field) else None}
			if left is not None:
				row["days_left"] = left
				soonest = left if soonest is None else min(soonest, left)
			if k in numbers:
				row["number_recorded"] = bool(e.get(numbers[k]))
			elif e.get("custom_visa_status"):
				row["visa_status"] = e.custom_visa_status
			documents.append(row)
		if documents:
			rows.append((soonest is None, soonest or 0, _employee_row(e, company=e.company, documents=documents)))
	rows.sort(key=lambda r: (r[0], r[1], r[2]["name"] or ""))
	people = [r[2] for r in rows]
	if employee and people:
		people[0]["scanned_files"] = frappe.db.count(
			"File", {"attached_to_doctype": "Employee", "attached_to_name": people[0]["employee"], "is_folder": 0}
		)
	return {
		"today": str(today_d),
		"scope": scope,
		"expiring_means_within_days": within_days,
		"employees_checked": len(staff),
		"summary": summary,
		"items": cap(people, limit or 100),
		"notes": [
			*notes,
			"Most urgent first. The summary covers everybody checked, whatever the status filter.",
			"ID, passport and policy numbers and the scanned files are not sent here; open the employee in the ERP to see them.",
			"'expired' may also mean the new date was not entered after renewal.",
		],
	}


# ---------------------------------------------------------------- site


@tool("site")
def site_workers(project, date=None):
	"""Names of the workers on a project's Daily Roster for a day; without a date, the latest roster."""
	projects = _need_project(project)
	companies = resolve_companies(None)
	day = getdate(date or today())
	rosters = site._rosters(day, day, companies, projects)
	notes = []
	if not rosters and not date and (latest := latest_roster_day(projects)):
		day = getdate(latest)
		rosters = site._rosters(day, day, companies, projects)
		notes.append("There is no roster for today yet; this is the latest one.")
	if not rosters:
		notes.append("No submitted Daily Roster for this day.")
	names = {n for r in rosters for n in r.employees}
	people = {
		e.name: e
		for e in frappe.get_all(
			"Employee", filters={"name": ["in", list(names) or [""]]}, fields=["name", "employee_name", "designation"]
		)
	}
	labels = project_labels(projects)
	return {
		"date": str(day),
		"total_workers": flt(sum(r.workers for r in rosters), 2),
		"rosters": [
			{
				"project": _label(r.project, labels),
				"engineer": r.custom_engineer_name or r.engineer,
				"total_workers": r.workers,
				"external_workers": bool(r.custom_external_workers),
				"workers": [
					{
						"employee": n,
						"name": people[n].employee_name if n in people else n,
						"designation": people[n].designation if n in people else None,
					}
					for n in dict.fromkeys(r.employees)
				],
				"url": doc_url("Daily Roster", r.name),
			}
			for r in rosters
		],
		"notes": notes,
	}


@tool("site")
def site_stock(project, item=None, limit=None):
	"""What a project's site warehouse holds now (quantities only)."""
	from erp_ai.site_assistant.commands import may_see_stock

	if not may_see_stock():
		frappe.throw("The office keeps the stock figures. Site engineers tell their own count.", frappe.PermissionError)
	projects = _need_project(project)
	labels = project_labels(projects)
	warehouses = frappe.get_all("Project", filters={"name": ["in", projects]}, fields=["name", "site_location"])
	rows, missing = [], []
	for p in warehouses:
		if not p.site_location:
			missing.append(_label(p.name, labels))
			continue
		rows += [
			{
				"project": _label(p.name, labels),
				"warehouse": p.site_location,
				"item_code": b.item_code,
				"item": b.item_name,
				"quantity": flt(b.actual_qty, 3),
				"uom": b.stock_uom,
			}
			for b in stock_rows(p.site_location, item)
		]
	return {
		"items": cap(rows, limit or 200),
		"stock_in_erp": [
			list_url("Bin", {"warehouse": p.site_location, "actual_qty": [">", 0]}) for p in warehouses if p.site_location
		],
		"notes": [
			"Stock as booked in the ERP; material used on site but not issued yet is still counted.",
			*([f"No site warehouse is set (Project, Site Location) for: {', '.join(missing)}."] if missing else []),
		],
	}


@tool("site")
def pending_deliveries(project=None, item=None, late_only=False, company=None, limit=None):
	"""Material on submitted LPOs that has not been received yet (no prices)."""
	projects = resolve_projects(project)
	if isinstance(late_only, str):
		late_only = late_only.strip().lower() in ("1", "true", "yes")
	lines = lpo_rows(resolve_companies(company), projects, item)
	labels = project_labels({r["project"] for r in lines if r["project"]})
	late = sum(1 for r in lines if r["days_late"])
	rows = [
		{
			**r,
			"project": _label(r["project"], labels) if r["project"] else None,
			"required_by": str(r["required_by"]) if r["required_by"] else None,
			"order_date": str(r["order_date"]),
			"url": doc_url("Purchase Order", r["lpo"]),
		}
		for r in lines
		if r["days_late"] or not late_only
	]
	return {
		"totals": {"lines_pending": len(lines), "lines_late": late, "lpos": len({r["lpo"] for r in lines})},
		"items": cap(rows, limit or 100),
		"notes": [
			"Oldest required date first. Late = the required date on the LPO line has passed.",
			"Services on an LPO also show as pending until a receipt is made.",
		],
	}


@tool("site")
def project_details(project):
	"""Status, dates, site warehouse and team of a project (no money)."""
	out = []
	for name in _need_project(project):
		p = frappe.get_doc("Project", name)
		out.append(
			{
				"project": name,
				"name": p.project_name,
				"short_name": p.get("custom_project_short_name"),
				"status": p.status,
				"percent_complete": flt(p.percent_complete, 2),
				"company": p.company,
				"customer": p.customer,
				"start_date": str(p.expected_start_date) if p.expected_start_date else None,
				"planned_end_date": str(p.expected_end_date) if p.expected_end_date else None,
				"site_warehouse": p.get("site_location"),
				"team": [
					{"role": t.role, "name": t.employee_name, "designation": t.designation}
					for t in p.get("custom_project_team") or []
				],
				"url": doc_url("Project", name),
			}
		)
	return {"count": len(out), "projects": out}
