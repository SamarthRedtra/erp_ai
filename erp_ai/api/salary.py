"""Additional Salary from the connector: arrears with their reasons, and adding entries.

The "hr" toolset opens these; adding, submitting and changing also need the person's own ERP permission
on Additional Salary. Nothing is saved until the tool is called with confirm=true.
"""

import frappe
from frappe import _
from frappe.utils import cint, flt, getdate

from erp_ai.api import _arrears
from erp_ai.api._base import confirm_first, date_range, doc_url, resolve_companies, tool
from erp_ai.api.hr import _resolve_employee

DOCTYPE = _arrears.DOCTYPE


@tool("hr")
def arrears(from_date=None, to_date=None, employee=None, company=None):
	companies = resolve_companies(company)
	from_d, to_d = date_range(from_date, to_date) if from_date or to_date else (None, None)
	emp = _resolve_employee(employee, companies) if employee else None
	out = _arrears.summary(_arrears.arrears_rows(companies, from_d, to_d, emp, drafts=True), limit=500)
	out["period"] = {"from": str(from_d), "to": str(to_d)} if from_d else "all"
	return out


def _component(name):
	name = (name or "").strip()
	if frappe.db.exists("Salary Component", name):
		found = [name]
	else:
		found = frappe.get_all(
			"Salary Component", filters={"name": ["like", f"%{name}%"], "disabled": 0}, pluck="name", limit=10
		)
	if len(found) != 1:
		frappe.throw(
			_("Which salary component? {0}").format("; ".join(found)) if found else _("No salary component matches {0}.").format(name)
		)
	return found[0]


def _view(doc):
	return {
		"additional_salary": None if doc.is_new() else doc.name,
		"employee": doc.employee,
		"employee_name": frappe.db.get_value("Employee", doc.employee, "employee_name"),
		"company": doc.company,
		"salary_component": doc.salary_component,
		"type": frappe.db.get_value("Salary Component", doc.salary_component, "type"),
		"amount": flt(doc.amount, 2),
		"payroll_date": str(doc.payroll_date or ""),
		"reason": doc.get(_arrears.FIELD) or None,
		"status": {0: "Draft", 1: "Submitted", 2: "Cancelled"}[doc.docstatus],
		"url": None if doc.is_new() else doc_url(DOCTYPE, doc.name),
	}


@tool("hr")
def additional_salary_add(employee, salary_component, amount, payroll_date, reason=None, submit=False, confirm=False):
	employee = _resolve_employee(employee, resolve_companies(None))
	component = _component(salary_component)
	if flt(amount) <= 0:
		frappe.throw(_("The amount must be more than zero."))
	from hrms.payroll.doctype.salary_structure_assignment.salary_structure_assignment import get_employee_currency

	doc = frappe.new_doc(DOCTYPE)
	doc.update(
		{
			"employee": employee,
			"company": frappe.db.get_value("Employee", employee, "company"),
			"salary_component": component,
			"type": frappe.db.get_value("Salary Component", component, "type"),
			"amount": flt(amount),
			"currency": get_employee_currency(employee),
			"payroll_date": getdate(payroll_date),
			"overwrite_salary_structure_amount": 0,
			_arrears.FIELD: (reason or "").strip(),
		}
	)
	doc.check_permission("create")
	if cint(submit):
		doc.check_permission("submit")
	if not cint(confirm):
		# The ERP's own checks, so a missing reason or a wrong date shows before anything is saved
		doc.run_method("before_validate")
		doc.run_method("validate")
		same = frappe.get_all(
			DOCTYPE,
			filters={
				"employee": employee, "salary_component": component, "payroll_date": doc.payroll_date, "docstatus": ["<", 2],
			},
			fields=["name", "amount", "docstatus"],
		)  # fmt: skip
		return confirm_first(
			"Submit this Additional Salary; it is paid with that payroll." if cint(submit) else "Save this Additional Salary as a draft.",
			entry=_view(doc),
			already_there=[{**row, "url": doc_url(DOCTYPE, row.name)} for row in same],
		)
	doc.insert()
	if cint(submit):
		doc.submit()
	return {"done": True, "entry": _view(doc)}


def _entry(name, permission):
	if not frappe.db.exists(DOCTYPE, name):
		frappe.throw(_("Additional Salary {0} not found.").format(name))
	doc = frappe.get_doc(DOCTYPE, name)
	if doc.company not in resolve_companies(None):
		raise frappe.PermissionError(_("{0} is not in your companies.").format(name))
	doc.check_permission(permission)
	return doc


@tool("hr")
def additional_salary_submit(additional_salary, confirm=False):
	doc = _entry(additional_salary, "submit")
	if doc.docstatus != 0:
		frappe.throw(_("{0} is not a draft.").format(doc.name))
	if not cint(confirm):
		return confirm_first("Submit this Additional Salary; it is paid with that payroll.", entry=_view(doc))
	doc.submit()
	return {"done": True, "entry": _view(doc)}


@tool("hr")
def arrears_set_reason(additional_salary, reason, confirm=False):
	doc = _entry(additional_salary, "write")
	if not _arrears.has_field():
		frappe.throw(_("This ERP has no Reason for Arrears field yet."))
	if not _arrears.is_arrears(doc.salary_component):
		frappe.throw(_("{0} is not arrears.").format(doc.name))
	if doc.docstatus == 2:
		frappe.throw(_("{0} is cancelled.").format(doc.name))
	before = doc.get(_arrears.FIELD) or None
	doc.set(_arrears.FIELD, reason)
	if not cint(confirm):
		return confirm_first("Save this reason.", entry=_view(doc), reason_now=before)
	doc.save()
	return {"done": True, "entry": _view(doc)}
