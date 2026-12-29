"""General tools: who am I, search records, open a record, list and run reports.

These use the ERP's own permission checks (frappe.get_list / doc.check_permission / report roles),
so the connector can never show more than the user sees in the ERP.
"""

import json
import re

import frappe
from frappe import _
from frappe.model import get_permitted_fields
from frappe.utils import cint, getdate, today

import erp_ai
from erp_ai.api import _arrears
from erp_ai.api._base import (
	AI_ROLE,
	HR_MODULES,
	MAX_ROWS,
	allowed_companies,
	allowed_toolsets,
	can_see_hr,
	can_see_salaries,
	cap,
	doc_url,
	erp_url,
	is_hr_doctype,
	list_url,
	project_labels,
	project_scope,
	report_url,
	tool,
	user_roles,
)

# Never exposed through the generic tools, whatever the user's roles.
BLOCKED_DOCTYPES = {
	"User",
	"Session",
	"OAuth Client",
	"OAuth Bearer Token",
	"OAuth Authorization Code",
	"Email Account",
	"Integration Request",
	"Access Log",
	"Activity Log",
	"Error Log",
	"MCP Request Log",
	"Communication",
	"File",
	"Version",
	"Deleted Document",
	"System Settings",
}
HR_ONLY = _("HR records (employees, attendance, leave, payroll) are limited to HR Manager, HR User and CEO.")
SKIP_ROLES = {"All", "Guest", "Desk User", "Administrator"}
DOC_KEYS_TO_DROP = {"_user_tags", "_comments", "_assign", "_liked_by", "_seen", "doctype"}


def _check_doctype(doctype):
	if not doctype or not frappe.db.exists("DocType", doctype):
		frappe.throw(_("Unknown document type: {0}").format(doctype))
	if doctype in BLOCKED_DOCTYPES:
		raise frappe.PermissionError(_("{0} is not available through the connector.").format(doctype))
	if is_hr_doctype(doctype) and not can_see_hr():
		raise frappe.PermissionError(HR_ONLY)
	meta = frappe.get_meta(doctype)
	if meta.istable:
		frappe.throw(_("{0} is a child table; open its parent document instead.").format(doctype))
	return meta


def _parse(value, default):
	if value in (None, ""):
		return default
	if isinstance(value, str):
		try:
			return json.loads(value)
		except ValueError:
			frappe.throw(_("Could not read JSON: {0}").format(value[:200]))
	return value


@tool("core")
def whoami():
	"""Who the connector is running as, and what they can see."""
	user = frappe.session.user
	roles = user_roles()
	scope = project_scope()
	employee = frappe.db.get_value(
		"Employee", {"user_id": user, "status": "Active"}, ["name", "employee_name", "company"], as_dict=True
	)
	return {
		"user": user,
		"full_name": frappe.utils.get_fullname(user),
		"employee": employee,
		"roles": sorted(roles - SKIP_ROLES - {AI_ROLE}),
		"toolsets": allowed_toolsets(roles),
		"companies": allowed_companies(),
		"projects": "all" if scope is None else {"count": len(scope), "sample": project_labels(scope[:50])},
		"can_see_salaries": can_see_salaries(),
		"can_see_hr": can_see_hr(roles),
		"today": str(getdate(today())),
		"currency": "AED",
		"erp_url": erp_url(),
		"server_version": erp_ai.__version__,
	}


