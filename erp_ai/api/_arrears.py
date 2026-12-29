"""Why arrears were paid: the reason kept on Additional Salary, added to every salary answer.

The field comes from redtra_customisation (rpayroll/arrears.py); without it the reason reads as not recorded.
"""

import frappe
from frappe.utils import flt

from erp_ai.api._base import doc_url

DOCTYPE = "Additional Salary"
FIELD = "custom_arrears_reason"
NO_REASON = "Not recorded"
LIKE = ("like", "%arrear%")


def is_arrears(component):
	return "arrear" in (component or "").lower()


def has_field():
	return frappe.get_meta(DOCTYPE).has_field(FIELD)


def _reasons(names):
	if not names or not has_field():
		return {}
	return dict(
		frappe.get_all(DOCTYPE, filters={"name": ["in", list(names)]}, fields=["name", FIELD], as_list=True)
	)


def arrears_rows(companies, from_d=None, to_d=None, employee=None, drafts=False):
	"""Arrears entries, newest first. A recurring one counts when its dates overlap the period."""
	filters = {"salary_component": LIKE, "company": ["in", companies], "docstatus": ["<", 2] if drafts else 1}
	if employee:
		filters["employee"] = employee
	rows = frappe.get_all(
		DOCTYPE,
		filters=filters,
		fields=[
			"name", "employee", "employee_name", "department", "company", "salary_component", "amount", "payroll_date",
			"is_recurring", "from_date", "to_date", "docstatus", "owner", *([FIELD] if has_field() else []),
		],
		order_by="payroll_date desc, creation desc",
	)  # fmt: skip

	def inside(r):
		first, last = (r.from_date, r.to_date) if r.is_recurring else (r.payroll_date, r.payroll_date)
		return (not to_d or (first and first <= to_d)) and (not from_d or not last or last >= from_d)

	return [
		{
			"additional_salary": r.name,
			"employee": r.employee,
			"employee_name": r.employee_name,
			"department": r.department,
			"salary_component": r.salary_component,
			"amount": flt(r.amount, 2),
			"payroll_date": f"{r.from_date} to {r.to_date} (recurring)" if r.is_recurring else str(r.payroll_date or ""),
			"reason": r.get(FIELD) or NO_REASON,
			"status": "Submitted" if r.docstatus else "Draft",
			"entered_by": r.owner,
			"url": doc_url(DOCTYPE, r.name),
		}
		for r in rows
		if inside(r)
	]


def summary(rows, limit=100):
	return {
		"entries": len(rows),
		"amount": flt(sum(r["amount"] for r in rows), 2),
		"without_reason": sum(1 for r in rows if r["reason"] == NO_REASON),
		"truncated": len(rows) > limit,
		"rows": rows[:limit],
	}


def slip_arrears(slips):
	"""The arrears lines of salary slips, each with its reason. Callers have checked access to the slips."""
	if not slips:
		return []
	lines = frappe.get_all(
		"Salary Detail",
		filters={"parenttype": "Salary Slip", "parent": ["in", list(slips)], "salary_component": LIKE, "amount": ["!=", 0]},
		fields=["parent", "salary_component", "amount", "additional_salary"],
		order_by="parent, idx",
	)
	reasons = _reasons({line.additional_salary for line in lines if line.additional_salary})
	return [
		{
			"salary_slip": line.parent,
			"salary_component": line.salary_component,
			"amount": flt(line.amount, 2),
			"reason": reasons.get(line.additional_salary) or NO_REASON,
			"additional_salary": line.additional_salary,
			"url": doc_url(DOCTYPE, line.additional_salary) if line.additional_salary else None,
		}
		for line in lines
	]
