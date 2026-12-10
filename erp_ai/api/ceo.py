"""CEO tools: the daily brief."""

import frappe
from frappe.utils import add_days, flt, getdate, today

from erp_ai.api import accounts, approvals, hr, raven, site
from erp_ai.api._base import (
	allowed_toolsets,
	can_see_hr,
	company_filter,
	doc_url,
	list_url,
	money,
	resolve_companies,
	resolve_projects,
	tool,
)


def _section(fn, *args, **kwargs):
	try:
		return fn(*args, **kwargs)
	except Exception as e:
		frappe.log_error(title="erp_ai daily_brief section failed")
		return {"error": str(e)[:300]}


def _payments(companies, day):
	rows = frappe.get_all(
		"Payment Entry",
		filters={
			"docstatus": 1,
			"company": ["in", companies],
			"posting_date": day,
			"payment_type": ["in", ["Pay", "Receive"]],
		},
		fields=["name", "payment_type", "party_name", "party", "paid_amount", "base_paid_amount", "company"],
		order_by="base_paid_amount desc",
	)
	out = {}
	for kind in ("Pay", "Receive"):
		subset = [r for r in rows if r.payment_type == kind]
		out["paid" if kind == "Pay" else "received"] = {
			"count": len(subset),
			"amount": money(sum(flt(r.base_paid_amount) for r in subset)),
			"largest": [
				{
					"document": r.name,
					"party": r.party_name or r.party,
					"amount": money(r.base_paid_amount),
					"url": doc_url("Payment Entry", r.name),
				}
				for r in subset[:5]
			],
			"open_in_erp": list_url(
				"Payment Entry",
				{
					"company": company_filter(companies),
					"docstatus": 1,
					"posting_date": str(day),
					"payment_type": kind,
				},
			),
		}
	return out


def _top(groups, field, n=8):
	"""Biggest groups first."""
	if isinstance(groups, dict):
		groups = groups.get("rows", [])
	return sorted(groups, key=lambda g: -(g.get(field) or 0))[:n]


@tool("ceo")
def daily_brief(date=None, company=None):
	"""One-call morning summary for a day (default yesterday): site work, labour, materials, money in/out, cheques, approvals, bank, and HR (attendance, expiring documents) for CEO / HR roles."""
	day = getdate(date or add_days(today(), -1))
	companies = resolve_companies(company)
	projects = resolve_projects(None)

	dpr = _section(site.dpr_summary_data, day, day, companies, projects, "project", None, "work_date", 0)
	people = _section(site.manpower_data, day, day, companies, projects, "project")
	materials = _section(site.material_data, day, day, companies, projects, None, "project")
	labour = _section(site.labour_data, day, day, companies, projects, "project")
	next_week = _section(
		accounts.cheques_due_data, add_days(day, 1), add_days(day, 7), companies, "Pay", True
	)
	to_sign = _section(accounts.cheques_to_sign_data, companies, None)
	waiting = _section(approvals.pending_approvals_data, companies, ["Pending CEO"], frappe.session.user)
	bank = _section(accounts.bank_balances_data, companies, day)

	out = {
		"date": str(day),
		"companies": companies,
		"site_work": {
			"dprs": dpr.get("totals", dpr),
			"by_project": _top(dpr.get("groups", []), "total_cost"),
			"open_in_erp": dpr.get("open_in_erp"),
		},
		"manpower": {
			"totals": people.get("totals", people),
			"by_project": _top(people.get("groups", []), "worker_days"),
			"open_in_erp": people.get("open_in_erp"),
		},
		"materials_issued": {
			"totals": materials.get("totals", materials),
			"by_project": _top(materials.get("groups", []), "value"),
			"open_in_erp": materials.get("open_in_erp"),
		},
		"labour_cost": {
			"totals": labour.get("totals", labour),
			"by_project": _top(labour.get("groups", []), "labour_cost"),
			"open_in_erp": labour.get("open_in_erp"),
		},
		"payments": _section(_payments, companies, day),
		"cheques_next_7_days": {k: next_week.get(k) for k in ("due", "overdue", "by_bank", "open_in_erp")}
		if "error" not in next_week
		else next_week,
		"cheques_to_sign": {
			k: to_sign.get(k)
			for k in ("count", "amount", "by_signatory", "untracked_open_cheques", "open_in_erp")
		}
		if "error" not in to_sign
		else to_sign,
		"waiting_for_ceo": {k: waiting.get(k) for k in ("count", "summary")}  # summary has links
		if "error" not in waiting
		else waiting,
		"bank": {k: bank.get(k) for k in ("total_by_company", "accounts")} if "error" not in bank else bank,
	}
	if "raven" in allowed_toolsets():
		chat = _section(raven.issues_data, None, company, 3, 5)
		out["project_chat_last_3_days"] = (
			{
				"summary": chat.get("summary"),
				"top_projects": [
					{k: p[k] for k in ("project", "flagged", "waiting_on_someone", "channel_url")}
					for p in chat.get("projects", [])
				],
				"quiet_projects": len(chat.get("quiet_projects") or []),
				"note": "Use project_issues or project_update for the messages.",
			}
			if "error" not in chat
			else chat
		)
	if can_see_hr():  # HR figures only for HR Manager, HR User and CEO
		attendance = _section(hr.attendance_data, day, day, companies)
		expiry = _section(hr.expiry_data, companies, 30, None, True, 0)
		out["hr"] = {
			"attendance": {k: attendance.get(k) for k in ("totals", "open_in_erp")}
			if "error" not in attendance
			else attendance,
			"not_marked": (attendance.get("unmarked") or {}).get("count"),
			"documents_expired_or_due_in_30_days": expiry.get("summary", expiry),
		}
	return out
