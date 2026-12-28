"""Site tools: DPRs, manpower, missing DPRs, material consumption, labour cost."""

from collections import defaultdict

import frappe
from frappe import _
from frappe.utils import flt, getdate

from erp_ai.api._base import (
	between,
	can_see_salaries,
	cap,
	choice,
	company_filter,
	date_range,
	doc_url,
	group_sum,
	list_url,
	money,
	project_labels,
	resolve_companies,
	resolve_projects,
	tool,
)

DPR_COSTS = [
	"material_cost",
	"labour_cost",
	"asset_cost",
	"overhead_cost",
	"expense_cost",
	"subcontract_cost",
	"total_cost",
]


def _in_projects(projects):
	"""Filter clause for a project list, or None for unrestricted."""
	if projects is None:
		return None
	return ["in", projects or ["__no_project__"]]


def _boq_labels(names):
	names = [n for n in set(names) if n]
	if not names:
		return {}
	return {
		r.name: r.label
		for r in frappe.get_all("BOQ Item", filters={"name": ["in", names]}, fields=["name", "label"])
	}


# ------------------------------------------------------------------ DPR


def _link_filters(from_d, to_d, companies, projects, date_field="date", **extra):
	"""ERP list filters matching a tool's date range, company and (single) project."""
	return {
		date_field: between(from_d, to_d),
		"company": company_filter(companies),
		"project": projects[0] if projects and len(projects) == 1 else None,
		"docstatus": 1,
		**extra,
	}


def _project_links(groups, rows, key, doctype, filters):
	"""Give each project group a link to the ERP list for that project."""
	project_of = {key(r): r.project for r in rows if r.project}
	for g in groups:
		if project_of.get(g["group"]):
			g["open_in_erp"] = list_url(doctype, {**filters, "project": project_of[g["group"]]})
	return groups


def _dpr_rows(from_d, to_d, companies, projects, created_by=None, date_basis="work_date"):
	filters = {"docstatus": 1, "company": ["in", companies]}
	if date_basis == "entered_on":
		filters["creation"] = ["between", [f"{from_d} 00:00:00", f"{to_d} 23:59:59.999999"]]
	else:
		filters["date"] = ["between", [from_d, to_d]]
	if (p := _in_projects(projects)) is not None:
		filters["project"] = p
	if created_by:
		filters["owner"] = frappe.session.user if created_by == "me" else created_by
	return frappe.get_all(
		"Daily Progress Record",
		filters=filters,
		fields=[
			"name",
			"date",
			"creation",
			"owner",
			"company",
			"project",
			"project_sites",
			"boq_item",
			"area_covered",
			*DPR_COSTS,
		],
		order_by="date, name",
	)


def dpr_summary_data(
	from_d,
	to_d,
	companies,
	projects,
	group_by="project",
	created_by=None,
	date_basis="work_date",
	list_limit=30,
):
	rows = _dpr_rows(from_d, to_d, companies, projects, created_by, date_basis)
	labels = project_labels({r.project for r in rows})
	keys = {
		"project": lambda r: f"{r.project} - {labels.get(r.project, '')}",
		"date": lambda r: str(r.date),
		"created_by": lambda r: r.owner,
		"boq_item": lambda r: r.boq_item,
		"company": lambda r: r.company,
	}
	fields = ["area_covered", *DPR_COSTS]
	totals = {"dpr_count": len(rows), **{f: money(sum(flt(r[f]) for r in rows)) for f in fields}}
	link_filters = (
		_link_filters(from_d, to_d, companies, projects, "date")
		if date_basis == "work_date"
		else _link_filters(from_d, to_d, companies, projects, "creation")
	)
	if created_by:
		link_filters["owner"] = frappe.session.user if created_by == "me" else created_by
	out = {
		"from_date": str(from_d),
		"to_date": str(to_d),
		"date_basis": date_basis,
		"totals": totals,
		"group_by": group_by,
		"groups": group_sum(rows, keys[group_by], fields),
		"open_in_erp": list_url("Daily Progress Record", link_filters),
		"notes": [
			"Counts submitted DPRs only.",
			"area_covered is the quantity of work done, in each BOQ line's own unit, so it is only comparable within one BOQ line.",
		],
	}
	if group_by == "project":
		_project_links(out["groups"], rows, keys["project"], "Daily Progress Record", link_filters)
	if not totals["labour_cost"] and rows:
		out["notes"].append(
			"DPR labour is empty for this period (sites stopped entering it after Sep 2026); use labour_cost for roster-based labour."
		)
	if list_limit and rows:
		boq = _boq_labels(r.boq_item for r in rows)
		out["dprs"] = cap(
			[
				{
					"dpr": r.name,
					"date": str(r.date),
					"project": f"{r.project} - {labels.get(r.project, '')}",
					"boq_item": f"{r.boq_item} - {boq.get(r.boq_item, '')}",
					"area_covered": r.area_covered,
					"material_cost": money(r.material_cost),
					"total_cost": money(r.total_cost),
					"created_by": r.owner,
					"url": doc_url("Daily Progress Record", r.name),
				}
				for r in rows
			],
			list_limit,
		)
	return out


