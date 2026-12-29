"""HR tools: headcount, attendance, leave, payroll, document expiry and one employee's profile.

Only HR Manager, HR User and CEO can use them (the "hr" toolset is exclusive: System Manager alone does
not unlock it). Results are limited to the user's companies.
"""

from collections import defaultdict

import frappe
from frappe import _
from frappe.utils import add_days, add_months, cint, date_diff, flt, get_first_day, get_last_day, getdate, today

from erp_ai.api import _arrears
from erp_ai.api._base import (
	between,
	cap,
	choice,
	company_filter,
	date_range,
	doc_url,
	list_url,
	money,
	resolve_companies,
	tool,
)

EMPLOYEE_FIELDS = [
	"name",
	"employee_name",
	"company",
	"status",
	"department",
	"designation",
	"branch",
	"employment_type",
	"gender",
	"grade",
	"date_of_joining",
	"relieving_date",
	"holiday_list",
	"custom_nationality",
]
EMPLOYEE_GROUPS = {
	"department": "department",
	"designation": "designation",
	"branch": "branch",
	"nationality": "custom_nationality",
	"employment_type": "employment_type",
	"gender": "gender",
	"grade": "grade",
	"company": "company",
}
# Expiry dates kept on Employee (custom fields from the UAE HR set-up, plus the standard passport field).
DOCUMENTS = {
	"visa": ("custom_visa_expiry", "Visa"),
	"emirates_id": ("custom_emirates_id_exp_date", "Emirates ID"),
	"passport": ("valid_upto", "Passport"),
	"medical_insurance": ("custom_medical_insurance_expiry_date", "Medical insurance"),
	"driving_license": ("custom_drivin_license_expiry_date", "Driving licence"),
}
ATTENDANCE_STATUSES = ["Present", "Absent", "On Leave", "Half Day", "Work From Home"]


def _fields(doctype, wanted):
	"""Only the fields this site has (custom fields may be missing on another site)."""
	valid = set(frappe.get_meta(doctype).get_valid_columns())
	return [f for f in wanted if f in valid]


def _label(value):
	return value or "(not set)"


def _employee_row(e, **extra):
	return {
		"employee": e.name,
		"name": e.employee_name,
		"designation": e.designation,
		"department": e.department,
		**extra,
		"url": doc_url("Employee", e.name),
	}


def _employees(companies, active_only=True, extra_filters=None, fields=None):
	filters = {"company": ["in", companies], **(extra_filters or {})}
	if active_only:
		filters["status"] = "Active"
	return frappe.get_all(
		"Employee",
		filters=filters,
		fields=_fields("Employee", fields or EMPLOYEE_FIELDS),
		order_by="employee_name",
	)


def _resolve_employee(employee, companies):
	"""Accept an employee ID or (part of) a name; refuse employees outside the user's companies."""
	employee = (employee or "").strip()
	if not employee:
		frappe.throw(_("Give an employee ID or name."))
	if frappe.db.exists("Employee", employee):
		if frappe.db.get_value("Employee", employee, "company") not in companies:
			raise frappe.PermissionError(_("Employee {0} is not in your companies.").format(employee))
		return employee
	matches = frappe.get_all(
		"Employee",
		filters={"company": ["in", companies]},
		or_filters=[["employee_name", "like", f"%{employee}%"], ["name", "like", f"%{employee}%"]],
		fields=["name", "employee_name", "status", "designation"],
		order_by="status, employee_name",
		limit=15,
	)
	if not matches:
		frappe.throw(_("No employee matches {0}.").format(employee))
	active = [m for m in matches if m.status == "Active"]
	if len(matches) == 1 or len(active) == 1:
		return (active or matches)[0].name
	frappe.throw(
		_("Several employees match {0}: {1}. Use the employee ID.").format(
			employee,
			"; ".join(f"{m.name} {m.employee_name} ({m.designation or m.status})" for m in matches),
		)
	)


