"""Shared plumbing for the connector endpoints.

Every endpoint is a POST-only whitelisted method wrapped by ``@tool``. Most only read; the few that change
something use the person's own ERP permissions, and those with a lasting effect need confirm=true:

* the caller must have the "AI Assistant User" role, plus a role from the endpoint's toolset;
* results are limited to the caller's companies (Company User Permissions) and projects
  (Project Tab Access and Project User Permissions);
* every call is written to "MCP Request Log" (user, tool, arguments, row count, duration);
* documents in results carry a ``url`` and summaries an ``open_in_erp`` link, so people can open
  them in the ERP straight from the chat.
"""

import functools
import json
import time
from urllib.parse import quote, urlencode

import frappe
from frappe import _
from frappe.utils import add_days, cint, date_diff, flt, getdate, today

AI_ROLE = "AI Assistant User"
FULL_ACCESS = {"System Manager", "CEO"}

# Toolset -> roles that unlock it (FULL_ACCESS unlocks everything).
TOOLSETS = {
	"core": set(),  # any AI Assistant User
	"site": {
		"Projects User",
		"Project Manager",
		"Projects Manager",
		"Site Engineer",
		"Quantity Surveyor",
		"Construction Manager",
		"Accounts Manager",
	},
	"labour": {"Projects Manager", "Project Manager", "Accounts Manager", "HR Manager"},
	"purchase": {"Purchase User", "Purchase Manager", "Stock Manager", "Accounts User", "Accounts Manager"},
	"accounts": {"Accounts User", "Accounts Manager"},
	"ceo": set(),  # FULL_ACCESS only
	"hr": {"HR Manager", "HR User", "CEO"},
	"raven": set(),  # any AI Assistant User, limited to the Raven channels they may read
	"ai_team": set(),  # FULL_ACCESS only: AI employees (DPR Assistant, ...): escalations, activity, controls
}
# Toolsets every AI Assistant User gets.
OPEN_TOOLSETS = {"core", "raven"}
# Toolsets that need another app on the site.
TOOLSET_APPS = {"raven": "raven", "ai_team": "raven"}
# Toolsets that full access does NOT unlock on its own: only their listed roles open them.
# HR data is for HR Manager, HR User and CEO only (not for a System Manager without one of those).
EXCLUSIVE_TOOLSETS = {"hr"}
HR_ROLES = TOOLSETS["hr"]
# Modules whose document types and reports count as HR data (HRMS and redtra_customisation).
HR_MODULES = {"HR", "Payroll", "rhr", "rpayroll"}
HR_SETUP_DOCTYPES = {"Employee", "Employee Group"}
# Who may see cost per individual employee (it reveals salary).
SALARY_ROLES = FULL_ACCESS | {"HR Manager", "Accounts Manager"}

MAX_ROWS = 500
MAX_DAYS = 731


class ToolDenied(frappe.PermissionError):
	pass


# ---------------------------------------------------------------- access


def user_roles(user=None):
	return set(frappe.get_roles(user or frappe.session.user))


def has_full_access(roles=None):
	return bool((roles or user_roles()) & FULL_ACCESS)


def allowed_toolsets(roles=None):
	roles = roles or user_roles()
	if AI_ROLE not in roles and frappe.session.user != "Administrator":
		return []
	full = has_full_access(roles)
	installed = set(frappe.get_installed_apps())
	return [
		name
		for name, needed in TOOLSETS.items()
		if TOOLSET_APPS.get(name, "frappe") in installed
		and (name in OPEN_TOOLSETS or roles & needed or (full and name not in EXCLUSIVE_TOOLSETS))
	]


def require(toolset):
	if toolset not in allowed_toolsets():
		if AI_ROLE not in user_roles():
			raise ToolDenied(_("Your ERP user does not have the {0} role.").format(AI_ROLE))
		raise ToolDenied(_("Your ERP roles do not include access to {0} reports.").format(toolset))


def can_see_hr(roles=None):
	return bool((roles or user_roles()) & HR_ROLES)


def is_hr_doctype(doctype):
	if doctype in HR_SETUP_DOCTYPES:
		return True
	module = frappe.get_cached_value("DocType", doctype, "module")
	return module in HR_MODULES


def can_see_salaries():
	return bool(user_roles() & SALARY_ROLES)