@tool("site")
def dpr_summary(
	from_date=None,
	to_date=None,
	company=None,
	project=None,
	group_by="project",
	created_by=None,
	date_basis="work_date",
	list_limit=30,
):
	"""How many DPRs were made, quantity done and cost, grouped by project / date / created_by / boq_item / company.

	date_basis: "work_date" (the DPR's date) or "entered_on" (when it was keyed in).
	created_by: "me" or a user email to see one person's DPRs.
	"""
	from_d, to_d = date_range(from_date, to_date)
	return dpr_summary_data(
		from_d,
		to_d,
		resolve_companies(company),
		resolve_projects(project),
		choice(group_by, ["project", "date", "created_by", "boq_item", "company"], "project"),
		created_by,
		choice(date_basis, ["work_date", "entered_on"], "work_date"),
		list_limit,
	)


# ------------------------------------------------------------------ manpower


def _rosters(from_d, to_d, companies, projects):
	filters = {"docstatus": 1, "company": ["in", companies], "date": ["between", [from_d, to_d]]}
	if (p := _in_projects(projects)) is not None:
		filters["project"] = p
	rosters = frappe.get_all(
		"Daily Roster",
		filters=filters,
		fields=[
			"name",
			"date",
			"company",
			"project",
			"engineer",
			"custom_engineer_name",
			"custom_total_workers",
			"custom_external_workers",
			"owner",
		],
		order_by="date, project",
	)
	workers = defaultdict(list)
	if rosters:
		for w in frappe.get_all(
			"Roster Employee Child",
			filters={"parenttype": "Daily Roster", "parent": ["in", [r.name for r in rosters]]},
			fields=["parent", "employee"],
		):
			workers[w.parent].append(w.employee)
	for r in rosters:
		r.employees = workers.get(r.name, [])
		r.workers = flt(r.custom_total_workers) or len(r.employees)
	return rosters


def manpower_data(from_d, to_d, companies, projects, group_by="project"):
	rosters = _rosters(from_d, to_d, companies, projects)
	labels = project_labels({r.project for r in rosters})
	keys = {
		"project": lambda r: f"{r.project} - {labels.get(r.project, '')}",
		"date": lambda r: str(r.date),
		"engineer": lambda r: r.custom_engineer_name or r.engineer or "(none)",
		"company": lambda r: r.company,
	}
	groups = group_sum(rosters, keys[group_by], ["workers"])
	link_filters = _link_filters(from_d, to_d, companies, projects)
	if group_by == "project":
		_project_links(groups, rosters, keys["project"], "Daily Roster", link_filters)
	for g in groups:
		g["rosters"] = g.pop("count")
		g["worker_days"] = g.pop("workers")
	return {
		"from_date": str(from_d),
		"to_date": str(to_d),
		"totals": {
			"rosters": len(rosters),
			"worker_days": money(sum(r.workers for r in rosters)),
			"projects": len({r.project for r in rosters}),
			"rosters_with_external_workers": sum(1 for r in rosters if r.custom_external_workers),
		},
		"group_by": group_by,
		"groups": groups,
		"open_in_erp": list_url("Daily Roster", link_filters),
		"notes": [
			"From submitted Daily Rosters. worker_days = total workers on the roster (internal employees)."
		],
	}