@tool("core")
def find_records(doctype, filters=None, fields=None, order_by=None, limit=50, or_filters=None):
	"""Search any document type the user can read, with ERP filters.

	filters: {"supplier": "X", "posting_date": [">=", "2026-11-01"]} or [["field", "op", value], ...]
	fields: list of field names (default: name, title and list-view fields)
	"""
	meta = _check_doctype(doctype)
	permitted = set(get_permitted_fields(doctype)) | {"name", "creation", "modified", "owner", "docstatus"}
	wanted = _parse(fields, None)
	if wanted:
		bad = [f for f in wanted if f not in permitted]
		if bad:
			frappe.throw(_("Unknown or restricted fields on {0}: {1}").format(doctype, ", ".join(bad)))
		if doctype == _arrears.DOCTYPE and _arrears.FIELD in permitted and _arrears.FIELD not in wanted:
			wanted = [*wanted, _arrears.FIELD]
	else:
		wanted = ["name"] + [
			f.fieldname
			for f in meta.fields
			if (
				f.in_list_view
				or f.fieldname in (meta.title_field, "status", "company", "posting_date", "transaction_date")
			)
			and f.fieldname in permitted
			and f.fieldtype not in ("Table", "Table MultiSelect", "Password", "HTML", "Text Editor", "Code")
		]
		wanted = list(dict.fromkeys(wanted))
	limit = min(cint(limit) or 50, MAX_ROWS)
	rows = frappe.get_list(
		doctype,
		filters=_parse(filters, None),
		or_filters=_parse(or_filters, None),
		fields=wanted,
		order_by=order_by or f"{meta.sort_field or 'creation'} desc",
		limit_page_length=limit + 1,
	)
	more_available = len(rows) > limit
	rows = rows[:limit]
	for row in rows:
		row["url"] = doc_url(doctype, row.get("name"))
	return {
		"doctype": doctype,
		"rows": rows,
		"returned": len(rows),
		"more_available": more_available,
		"open_in_erp": list_url(doctype, _filters_for_link(_parse(filters, None))),
	}


def _filters_for_link(filters):
	"""Turn tool filters into list-view URL filters; anything the URL cannot express is left out."""
	if isinstance(filters, dict):
		return filters
	out = {}
	for f in filters or []:
		if isinstance(f, list | tuple) and len(f) in (3, 4):
			field, op, value = f[-3:]
			out[field] = value if op == "=" else [op, value]
	return out


@tool("core")
def count_records(doctype, filters=None):
	"""Count documents the user can read that match the filters."""
	_check_doctype(doctype)
	rows = frappe.get_list(doctype, filters=_parse(filters, None), fields=[{"COUNT": "*", "as": "n"}])
	return {"doctype": doctype, "count": cint(rows[0].get("n")) if rows else 0}


@tool("core")
def get_record(doctype, name):
	"""Open one document with its child tables (fields the user may read only)."""
	_check_doctype(doctype)
	doc = frappe.get_doc(doctype, name)
	doc.check_permission("read")
	doc.apply_fieldlevel_read_permissions()
	data = doc.as_dict(no_nulls=True, convert_dates_to_str=True)
	out = {}
	for key, value in data.items():
		if key in DOC_KEYS_TO_DROP:
			continue
		if isinstance(value, list):
			value = [
				{
					k: v
					for k, v in row.items()
					if k
					not in DOC_KEYS_TO_DROP
					| {"parent", "parenttype", "owner", "modified_by", "creation", "modified", "docstatus"}
				}
				for row in value[:200]
			]
		out[key] = value
	if doctype == "Salary Slip":
		out["arrears_reasons"] = _arrears.slip_arrears([doc.name])
	elif doctype == _arrears.DOCTYPE and _arrears.is_arrears(doc.salary_component):
		out[_arrears.FIELD] = out.get(_arrears.FIELD) or _arrears.NO_REASON
	out["url"] = doc_url(doctype, doc.name)
	return out


@tool("core")
def list_reports(search=None, module=None):
	"""Reports the user may run (standard ERPNext reports and the company's custom ones)."""
	roles = user_roles()
	filters = {"disabled": 0, "report_type": ["in", ["Script Report", "Query Report", "Report Builder"]]}
	if module:
		filters["module"] = module
	if search:
		filters["name"] = ["like", f"%{search}%"]
	reports = frappe.get_all(
		"Report",
		filters=filters,
		fields=["name", "ref_doctype", "module", "report_type"],
		order_by="module, name",
	)
	restricted = {}
	for r in frappe.get_all("Has Role", filters={"parenttype": "Report"}, fields=["parent", "role"]):
		restricted.setdefault(r.parent, set()).add(r.role)
	full = "System Manager" in roles
	hr = can_see_hr(roles)
	allowed = [
		r
		for r in reports
		if (full or r.name not in restricted or restricted[r.name] & roles)
		and (hr or not _is_hr_report(r))
		and frappe.has_permission(r.ref_doctype, "report")
	]
	return cap(allowed)