def _holidays(holiday_lists, from_d, to_d):
	"""{holiday list: set of holiday dates} for the range."""
	out = defaultdict(set)
	if holiday_lists:
		for h in frappe.get_all(
			"Holiday",
			filters={"parent": ["in", list(holiday_lists)], "holiday_date": ["between", [from_d, to_d]]},
			fields=["parent", "holiday_date"],
		):
			out[h.parent].add(getdate(h.holiday_date))
	return out


def _company_holiday_lists(companies):
	return dict(
		frappe.get_all(
			"Company",
			filters={"name": ["in", companies]},
			fields=["name", "default_holiday_list"],
			as_list=True,
		)
	)


# ------------------------------------------------------------------ headcount


def headcount_data(companies, group_by, from_d, to_d, list_limit=50):
	employees = _employees(companies, active_only=False)
	active = [e for e in employees if e.status == "Active"]
	field = EMPLOYEE_GROUPS[group_by]
	groups = defaultdict(int)
	for e in active:
		groups[_label(e.get(field))] += 1
	joiners = [e for e in employees if e.date_of_joining and from_d <= getdate(e.date_of_joining) <= to_d]
	leavers = [e for e in employees if e.relieving_date and from_d <= getdate(e.relieving_date) <= to_d]
	status = defaultdict(int)
	for e in employees:
		status[e.status] += 1
	company = company_filter(companies)
	return {
		"active": len(active),
		"by_status": dict(status),
		"group_by": group_by,
		"groups": [
			{"group": k, "active": v} for k, v in sorted(groups.items(), key=lambda kv: (-kv[1], kv[0]))
		],
		"from_date": str(from_d),
		"to_date": str(to_d),
		"joined": {
			"count": len(joiners),
			"employees": cap(
				[_employee_row(e, date_of_joining=str(e.date_of_joining)) for e in joiners], list_limit
			),
			"open_in_erp": list_url(
				"Employee", {"company": company, "date_of_joining": between(from_d, to_d)}
			),
		},
		"left": {
			"count": len(leavers),
			"employees": cap(
				[_employee_row(e, relieving_date=str(e.relieving_date), status=e.status) for e in leavers],
				list_limit,
			),
			"open_in_erp": list_url(
				"Employee", {"company": company, "relieving_date": between(from_d, to_d)}
			),
		},
		"open_in_erp": list_url("Employee", {"company": company, "status": "Active"}),
		"notes": [
			"Active = Employee status Active today. Joined/left use date of joining and relieving date."
		],
	}


@tool("hr")
def hr_headcount(company=None, group_by="department", from_date=None, to_date=None):
	"""Active employees grouped by department / designation / branch / nationality / ..., plus joiners and leavers."""
	to_d = getdate(to_date or today())
	from_d = getdate(from_date) if from_date else get_first_day(to_d)
	from_d, to_d = date_range(from_d, to_d)
	return headcount_data(
		resolve_companies(company),
		choice(group_by, list(EMPLOYEE_GROUPS), "department"),
		from_d,
		to_d,
	)


# ------------------------------------------------------------------ attendance