# ---------------------------------------------------------------- scope


def _user_permission_values(doctype):
	perms = frappe.permissions.get_user_permissions(frappe.session.user) or {}
	return [p.get("doc") for p in perms.get(doctype, []) if p.get("doc")]


def allowed_companies():
	all_companies = frappe.get_all("Company", pluck="name", order_by="name")
	restricted = _user_permission_values("Company")
	return [c for c in all_companies if c in restricted] if restricted else all_companies


def resolve_companies(company=None):
	"""Return the list of companies to query. Accepts a full name or a short hint like 'skada' / 'mrg'."""
	allowed = allowed_companies()
	if not company:
		return allowed
	if company in allowed:
		return [company]
	hint = company.lower().replace(".", "").replace(" ", "")
	matches = [c for c in allowed if hint in c.lower().replace(".", "").replace(" ", "")]
	if len(matches) == 1:
		return matches
	if frappe.db.exists("Company", company) or not matches:
		raise ToolDenied(
			_("Company {0} is not available to you. Available: {1}").format(company, ", ".join(allowed))
		)
	return matches


def project_scope():
	"""Projects the user may see, or None when unrestricted."""
	scope = None
	try:
		from construction_management.construction_management.doctype.project_tab_access.project_tab_access import (
			get_user_project_scope,
		)

		scope = get_user_project_scope()
	except ImportError:
		pass
	restricted = _user_permission_values("Project")
	if restricted:
		scope = sorted(set(restricted) if scope is None else set(scope) & set(restricted))
	return scope


def match_projects(project):
	"""Projects matching an ID (e.g. "1160"), project number, short name or part of the name."""
	project = str(project).strip()
	if frappe.db.exists("Project", project):
		return [project]
	like = f"%{project}%"
	return frappe.get_all(
		"Project",
		or_filters=[
			["custom_project_no", "=", project],
			["custom_project_short_name", "like", like],
			["project_name", "like", like],
		],
		pluck="name",
		limit=20,
	)


def resolve_projects(project=None):
	"""Return a list of project names to filter on, or None for "all projects the user may see".

	Accepts the project ID (e.g. "1160"), project number, short name or part of the project name.
	"""
	scope = project_scope()
	if not project:
		return scope
	found = match_projects(project)
	if scope is not None:
		found = [p for p in found if p in scope]
	if not found:
		frappe.throw(_("No project matching '{0}' that you can access.").format(project))
	return found


def project_labels(names):
	if not names:
		return {}
	rows = frappe.get_all(
		"Project",
		filters={"name": ["in", list(names)]},
		fields=["name", "project_name", "custom_project_short_name"],
	)
	return {r.name: (r.custom_project_short_name or r.project_name or r.name) for r in rows}


# ---------------------------------------------------------------- arguments


def date_range(from_date=None, to_date=None, default_days=0):
	"""Normalise a date range; default is today (or the last ``default_days`` days)."""
	to_d = getdate(to_date or today())
	from_d = getdate(from_date) if from_date else add_days(to_d, -default_days)
	if from_d > to_d:
		frappe.throw(_("from_date is after to_date."))
	if date_diff(to_d, from_d) > MAX_DAYS:
		frappe.throw(_("Date range is limited to {0} days.").format(MAX_DAYS))
	return from_d, to_d


def choice(value, options, default):
	value = (value or default).strip().lower()
	if value not in options:
		frappe.throw(_("Use one of: {0}").format(", ".join(options)))
	return value


def as_list(value):
	if value in (None, ""):
		return []
	if isinstance(value, str):
		try:
			parsed = json.loads(value)
			return parsed if isinstance(parsed, list) else [parsed]
		except ValueError:
			return [v.strip() for v in value.split(",") if v.strip()]
	return list(value)


def money(value):
	return flt(value, 2)


def confirm_first(will_do, **details):
	"""Answer of a tool that changes something and was called without confirm: nothing was changed."""
	return {
		"done": False,
		"will_do": will_do,
		**details,
		"next": "Nothing is changed yet. Show this to the user and call again with confirm=true only after a clear yes.",
	}


def cap(rows, limit=MAX_ROWS):
	"""Trim a list and say so, so Claude never presents a partial list as complete."""
	limit = min(cint(limit) or MAX_ROWS, MAX_ROWS)
	return {"rows": rows[:limit], "total_rows": len(rows), "truncated": len(rows) > limit}