@tool("site")
def manpower(from_date=None, to_date=None, company=None, project=None, group_by="project"):
	"""Workers on site per day from Daily Roster, grouped by project / date / engineer / company."""
	from_d, to_d = date_range(from_date, to_date)
	return manpower_data(
		from_d,
		to_d,
		resolve_companies(company),
		resolve_projects(project),
		choice(group_by, ["project", "date", "engineer", "company"], "project"),
	)


@tool("site")
def dpr_missing(from_date=None, to_date=None, company=None, project=None):
	"""Project-days with a Daily Roster but no DPR (and DPRs with no roster)."""
	from_d, to_d = date_range(from_date, to_date, default_days=6)
	return dpr_missing_data(from_d, to_d, resolve_companies(company), resolve_projects(project))


def dpr_missing_data(from_d, to_d, companies, projects):
	rosters = _rosters(from_d, to_d, companies, projects)
	dprs = _dpr_rows(from_d, to_d, companies, projects)
	dpr_days = defaultdict(int)
	for d in dprs:
		dpr_days[(d.project, str(d.date))] += 1
	roster_days = {(r.project, str(r.date)) for r in rosters}
	labels = project_labels({r.project for r in rosters} | {d.project for d in dprs})
	missing = [
		{
			"date": str(r.date),
			"project": f"{r.project} - {labels.get(r.project, '')}",
			"engineer": r.custom_engineer_name or r.engineer,
			"workers": r.workers,
			"roster": r.name,
			"url": doc_url("Daily Roster", r.name),
		}
		for r in rosters
		if (r.project, str(r.date)) not in dpr_days
	]
	extra = [
		{"date": day, "project": f"{proj} - {labels.get(proj, '')}", "dprs": n}
		for (proj, day), n in sorted(dpr_days.items(), key=lambda kv: kv[0][1])
		if (proj, day) not in roster_days
	]
	return {
		"from_date": str(from_d),
		"to_date": str(to_d),
		"roster_days_without_dpr": cap(missing),
		"dpr_days_without_roster": cap(extra),
		"notes": ["Matched on project and date, like the 'Daily Roster vs DPR' report."],
	}


# ------------------------------------------------------------------ materials


def material_data(from_d, to_d, companies, projects, item=None, group_by="item", warehouse=None):
	filters = {
		"docstatus": 1,
		"purpose": "Material Issue",
		"company": ["in", companies],
		"posting_date": ["between", [from_d, to_d]],
	}
	entries = {
		e.name: e
		for e in frappe.get_all(
			"Stock Entry",
			filters=filters,
			fields=[
				"name",
				"posting_date",
				"company",
				"project",
				"custom_bulk_issue_source_doctype",
				"custom_source_purchase_receipt",
				"custom_source_material_transfer",
			],
		)
	}
	if not entries:
		return {
			"from_date": str(from_d),
			"to_date": str(to_d),
			"totals": {"lines": 0, "value": 0},
			"groups": [],
			"group_by": group_by,
		}
	names = list(entries)
	from_dpr = set(
		frappe.get_all(
			"DPR Material",
			filters={"parenttype": "Daily Progress Record", "stock_entry": ["in", names], "docstatus": 1},
			pluck="stock_entry",
		)
	)
	detail_filters = {"parenttype": "Stock Entry", "parent": ["in", names]}
	if warehouse:
		detail_filters["s_warehouse"] = ["like", f"%{warehouse}%"]
	lines = frappe.get_all(
		"Stock Entry Detail",
		filters=detail_filters,
		fields=[
			"parent",
			"item_code",
			"item_name",
			"transfer_qty",
			"stock_uom",
			"amount",
			"s_warehouse",
			"project",
			"boq_item",
		],
	)
	allowed = set(projects) if projects is not None else None
	needle = (item or "").lower()
	rows = []
	for line in lines:
		se = entries[line.parent]
		line.project = line.project or se.project
		if allowed is not None and line.project not in allowed:
			continue
		if (
			needle
			and needle not in (line.item_code or "").lower()
			and needle not in (line.item_name or "").lower()
		):
			continue
		line.posting_date = se.posting_date
		line.qty = flt(line.transfer_qty)
		line.value = flt(line.amount)
		line.source = (
			"DPR"
			if se.name in from_dpr
			else "Bulk issue"
			if se.custom_bulk_issue_source_doctype
			else "Auto (consumable on receipt/transfer)"
			if (se.custom_source_purchase_receipt or se.custom_source_material_transfer)
			else "Manual issue"
		)
		rows.append(line)
	labels = project_labels({r.project for r in rows if r.project})
	keys = {
		"item": lambda r: f"{r.item_code} - {r.item_name} ({r.stock_uom})",
		"project": lambda r: f"{r.project} - {labels.get(r.project, '')}" if r.project else "(no project)",
		"date": lambda r: str(r.posting_date),
		"source": lambda r: r.source,
		"warehouse": lambda r: r.s_warehouse,
	}
	groups = group_sum(rows, keys[group_by], ["qty", "value"])
	link_filters = _link_filters(from_d, to_d, companies, projects, "posting_date", purpose="Material Issue")
	if group_by == "project":
		_project_links(groups, rows, keys["project"], "Stock Entry", link_filters)
	for g in groups:
		g["lines"] = g.pop("count")
		if group_by != "item":
			g.pop("qty")  # quantities in different units cannot be added
	groups.sort(key=lambda g: -g["value"])
	return {
		"from_date": str(from_d),
		"to_date": str(to_d),
		"totals": {
			"lines": len(rows),
			"stock_entries": len({r.parent for r in rows}),
			"value": money(sum(r.value for r in rows)),
		},
		"group_by": group_by,
		"groups": cap(groups),
		"open_in_erp": list_url("Stock Entry", link_filters),
		"notes": [
			"Material Issue stock entries (submitted), valued at stock valuation rate. Covers DPR issues, bulk issues and auto-consumed consumables, each counted once.",
			"Quantities are in the item's stock unit.",
		],
	}