def attendance_data(
	from_d, to_d, companies, group_by="status", department=None, employee=None, list_limit=100
):
	filters = {"docstatus": 1, "company": ["in", companies], "attendance_date": ["between", [from_d, to_d]]}
	emp_filters = {}
	if department:
		filters["department"] = emp_filters["department"] = ["like", f"%{department}%"]
	if employee:
		filters["employee"] = emp_filters["name"] = employee
	rows = frappe.get_all(
		"Attendance",
		filters=filters,
		fields=_fields(
			"Attendance",
			[
				"name",
				"employee",
				"employee_name",
				"attendance_date",
				"status",
				"department",
				"project",
				"leave_type",
				"late_entry",
				"early_exit",
				"working_hours",
			],
		),
		order_by="attendance_date, employee_name",
	)
	totals = {s: 0 for s in ATTENDANCE_STATUSES}
	for r in rows:
		totals[r.status] = totals.get(r.status, 0) + 1
	totals["late_entry"] = sum(1 for r in rows if r.get("late_entry"))
	totals["early_exit"] = sum(1 for r in rows if r.get("early_exit"))

	keys = {
		"status": lambda r: r.status,
		"date": lambda r: str(r.attendance_date),
		"department": lambda r: _label(r.department),
		"employee": lambda r: f"{r.employee} - {r.employee_name}",
		"project": lambda r: _label(r.get("project")),
	}
	groups = defaultdict(lambda: defaultdict(int))
	for r in rows:
		g = groups[keys[group_by](r)]
		g[r.status] += 1
		if r.get("late_entry"):
			g["late_entry"] += 1
	group_rows = [{"group": k, **v} for k, v in sorted(groups.items())]

	# Employees with no attendance on a working day (holidays skipped), for ranges up to a month.
	unmarked, unmarked_note = None, None
	days = date_diff(to_d, from_d) + 1
	if days <= 31:
		staff = _employees(companies, extra_filters=emp_filters)
		default_lists = _company_holiday_lists(companies)
		holidays = _holidays(
			{e.get("holiday_list") or default_lists.get(e.company) for e in staff} - {None}, from_d, to_d
		)
		marked = {(r.employee, getdate(r.attendance_date)) for r in rows}
		missing = []
		for e in staff:
			off = holidays.get(e.get("holiday_list") or default_lists.get(e.company), set())
			for i in range(days):
				d = add_days(from_d, i)
				if (e.date_of_joining and getdate(e.date_of_joining) > d) or d in off:
					continue
				if (e.name, d) not in marked:
					missing.append(_employee_row(e, date=str(d)))
		unmarked = {"count": len(missing), "employee_days": cap(missing, list_limit)}
	else:
		unmarked_note = "Unmarked attendance is only checked for ranges of up to 31 days."

	company = company_filter(companies)
	link = {
		"company": company,
		"docstatus": 1,
		"attendance_date": between(from_d, to_d),
		"department": filters.get("department"),
		"employee": employee,
	}
	out = {
		"from_date": str(from_d),
		"to_date": str(to_d),
		"records": len(rows),
		"totals": totals,
		"group_by": group_by,
		"groups": cap(group_rows),
		"unmarked": unmarked,
		"open_in_erp": list_url("Attendance", link),
		"open_by_status": {
			s: list_url("Attendance", {**link, "status": s}) for s in ATTENDANCE_STATUSES if totals.get(s)
		},
		"notes": [
			"Submitted Attendance records. 'unmarked' = active employees with no attendance on a working day "
			"(the employee's or company's holiday list is skipped)."
		],
	}
	if unmarked_note:
		out["notes"].append(unmarked_note)
	if days == 1:
		out["not_present"] = cap(
			[
				_employee_row(
					frappe._dict(
						name=r.employee,
						employee_name=r.employee_name,
						designation=None,
						department=r.department,
					),
					status=r.status,
					leave_type=r.get("leave_type"),
					late_entry=bool(r.get("late_entry")),
					attendance=r.name,
					attendance_url=doc_url("Attendance", r.name),
				)
				for r in rows
				if r.status != "Present" or r.get("late_entry")
			],
			list_limit,
		)
	return out


@tool("hr")
def attendance_summary(
	from_date=None, to_date=None, company=None, group_by="status", department=None, employee=None
):
	"""Attendance counts (present, absent, on leave, half day, late) and who is not marked, by status / date / department / employee / project."""
	from_d, to_d = date_range(from_date, to_date)
	companies = resolve_companies(company)
	return attendance_data(
		from_d,
		to_d,
		companies,
		choice(group_by, ["status", "date", "department", "employee", "project"], "status"),
		department,
		_resolve_employee(employee, companies) if employee else None,
	)


# ------------------------------------------------------------------ leave


