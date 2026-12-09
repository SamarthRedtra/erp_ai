"""Approvals waiting: manual LPOs, LPO price changes, new catalogue items, buying prices, quotations."""

import frappe
from frappe.utils import flt

from erp_ai.api._base import (
	TOOLSETS,
	cap,
	company_filter,
	doc_url,
	has_full_access,
	list_url,
	money,
	resolve_companies,
	tool,
	user_roles,
)

ALL_STAGES = ["Pending Accounts", "Pending CEO"]


def _my_stages(roles):
	stages = set()
	if has_full_access(roles):
		stages.add("Pending CEO")
	if roles & TOOLSETS["accounts"]:
		stages.add("Pending Accounts")
	return sorted(stages)


DOCTYPE_OF_KIND = {
	"Manual LPO": "Purchase Order",
	"LPO price change": "Purchase Order",
	"New catalogue item(s)": "Controlled Catalog Request",
	"Buying price": "Controlled Buying Price Request",
	"Quotation": "Quotation",
}


def _kind_list_url(kind, stages, companies):
	status_field = {
		"Manual LPO": "custom_lpo_approval_status",
		"LPO price change": "custom_po_price_status",
		"New catalogue item(s)": "status",
		"Buying price": "status",
		"Quotation": "custom_approval_status",
	}[kind]
	values = (
		["Pending Sales Manager Approval", "Pending Director Approval"] if kind == "Quotation" else stages
	)
	return list_url(
		DOCTYPE_OF_KIND[kind], {"company": company_filter(companies), status_field: ["in", values]}
	)


def pending_approvals_data(companies, stages, user=None):
	items = []
	for po in frappe.get_all(
		"Purchase Order",
		filters={
			"company": ["in", companies],
			"docstatus": ["<", 2],
			"custom_lpo_approval_status": ["in", stages],
		},
		fields=[
			"name",
			"supplier_name",
			"grand_total",
			"transaction_date",
			"custom_lpo_approval_status",
			"owner",
			"company",
		],
	):
		items.append(
			{
				"kind": "Manual LPO",
				"document": po.name,
				"stage": po.custom_lpo_approval_status,
				"what": po.supplier_name,
				"amount": money(po.grand_total),
				"date": str(po.transaction_date),
				"requested_by": po.owner,
				"company": po.company,
			}
		)
	for po in frappe.get_all(
		"Purchase Order",
		filters={
			"company": ["in", companies],
			"docstatus": ["<", 2],
			"custom_po_price_status": ["in", stages],
		},
		fields=[
			"name",
			"supplier_name",
			"grand_total",
			"transaction_date",
			"custom_po_price_status",
			"owner",
			"company",
		],
	):
		items.append(
			{
				"kind": "LPO price change",
				"document": po.name,
				"stage": po.custom_po_price_status,
				"what": po.supplier_name,
				"amount": money(po.grand_total),
				"date": str(po.transaction_date),
				"requested_by": po.owner,
				"company": po.company,
			}
		)
	for r in frappe.get_all(
		"Controlled Catalog Request",
		filters={"company": ["in", companies], "status": ["in", stages]},
		fields=["name", "status", "requested_by", "creation", "company", "request_origin"],
	):
		items.append(
			{
				"kind": "New catalogue item(s)",
				"document": r.name,
				"stage": r.status,
				"what": f"from {r.request_origin or 'Purchase'}",
				"amount": None,
				"date": str(r.creation.date()),
				"requested_by": r.requested_by,
				"company": r.company,
			}
		)
	for r in frappe.get_all(
		"Controlled Buying Price Request",
		filters={"company": ["in", companies], "status": ["in", stages]},
		fields=[
			"name",
			"status",
			"item_code",
			"supplier",
			"old_rate",
			"proposed_rate",
			"purchase_order",
			"requested_by",
			"creation",
			"company",
		],
	):
		change = f"{flt(r.old_rate):,.2f} -> {flt(r.proposed_rate):,.2f}"
		items.append(
			{
				"kind": "Buying price",
				"document": r.name,
				"stage": r.status,
				"what": f"{r.item_code} from {r.supplier}: {change}",
				"amount": None,
				"date": str(r.creation.date()),
				"requested_by": r.requested_by,
				"company": r.company,
				"purchase_order": r.purchase_order,
			}
		)
	q_filters = {
		"company": ["in", companies],
		"docstatus": 0,
		"custom_approval_status": ["in", ["Pending Sales Manager Approval", "Pending Director Approval"]],
	}
	for q in frappe.get_all(
		"Quotation",
		filters=q_filters,
		fields=[
			"name",
			"party_name",
			"customer_name",
			"grand_total",
			"transaction_date",
			"custom_approval_status",
			"custom_sales_manager_approver",
			"custom_director_approver",
			"owner",
			"company",
		],
	):
		approver = (
			q.custom_director_approver
			if q.custom_approval_status == "Pending Director Approval"
			else q.custom_sales_manager_approver
		)
		if user and approver != user:
			continue
		items.append(
			{
				"kind": "Quotation",
				"document": q.name,
				"stage": q.custom_approval_status,
				"what": q.customer_name or q.party_name,
				"amount": money(q.grand_total),
				"date": str(q.transaction_date),
				"requested_by": q.owner,
				"approver": approver,
				"company": q.company,
			}
		)

	summary = {}
	for i in items:
		s = summary.setdefault(i["kind"], {"count": 0, "amount": 0.0})
		s["count"] += 1
		s["amount"] += flt(i["amount"])
	for i in items:
		i["url"] = doc_url(DOCTYPE_OF_KIND[i["kind"]], i["document"])
		if i.get("purchase_order"):
			i["purchase_order_url"] = doc_url("Purchase Order", i["purchase_order"])
	items.sort(key=lambda i: i["date"])
	return {
		"stages": stages,
		"count": len(items),
		"summary": [
			{
				"kind": k,
				"count": v["count"],
				"amount": money(v["amount"]),
				"open_in_erp": _kind_list_url(k, stages, companies),
			}
			for k, v in summary.items()
		],
		"items": cap(items),
		"notes": ["Quotations are listed when they wait for you (or for anyone, when stage='all')."],
	}


@tool("purchase")
def pending_approvals(company=None, stage="mine"):
	"""Approvals waiting. stage: "mine" (default: what waits for my role), "Pending CEO", "Pending Accounts" or "all"."""
	roles = user_roles()
	user = None
	if stage == "mine":
		stages = _my_stages(roles)
		user = frappe.session.user
	elif stage == "all":
		stages = ALL_STAGES
	else:
		stages = [s for s in ALL_STAGES if s.lower() == str(stage).lower()] or ALL_STAGES
	return pending_approvals_data(resolve_companies(company), stages or ["__none__"], user)