# ------------------------------------------------------------------ links into the ERP


def erp_url():
	"""The ERP's public address, e.g. https://erp.mrggroup.ae (from the request or the site's host_name)."""
	return frappe.utils.get_url().rstrip("/")


def _slug(doctype):
	return quote(doctype.lower().replace(" ", "-"))


def doc_url(doctype, name):
	"""Link that opens one document in the ERP."""
	if not name:
		return None
	return f"{erp_url()}/app/{_slug(doctype)}/{quote(str(name), safe='')}"


def _query(filters):
	"""URL query string the ERP list and report views turn back into filters.

	Values may be plain (``status="Pending"``) or ``[operator, value]`` (``date=["between", [a, b]]``).
	"""
	params = []
	for field, value in (filters or {}).items():
		if value is None or value == "" or value == []:
			continue
		if isinstance(value, list | tuple):
			value = json.dumps(list(value), default=str, separators=(",", ":"))
		params.append((field, str(value)))
	return ("?" + urlencode(params)) if params else ""


def list_url(doctype, filters=None):
	"""Link that opens the ERP list of a document type with these filters applied."""
	return f"{erp_url()}/app/{_slug(doctype)}{_query(filters)}"


def report_url(report_name, filters=None):
	"""Link that opens an ERP report with these filters filled in."""
	return f"{erp_url()}/app/query-report/{quote(report_name)}{_query(filters)}"


def company_filter(companies):
	"""Company filter for a link: only needed when the result covers one of the user's companies."""
	return companies[0] if len(companies) == 1 else None


def between(from_d, to_d):
	return ["between", [str(from_d), str(to_d)]] if str(from_d) != str(to_d) else str(from_d)


# ------------------------------------------------------------------ grouping


def group_sum(rows, key, fields):
	"""Group dict rows by ``key(row)``, count them and sum ``fields``; sorted by group."""
	out = {}
	for r in rows:
		g = out.setdefault(key(r), {"count": 0, **{f: 0.0 for f in fields}})
		g["count"] += 1
		for f in fields:
			g[f] += flt(r.get(f))
	return [
		{"group": k, "count": g["count"], **{f: money(g[f]) for f in fields}}
		for k, g in sorted(out.items(), key=lambda kv: str(kv[0]))
	]


# ---------------------------------------------------------------- decorator


def _row_count(result):
	if isinstance(result, list):
		return len(result)
	if not isinstance(result, dict):
		return None
	for key in ("total_rows", "count"):
		if isinstance(result.get(key), int):
			return result[key]
	for key in ("rows", "groups", "items", "cheques", "dprs", "accounts", "matches"):
		value = result.get(key)
		if isinstance(value, list):
			return len(value)
		if isinstance(value, dict) and isinstance(value.get("total_rows"), int):
			return value["total_rows"]
	return None


def _write_log(tool_name, kwargs, status, rows, started, error=None):
	try:
		frappe.get_doc(
			{
				"doctype": "MCP Request Log",
				"user": frappe.session.user,
				"tool": tool_name,
				"status": status,
				"rows": rows,
				"duration_ms": int((time.monotonic() - started) * 1000),
				"arguments": json.dumps(kwargs, default=str)[:5000],
				"error": (error or "")[:1000] or None,
			}
		).db_insert()
	except Exception:
		frappe.log_error(title="erp_ai: could not write MCP Request Log")


def tool(toolset):
	"""Register a connector endpoint: POST-only, role-gated, audited."""

	def decorator(fn):
		@functools.wraps(fn)
		def wrapper(*args, **kwargs):
			started = time.monotonic()
			name = fn.__name__
			try:
				require(toolset)
				result = fn(*args, **kwargs)
			except Exception as e:
				status = "Denied" if isinstance(e, frappe.PermissionError) else "Error"
				frappe.db.rollback()
				_write_log(name, kwargs, status, None, started, str(e))
				frappe.db.commit()  # nosemgrep: keep the audit row although the request fails
				raise
			_write_log(name, kwargs, "OK", _row_count(result), started)
			return result

		wrapper.erp_ai_toolset = toolset
		return frappe.whitelist(methods=["POST"])(wrapper)

	return decorator