def _leave_balance(employee, on_date):
	"""Leave balance per leave type, as on the Leave Application form.

	Same calculation as hrms get_leave_details, which also runs a permission-checked Leave Type query
	that CEO users without an HR role would fail; the HR toolset gate already covers access here.
	"""
	from hrms.hr.doctype.leave_application.leave_application import (
		get_leave_allocation_records,
		get_leave_balance_on,
		get_leaves_for_period,
		get_leaves_pending_approval_for_period,
	)

	out = []
	for leave_type, allocation in (get_leave_allocation_records(employee, on_date) or {}).items():
		remaining = get_leave_balance_on(
			employee,
			leave_type,
			on_date,
			to_date=allocation.to_date,
			consider_all_leaves_in_the_allocation_period=True,
		)
		taken = get_leaves_for_period(employee, leave_type, allocation.from_date, allocation.to_date) * -1
		pending = get_leaves_pending_approval_for_period(
			employee, leave_type, allocation.from_date, allocation.to_date
		)
		expired = flt(allocation.total_leaves_allocated) - (flt(remaining) + flt(taken))
		out.append(
			{
				"leave_type": leave_type,
				"allocation_period": f"{allocation.from_date} to {allocation.to_date}",
				"allocated": flt(allocation.total_leaves_allocated, 2),
				"taken": flt(taken, 2),
				"pending_approval": flt(pending, 2),
				"expired": flt(expired, 2) if expired > 0 else 0,
				"remaining": flt(remaining, 2),
			}
		)
	return out


@tool("hr")
def leave_summary(from_date=None, to_date=None, company=None, employee=None):
	"""Who is on approved leave in a period, leave applications waiting for approval, and one employee's leave balance."""
	from_d, to_d = date_range(from_date, to_date)
	companies = resolve_companies(company)
	emp = _resolve_employee(employee, companies) if employee else None
	filters = {
		"docstatus": 1,
		"status": "Approved",
		"company": ["in", companies],
		"from_date": ["<=", to_d],
		"to_date": [">=", from_d],
	}
	if emp:
		filters["employee"] = emp
	fields = [
		"name",
		"employee",
		"employee_name",
		"department",
		"leave_type",
		"from_date",
		"to_date",
		"total_leave_days",
		"leave_approver",
		"posting_date",
		"status",
	]
	on_leave = frappe.get_all("Leave Application", filters=filters, fields=fields, order_by="from_date")
	by_type = defaultdict(lambda: [0, 0.0])
	for la in on_leave:
		by_type[la.leave_type][0] += 1
		by_type[la.leave_type][1] += flt(la.total_leave_days)
	pending_filters = {"docstatus": 0, "status": "Open", "company": ["in", companies]}
	if emp:
		pending_filters["employee"] = emp
	pending = frappe.get_all(
		"Leave Application", filters=pending_filters, fields=fields, order_by="from_date"
	)

	def row(la):
		return {
			"employee": la.employee,
			"name": la.employee_name,
			"department": la.department,
			"leave_type": la.leave_type,
			"from_date": str(la.from_date),
			"to_date": str(la.to_date),
			"days": flt(la.total_leave_days),
			"approver": la.leave_approver,
			"url": doc_url("Leave Application", la.name),
		}

	company = company_filter(companies)
	out = {
		"from_date": str(from_d),
		"to_date": str(to_d),
		"on_leave": {
			"count": len(on_leave),
			"by_leave_type": [
				{"leave_type": k, "applications": v[0], "days": v[1]} for k, v in sorted(by_type.items())
			],
			"applications": cap([row(la) for la in on_leave]),
			"open_in_erp": list_url(
				"Leave Application",
				{
					"company": company,
					"docstatus": 1,
					"status": "Approved",
					"from_date": ["<=", str(to_d)],
					"to_date": [">=", str(from_d)],
					"employee": emp,
				},
			),
		},
		"waiting_for_approval": {
			"count": len(pending),
			"applications": cap([row(la) for la in pending]),
			"open_in_erp": list_url(
				"Leave Application", {"company": company, "docstatus": 0, "status": "Open", "employee": emp}
			),
		},
	}
	if emp:
		try:
			out["balance"] = {"employee": emp, "as_of": str(to_d), "leave_types": _leave_balance(emp, to_d)}
		except Exception as e:
			out["balance"] = {"employee": emp, "error": str(e)[:200]}
	return out