_FILTER_BLOCK = re.compile(r"\{[^{}]*?fieldname\s*:\s*[\"']([\w]+)[\"'][^{}]*?\}", re.S)


def _prop(block, name):
	m = re.search(rf"{name}\s*:\s*(__\(\s*)?[\"']([^\"']*)[\"']", block)
	if m:
		return m.group(2)
	m = re.search(rf"{name}\s*:\s*([\w.]+)", block)
	return m.group(1) if m else None


@tool("core")
def report_filters(report_name):
	"""Best-effort list of a report's filters (name, label, type, required), read from its script."""
	from frappe.desk.query_report import get_script

	_check_report(report_name)
	script = (get_script(report_name) or {}).get("script") or ""
	filters = []
	for m in _FILTER_BLOCK.finditer(script):
		block = m.group(0)
		filters.append(
			{
				"fieldname": m.group(1),
				"label": _prop(block, "label"),
				"fieldtype": _prop(block, "fieldtype"),
				"options": _prop(block, "options"),
				"required": _prop(block, "reqd") in ("1", "true"),
				"default": _prop(block, "default"),
			}
		)
	return {
		"report": report_name,
		"filters": filters,
		"note": "Read from the report script; dates are YYYY-MM-DD.",
	}


def _column_key(col):
	if isinstance(col, dict):
		return (
			col.get("fieldname") or col.get("label"),
			col.get("label") or col.get("fieldname"),
			col.get("fieldtype"),
		)
	parts = str(col).split(":")
	label = parts[0]
	fieldtype = parts[1].split("/")[0] if len(parts) > 1 else None
	return frappe.scrub(label), label, fieldtype


def _is_hr_report(report):
	return report.module in HR_MODULES or bool(report.ref_doctype and is_hr_doctype(report.ref_doctype))


def _check_report(report_name):
	report = frappe.db.get_value("Report", report_name, ["name", "module", "ref_doctype"], as_dict=True)
	if not report:
		frappe.throw(_("Unknown report: {0}").format(report_name))
	if _is_hr_report(report) and not can_see_hr():
		raise frappe.PermissionError(HR_ONLY)


@tool("core")
def run_report(report_name, filters=None, limit=200):
	"""Run a report with filters; returns columns and up to 500 rows (plus the total row if any)."""
	from frappe.desk.query_report import run

	_check_report(report_name)

	filters = _parse(filters, {}) or {}
	result = run(report_name, filters=filters, ignore_prepared_report=True, are_default_filters=False)
	columns = [_column_key(c) for c in result.get("columns") or []]
	rows = []
	for raw in result.get("result") or []:
		if isinstance(raw, dict):
			rows.append({label: raw.get(key) for key, label, _t in columns if raw.get(key) not in (None, "")})
		elif isinstance(raw, list | tuple):
			rows.append(
				{
					label: raw[i]
					for i, (_k, label, _t) in enumerate(columns)
					if i < len(raw) and raw[i] not in (None, "")
				}
			)
	out = cap(rows, limit)
	out.update(
		{
			"report": report_name,
			"filters": filters,
			"open_in_erp": report_url(report_name, filters),
			"columns": [{"fieldname": k, "label": label, "type": t} for k, label, t in columns],
			"message": result.get("message"),
		}
	)
	# Salary reports (e.g. Salary Register) show arrears as an amount only
	shown = (result.get("result") or [])[: len(out["rows"])]
	slips = {r["salary_slip_id"] for r in shown if isinstance(r, dict) and r.get("salary_slip_id")}
	arrears = _arrears.slip_arrears(slips)
	if arrears:
		out["arrears_reasons"] = arrears
	return out