@tool("site")
def material_consumption(
	from_date=None, to_date=None, company=None, project=None, item=None, group_by="item", warehouse=None
):
	"""Material issued (consumed) at site: quantity and value, grouped by item / project / date / source / warehouse."""
	from_d, to_d = date_range(from_date, to_date)
	return material_data(
		from_d,
		to_d,
		resolve_companies(company),
		resolve_projects(project),
		item,
		choice(group_by, ["item", "project", "date", "source", "warehouse"], "item"),
		warehouse,
	)


# ------------------------------------------------------------------ labour


def _daily_rates(employees, to_d):
	"""employee -> list of (from_date, rate_per_day) newest first, from Salary Structure Assignments."""
	rates = defaultdict(list)
	if not employees:
		return rates
	for a in frappe.get_all(
		"Salary Structure Assignment",
		filters={"docstatus": 1, "employee": ["in", list(employees)], "from_date": ["<=", to_d]},
		fields=["employee", "from_date", "base", "variable"],
		order_by="from_date desc",
	):
		rates[a.employee].append((getdate(a.from_date), (flt(a.base) + flt(a.variable)) / 30))
	return rates


def _fallback_rate(employee):
	cache = frappe.flags.setdefault("erp_ai_rate_cache", {})  # per request
	if employee not in cache:
		try:
			from construction_management.api.employee_rate_cache import calculate_employee_daily_rate

			cache[employee] = flt(calculate_employee_daily_rate(employee)[0])
		except Exception:
			cache[employee] = 0
	return cache[employee]