# ------------------------------------------------------------------ payroll


def _month_range(month):
	"""'2026-11' -> (2026-11-01, 2026-11-30): payroll months are matched on the slip period's end date."""
	try:
		first = getdate(f"{month.strip()}-01")
	except Exception:
		frappe.throw(_("Month must look like YYYY-MM."))
	return first, get_last_day(first)


def _latest_slip_month(companies):
	latest = frappe.get_all(
		"Salary Slip",
		filters={"company": ["in", companies], "docstatus": ["<", 2]},
		fields=["end_date"],
		order_by="end_date desc",
		limit=1,
	)
	d = getdate(latest[0].end_date) if latest else getdate(today())
	return get_first_day(d), get_last_day(d)


def payroll_data(from_d, to_d, companies, group_by="department", list_limit=50):
	"""Payroll whose slip period ENDS between from_d and to_d.

	SKADA runs payroll from the 26th to the 25th, so "November payroll" is 26 Oct - 25 Nov: its slips end
	in November. Additional salary, overtime and missing slips use the slips' actual period.
	"""
	slips = frappe.get_all(
		"Salary Slip",
		filters={
			"company": ["in", companies],
			"docstatus": ["<", 2],
			"end_date": ["between", [from_d, to_d]],
		},
		fields=[
			"start_date",
			"end_date",
			"name",
			"employee",
			"employee_name",
			"department",
			"designation",
			"branch",
			"docstatus",
			"payroll_entry",
			"gross_pay",
			"total_deduction",
			"net_pay",
		],
	)
	sums = ("gross_pay", "total_deduction", "net_pay")
	month_from, month_to = from_d, to_d
	if slips:  # the payroll period itself, e.g. 2026-10-26 to 2026-11-25
		from_d = min(getdate(s.start_date) for s in slips)
		to_d = max(getdate(s.end_date) for s in slips)

	def totals(rows):
		return {"slips": len(rows), **{f: money(sum(flt(r[f]) for r in rows)) for f in sums}}

	keys = {
		"department": lambda r: _label(r.department),
		"designation": lambda r: _label(r.designation),
		"branch": lambda r: _label(r.branch),
		"employee": lambda r: f"{r.employee} - {r.employee_name}",
		"payroll_entry": lambda r: _label(r.payroll_entry),
	}
	grouped = defaultdict(list)
	for s in slips:
		grouped[keys[group_by](s)].append(s)
	groups = [{"group": k, **totals(v)} for k, v in grouped.items()]
	groups.sort(key=lambda g: -g["net_pay"])

	entries = frappe.get_all(
		"Payroll Entry",
		filters={
			"company": ["in", companies],
			"docstatus": ["<", 2],
			"end_date": ["between", [month_from, month_to]],
		},
		fields=_fields(
			"Payroll Entry",
			[
				"name",
				"posting_date",
				"status",
				"start_date",
				"end_date",
				"number_of_employees",
				"salary_slips_created",
				"salary_slips_submitted",
			],
		),
		order_by="start_date",
	)

	additional = defaultdict(lambda: [0, 0.0, None])
	for a in frappe.get_all(
		"Additional Salary",
		filters={"company": ["in", companies], "docstatus": 1, "payroll_date": ["between", [from_d, to_d]]},
		fields=["salary_component", "type", "amount"],
	):
		g = additional[a.salary_component]
		g[0] += 1
		g[1] += flt(a.amount)
		g[2] = a.type

	ot_slips = frappe.get_all(
		"Overtime Slip",
		filters={
			"company": ["in", companies],
			"docstatus": ["<", 2],
			"start_date": ["<=", to_d],
			"end_date": [">=", from_d],
		},
		fields=["name", "docstatus"],
	)
	ot_amount = ot_hours = 0.0
	if ot_slips:
		for d in frappe.get_all(
			"Overtime Details",
			filters={"parenttype": "Overtime Slip", "parent": ["in", [o.name for o in ot_slips]]},
			fields=["overtime_amount", "overtime_duration"],
		):
			ot_amount += flt(d.overtime_amount)
			ot_hours += flt(d.overtime_duration)

	with_slip = {s.employee for s in slips}
	staff = _employees(
		companies,
		active_only=False,
		extra_filters={"status": ["!=", "Inactive"], "date_of_joining": ["<=", to_d]},
	)
	without = [
		e
		for e in staff
		if e.name not in with_slip
		and not (e.relieving_date and getdate(e.relieving_date) < from_d)
		and (e.status == "Active" or e.relieving_date)
	]

	advances = frappe.get_all(
		"Employee Advance",
		filters={"company": ["in", companies], "docstatus": 1},
		fields=[
			"name",
			"employee",
			"employee_name",
			"paid_amount",
			"claimed_amount",
			"return_amount",
			"status",
		],
	)
	outstanding = [
		a for a in advances if flt(a.paid_amount) - flt(a.claimed_amount) - flt(a.return_amount) > 0.01
	]

	company = company_filter(companies)
	arrears = _arrears.summary(_arrears.arrears_rows(companies, from_d, to_d))
	return {
		"payroll_month": month_from.strftime("%B %Y") if month_from.month == month_to.month else None,
		"period": {"from": str(from_d), "to": str(to_d)},
		"salary_slips": {
			"submitted": totals([s for s in slips if s.docstatus == 1]),
			"draft": totals([s for s in slips if s.docstatus == 0]),
			"open_in_erp": list_url(
				"Salary Slip",
				{"company": company, "docstatus": ["!=", 2], "end_date": between(month_from, month_to)},
			),
		},
		"group_by": group_by,
		"groups": cap(groups),
		"payroll_entries": [
			{
				**{k: (str(v) if k.endswith("date") else v) for k, v in e.items() if k != "name"},
				"payroll_entry": e.name,
				"url": doc_url("Payroll Entry", e.name),
			}
			for e in entries
		],
		"additional_salary": [
			{"salary_component": k, "type": v[2], "entries": v[0], "amount": money(v[1])}
			for k, v in sorted(additional.items(), key=lambda kv: -kv[1][1])
		],
		"arrears": arrears,
		"overtime": {
			"slips": len(ot_slips),
			"draft": sum(1 for o in ot_slips if o.docstatus == 0),
			"hours": money(ot_hours),
			"amount": money(ot_amount),
			"open_in_erp": list_url(
				"Overtime Slip",
				{
					"company": company,
					"docstatus": ["!=", 2],
					"start_date": ["<=", str(to_d)],
					"end_date": [">=", str(from_d)],
				},
			),
		},
		"employees_without_salary_slip": {
			"count": len(without),
			"employees": cap([_employee_row(e, status=e.status) for e in without], list_limit),
		},
		"advances_outstanding": {
			"count": len(outstanding),
			"amount": money(
				sum(flt(a.paid_amount) - flt(a.claimed_amount) - flt(a.return_amount) for a in outstanding)
			),
			"open_in_erp": list_url("Employee Advance", {"company": company, "docstatus": 1}),
		},
		"notes": [
			"Payroll month = salary slips whose period ends in that month (payroll runs 26th to 25th); cancelled slips are left out.",
			"Arrears = submitted Additional Salary for arrears in the period, each with the reason HR gave; tell the user the reason with the amount.",
			"Overtime = Overtime Slips (draft and submitted) overlapping the range; amounts from their Overtime Details.",
			"employees_without_salary_slip = employees active in the period (not Inactive, not relieved before it) with no slip.",
			"Advances outstanding = paid minus claimed minus returned, for all submitted Employee Advances.",
		],
	}


@tool("hr")
def payroll_summary(month=None, from_date=None, to_date=None, company=None, group_by="department"):
	"""Payroll for a month (slips whose period ends in it, e.g. November = 26 Oct - 25 Nov): salary slips (draft / submitted, gross, deductions, net), payroll entries, additional salary, overtime, employees without a slip, outstanding advances."""
	companies = resolve_companies(company)
	if month:
		from_d, to_d = _month_range(month)
	elif from_date or to_date:
		from_d, to_d = date_range(from_date, to_date)
	else:
		from_d, to_d = _latest_slip_month(companies)
	return payroll_data(
		from_d,
		to_d,
		companies,
		choice(group_by, ["department", "designation", "branch", "employee", "payroll_entry"], "department"),
	)


# ------------------------------------------------------------------ documents


def expiry_data(companies, within_days=60, documents=None, include_expired=True, list_limit=200):
	today_d = getdate(today())
	until = add_days(today_d, within_days)
	valid = set(frappe.get_meta("Employee").get_valid_columns())
	docs = {k: v for k, v in DOCUMENTS.items() if v[0] in valid and (not documents or k in documents)}
	staff = _employees(
		companies,
		fields=["name", "employee_name", "designation", "department", *[f for f, _l in docs.values()]],
	)
	summary, items = [], []
	for field, label in docs.values():
		expired = expiring = not_recorded = to_check = 0
		for e in staff:
			d = e.get(field)
			if not d:
				not_recorded += 1
				continue
			d = getdate(d)
			if d.year < 2000 or d.year > today_d.year + 15:  # typed with a wrong year, e.g. 0208
				to_check += 1
				items.append(_employee_row(e, document=label, expiry_date=str(d), date_looks_wrong=True))
				continue
			if d < today_d:
				expired += 1
				if not include_expired:
					continue
			elif d <= until:
				expiring += 1
			else:
				continue
			items.append(
				_employee_row(
					e,
					document=label,
					expiry_date=str(d),
					days_left=date_diff(d, today_d),
				)
			)
		summary.append(
			{
				"document": label,
				"expired": expired,
				f"expiring_in_{within_days}_days": expiring,
				"not_recorded": not_recorded,
				"date_looks_wrong": to_check,
				"open_in_erp": list_url(
					"Employee",
					{
						"company": company_filter(companies),
						"status": "Active",
						field: ["<=", str(until)]
						if include_expired
						else ["between", [str(today_d), str(until)]],
					},
				),
			}
		)
	items.sort(key=lambda i: (not i.get("date_looks_wrong"), i["expiry_date"], i["name"] or ""))
	return {
		"today": str(today_d),
		"within_days": within_days,
		"active_employees": len(staff),
		"summary": summary,
		"items": cap(items, list_limit),
		"notes": [
			"Active employees only. Dates come from the Employee record; 'expired' may also mean the new date "
			"was not entered after renewal.",
			"date_looks_wrong = a year before 2000 or far in the future (typing error); listed first so HR can fix them.",
		],
	}