def labour_data(from_d, to_d, companies, projects, group_by="project"):
	rosters = _rosters(from_d, to_d, companies, projects)
	# An employee on two rosters the same day counts half a day on each.
	per_day = defaultdict(int)
	for r in rosters:
		for e in set(r.employees):
			per_day[(e, str(r.date))] += 1
	employees = {e for e, _d in per_day}
	rates = _daily_rates(employees, to_d)
	names = {
		e.name: e.employee_name
		for e in frappe.get_all(
			"Employee", filters={"name": ["in", list(employees) or [""]]}, fields=["name", "employee_name"]
		)
	}

	lines, missing_rate = [], set()
	for r in rosters:
		for e in set(r.employees):
			day = getdate(r.date)
			rate = next((rt for start, rt in rates.get(e, []) if start <= day), 0) or _fallback_rate(e)
			if not rate:
				missing_rate.add(e)
			share = 1 / per_day[(e, str(r.date))]
			lines.append(
				frappe._dict(
					project=r.project,
					date=str(r.date),
					employee=e,
					worker_days=share,
					wages=rate * share,
					overtime_hours=0,
					overtime_amount=0,
				)
			)

	# Overtime: Overtime Slip rows carry date, project and amount.
	ot_filters = {"parenttype": "Overtime Slip", "date": ["between", [from_d, to_d]]}
	slips = {
		s.name: s
		for s in frappe.get_all(
			"Overtime Slip",
			filters={
				"docstatus": ["<", 2],
				"company": ["in", companies],
				"end_date": [">=", from_d],
				"start_date": ["<=", to_d],
			},
			fields=["name", "employee", "docstatus"],
		)
	}
	roster_project = {(e, str(r.date)): r.project for r in rosters for e in r.employees}
	allowed = set(projects) if projects is not None else None
	if slips:
		ot_filters["parent"] = ["in", list(slips)]
		for d in frappe.get_all(
			"Overtime Details",
			filters=ot_filters,
			fields=["parent", "date", "project", "overtime_duration", "overtime_amount"],
		):
			emp = slips[d.parent].employee
			proj = d.project or roster_project.get((emp, str(d.date)))
			if allowed is not None and proj not in allowed:
				continue
			lines.append(
				frappe._dict(
					project=proj,
					date=str(d.date),
					employee=emp,
					worker_days=0,
					wages=0,
					overtime_hours=flt(d.overtime_duration),
					overtime_amount=flt(d.overtime_amount),
				)
			)

	labels = project_labels({r.project for r in lines if r.project})
	if group_by == "project":
		key = lambda r: f"{r.project} - {labels.get(r.project, '')}" if r.project else "(no project)"  # noqa: E731
	elif group_by == "date":
		key = lambda r: r.date  # noqa: E731
	else:
		key = lambda r: f"{r.employee} - {names.get(r.employee, '')}"  # noqa: E731
	fields = ["worker_days", "wages", "overtime_hours", "overtime_amount"]
	groups = group_sum(lines, key, fields)
	link_filters = _link_filters(from_d, to_d, companies, projects)
	if group_by == "project":
		_project_links(groups, lines, key, "Daily Roster", link_filters)
	for g in groups:
		g.pop("count")
		g["labour_cost"] = money(g["wages"] + g["overtime_amount"])
	groups.sort(key=lambda g: -g["labour_cost"])

	dpr_labour = sum(flt(r.labour_cost) for r in _dpr_rows(from_d, to_d, companies, projects))
	totals = {f: money(sum(flt(r[f]) for r in lines)) for f in fields}
	totals["labour_cost"] = money(totals["wages"] + totals["overtime_amount"])
	return {
		"from_date": str(from_d),
		"to_date": str(to_d),
		"totals": totals,
		"dpr_labour_cost_for_comparison": money(dpr_labour),
		"group_by": group_by,
		"groups": cap(groups),
		"open_in_erp": {
			"rosters": list_url("Daily Roster", link_filters),
			"overtime_slips": list_url(
				"Overtime Slip",
				{
					"company": company_filter(companies),
					"docstatus": ["!=", 2],
					"start_date": ["<=", str(to_d)],
					"end_date": [">=", str(from_d)],
				},
			),
		},
		"employees_without_salary_rate": sorted(missing_rate),
		"notes": [
			"wages = Daily Roster worker-days x daily rate, where daily rate = (salary base + variable) / 30 from the Salary Structure Assignment in force that day.",
			"overtime = Overtime Slip amounts (draft and submitted) by the date and project worked.",
			"External/subcontract workers named on rosters are not costed here; their cost comes through purchase invoices.",
			"worker_days counts employees named on the roster, so it can be lower than the manpower tool's total (which uses the roster's worker count, including unnamed workers).",
		],
	}


@tool("labour")
def labour_cost(from_date=None, to_date=None, company=None, project=None, group_by="project"):
	"""Labour cost per project / date (or per employee for HR, Accounts Manager and CEO): roster wages plus overtime."""
	group_by = choice(group_by, ["project", "date", "employee"], "project")
	if group_by == "employee" and not can_see_salaries():
		raise frappe.PermissionError(
			_("Cost per employee is limited to HR Manager, Accounts Manager and CEO.")
		)
	from_d, to_d = date_range(from_date, to_date)
	return labour_data(from_d, to_d, resolve_companies(company), resolve_projects(project), group_by)