@tool("hr")
def hr_document_expiry(within_days=60, document=None, company=None, include_expired=True):
	"""Visas, Emirates IDs, passports, medical insurance and driving licences expired or expiring soon (active employees)."""
	within_days = min(max(cint(within_days) or 60, 0), 366)
	documents = None
	if document and document.strip().lower() != "all":
		documents = [choice(document, list(DOCUMENTS), "visa")]
	if isinstance(include_expired, str):
		include_expired = include_expired.strip().lower() not in ("0", "false", "no")
	return expiry_data(resolve_companies(company), within_days, documents, bool(include_expired))


# ------------------------------------------------------------------ one employee


@tool("hr")
def employee_profile(employee):
	"""One employee: job details, document expiry dates, current salary, leave balance, this month's attendance, last salary slip, advances."""
	companies = resolve_companies(None)
	emp = _resolve_employee(employee, companies)
	fields = _fields(
		"Employee",
		[
			*EMPLOYEE_FIELDS,
			"reports_to",
			"leave_approver",
			"date_of_birth",
			"cell_number",
			"company_email",
			"custom_visa_status",
			"custom_sponsor",
			"custom_mohre_profession",
			"custom_accomodation",
			"custom_room_no",
			*[f for f, _l in DOCUMENTS.values()],
		],
	)
	e = frappe.db.get_value("Employee", emp, fields, as_dict=True)
	today_d = getdate(today())
	profile = {k: (str(v) if hasattr(v, "isoformat") else v) for k, v in e.items() if v not in (None, "")}
	profile.pop("holiday_list", None)
	documents = []
	for field, label in DOCUMENTS.values():
		if e.get(field):
			d = getdate(e.get(field))
			wrong = d.year < 2000 or d.year > today_d.year + 15
			documents.append(
				{
					"document": label,
					"expiry_date": str(d),
					"days_left": None if wrong else date_diff(d, today_d),
					"date_looks_wrong": wrong,
				}
			)
		profile.pop(field, None)

	ssa = frappe.get_all(
		"Salary Structure Assignment",
		filters={"employee": emp, "docstatus": 1, "from_date": ["<=", today_d]},
		fields=["name", "from_date", "salary_structure", "base", "variable"],
		order_by="from_date desc",
		limit=1,
	)
	slip = frappe.get_all(
		"Salary Slip",
		filters={"employee": emp, "docstatus": ["<", 2]},
		fields=["name", "start_date", "end_date", "docstatus", "gross_pay", "total_deduction", "net_pay"],
		order_by="start_date desc",
		limit=1,
	)
	month_start = get_first_day(today_d)
	attendance = defaultdict(int)
	for a in frappe.get_all(
		"Attendance",
		filters={"employee": emp, "docstatus": 1, "attendance_date": ["between", [month_start, today_d]]},
		fields=["status"],
	):
		attendance[a.status] += 1
	advances = frappe.get_all(
		"Employee Advance",
		filters={"employee": emp, "docstatus": 1},
		fields=["paid_amount", "claimed_amount", "return_amount"],
	)
	try:
		leave = _leave_balance(emp, today_d)
	except Exception as ex:
		leave = {"error": str(ex)[:200]}

	return {
		"employee": emp,
		"url": doc_url("Employee", emp),
		"profile": profile,
		"documents": documents,
		"current_salary": {
			"from_date": str(ssa[0].from_date),
			"salary_structure": ssa[0].salary_structure,
			"base": money(ssa[0].base) or None,
			"variable": money(ssa[0].variable) or None,
			"note": None
			if flt(ssa[0].base) or flt(ssa[0].variable)
			else "Salary is set in the employee's salary structure, not as base; see the last salary slip.",
			"url": doc_url("Salary Structure Assignment", ssa[0].name),
		}
		if ssa
		else None,
		"leave_balance": leave,
		"attendance_this_month": {"from": str(month_start), "to": str(today_d), **attendance},
		"last_salary_slip": {
			"slip": slip[0].name,
			"period": f"{slip[0].start_date} to {slip[0].end_date}",
			"status": "Submitted" if slip[0].docstatus == 1 else "Draft",
			"gross_pay": money(slip[0].gross_pay),
			"deductions": money(slip[0].total_deduction),
			"net_pay": money(slip[0].net_pay),
			"arrears": _arrears.slip_arrears([slip[0].name]),
			"url": doc_url("Salary Slip", slip[0].name),
		}
		if slip
		else None,
		"arrears_last_12_months": _arrears.summary(
			_arrears.arrears_rows(companies, getdate(add_months(today_d, -12)), None, emp)
		),
		"advance_outstanding": money(
			sum(flt(a.paid_amount) - flt(a.claimed_amount) - flt(a.return_amount) for a in advances)
		),
		"links": {
			"attendance": list_url("Attendance", {"employee": emp, "docstatus": 1}),
			"leave_applications": list_url("Leave Application", {"employee": emp}),
			"salary_slips": list_url("Salary Slip", {"employee": emp}),
		},
	}
