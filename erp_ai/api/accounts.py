"""Accounts tools: cheques due, cheques to sign, cheque lookup, payables forecast, bank balances."""

import re
from collections import defaultdict

import frappe
from frappe import _
from frappe.utils import add_days, cint, date_diff, flt, getdate, today

from erp_ai.api._base import (
	MAX_DAYS,
	TOOLSETS,
	between,
	cap,
	company_filter,
	doc_url,
	has_full_access,
	list_url,
	money,
	resolve_companies,
	resolve_projects,
	tool,
	user_roles,
)

PDC_FIELDS = [
	"name",
	"company",
	"status",
	"payment_type",
	"party_type",
	"party",
	"party_name",
	"reference_no",
	"reference_date",
	"amount",
	"bank_account",
	"payment_entry",
	"project",
	"invoice_reference_numbers",
	"custom_signatory",
	"custom_signing_status",
]


def _future_range(from_date, to_date, default_days=30):
	from_d = getdate(from_date or today())
	to_d = getdate(to_date) if to_date else add_days(from_d, default_days)
	if from_d > to_d:
		frappe.throw(_("from_date is after to_date."))
	if date_diff(to_d, from_d) > MAX_DAYS:
		frappe.throw(_("Date range is limited to {0} days.").format(MAX_DAYS))
	return from_d, to_d


def open_pdcs(companies, payment_type, up_to, extra_filters=None):
	"""Submitted PDCs not yet paid: Pending, or Converted to a Payment Entry that is not submitted."""
	filters = {
		"docstatus": 1,
		"company": ["in", companies],
		"payment_type": payment_type,
		"status": ["in", ["Pending", "Converted"]],
		"reference_date": ["<=", up_to],
		**(extra_filters or {}),
	}
	pdcs = frappe.get_all(
		"Post Dated Cheques", filters=filters, fields=PDC_FIELDS, order_by="reference_date, name"
	)
	converted = [p.payment_entry for p in pdcs if p.status == "Converted" and p.payment_entry]
	submitted = (
		set(
			frappe.get_all("Payment Entry", filters={"name": ["in", converted], "docstatus": 1}, pluck="name")
		)
		if converted
		else set()
	)
	return [p for p in pdcs if p.status == "Pending" or p.payment_entry not in submitted]


def date_looks_wrong(d, today_d):
	"""Cheque dates typed with a wrong year (e.g. 0026) or more than 3 years away."""
	d = getdate(d)
	return d.year < today_d.year - 3 or d.year > today_d.year + 3


def _pdc_row(p, today_d):
	wrong = date_looks_wrong(p.reference_date, today_d)
	return {
		"pdc": p.name,
		"cheque_no": p.reference_no,
		"cheque_date": str(p.reference_date),
		"overdue_days": None if wrong else max(date_diff(today_d, p.reference_date), 0),
		"date_looks_wrong": wrong,
		"party": (p.party_name or p.party or "").strip(),
		"amount": money(p.amount),
		"bank_account": p.bank_account,
		"company": p.company,
		"invoices": p.invoice_reference_numbers,
		"project": p.project,
		"signing_status": p.custom_signing_status or "(not tracked)",
		"signatory": p.custom_signatory,
		"url": doc_url("Post Dated Cheques", p.name),
	}


def cheques_due_data(
	from_d, to_d, companies, payment_type="Pay", include_overdue=True, projects=None, party=None, limit=100
):
	today_d = getdate(today())
	extra = {}
	if projects is not None:
		extra["project"] = ["in", projects or ["__none__"]]
	pdcs = open_pdcs(companies, payment_type, to_d, extra)
	if party:
		needle = party.lower()
		pdcs = [p for p in pdcs if needle in (p.party_name or p.party or "").lower()]
	to_check = [p for p in pdcs if date_looks_wrong(p.reference_date, today_d)]
	pdcs = [p for p in pdcs if p not in to_check]
	due = [p for p in pdcs if getdate(p.reference_date) >= from_d]
	# Overdue = cheque date already passed and before the requested range, still not paid.
	cutoff = min(from_d, today_d)
	overdue = [p for p in pdcs if getdate(p.reference_date) < cutoff] if include_overdue else []

	by_bank, by_week = defaultdict(lambda: [0, 0.0]), defaultdict(lambda: [0, 0.0])
	for p in due:
		by_bank[p.bank_account][0] += 1
		by_bank[p.bank_account][1] += flt(p.amount)
		d = getdate(p.reference_date)
		week = add_days(d, -d.weekday())
		by_week[str(week)][0] += 1
		by_week[str(week)][1] += flt(p.amount)
	return {
		"payment_type": payment_type,
		"from_date": str(from_d),
		"to_date": str(to_d),
		"due": {"count": len(due), "amount": money(sum(flt(p.amount) for p in due))},
		"overdue": {
			"count": len(overdue),
			"amount": money(sum(flt(p.amount) for p in overdue)),
			"note": "Cheque date has passed but the cheque is not converted/paid in the ERP.",
		},
		"by_week_starting": [
			{"week": k, "count": v[0], "amount": money(v[1])} for k, v in sorted(by_week.items())
		],
		"by_bank": [
			{"bank_account": k, "count": v[0], "amount": money(v[1])}
			for k, v in sorted(by_bank.items(), key=lambda kv: -kv[1][1])
		],
		"cheques": cap([_pdc_row(p, today_d) for p in overdue + due], limit),
		"dates_to_check": [_pdc_row(p, today_d) for p in to_check],
		"open_in_erp": list_url(
			"Post Dated Cheques",
			{
				"company": company_filter(companies),
				"payment_type": payment_type,
				"docstatus": 1,
				"status": "Pending",
				"reference_date": ["<=", str(to_d)] if include_overdue else between(from_d, to_d),
			},
		),
	}


@tool("accounts")
def cheques_due(
	from_date=None,
	to_date=None,
	company=None,
	payment_type="Pay",
	include_overdue=1,
	project=None,
	party=None,
	limit=100,
):
	"""Post-dated cheques falling due in a date range (default: next 30 days), plus overdue ones not yet paid."""
	from_d, to_d = _future_range(from_date, to_date)
	payment_type = "Receive" if str(payment_type).lower().startswith("rec") else "Pay"
	return cheques_due_data(
		from_d,
		to_d,
		resolve_companies(company),
		payment_type,
		bool(int(include_overdue or 0)),
		resolve_projects(project) if project else None,
		party,
		limit,
	)


def cheques_to_sign_data(companies, signatory=None, limit=100, include_unassigned=False, show_untracked=True):
	"""Pay cheques with Signing Status "To Sign".

	signatory: only that person's cheques (None = everyone's). include_unassigned: also cheques with no
	signatory chosen yet, which is what the CEO needs to see when asking "what do I have to sign?".
	show_untracked: also count open cheques that predate signing tracking (company-wide totals, so
	only for accounts users and the CEO).
	"""
	filters = {
		"docstatus": 1,
		"company": ["in", companies],
		"payment_type": "Pay",
		"status": ["!=", "Cancelled"],
		"custom_signing_status": "To Sign",
	}
	or_filters = None
	if signatory and include_unassigned:
		or_filters = [["custom_signatory", "=", signatory], ["custom_signatory", "is", "not set"]]
	elif signatory:
		filters["custom_signatory"] = signatory
	rows = frappe.get_all(
		"Post Dated Cheques",
		filters=filters,
		or_filters=or_filters,
		fields=PDC_FIELDS,
		order_by="reference_date, name",
	)
	today_d = getdate(today())
	by_signatory = defaultdict(lambda: [0, 0.0])
	for p in rows:
		key = p.custom_signatory or "(no signatory set)"
		by_signatory[key][0] += 1
		by_signatory[key][1] += flt(p.amount)

	untracked = show_untracked and frappe.get_all(
		"Post Dated Cheques",
		filters={
			"docstatus": 1,
			"company": ["in", companies],
			"payment_type": "Pay",
			"status": "Pending",
			"custom_signing_status": ["is", "not set"],
		},
		fields=[{"COUNT": "*", "as": "n"}, {"SUM": "amount", "as": "amount"}],
	)
	untracked = untracked[0] if untracked else {}
	untracked_section = (
		{
			"count": cint(untracked.get("n")),
			"amount": money(untracked.get("amount")),
			"open_in_erp": list_url(
				"Post Dated Cheques",
				{
					"company": company_filter(companies),
					"payment_type": "Pay",
					"docstatus": 1,
					"status": "Pending",
					"custom_signing_status": ["is", "not set"],
				},
			),
		}
		if show_untracked
		else None
	)

	notes = ["Pay cheques whose Signing Status is 'To Sign'. New Pay cheques get 'To Sign' automatically."]
	if include_unassigned:
		notes.append("Includes cheques where no signatory has been chosen yet; they may be waiting for you.")
	if untracked.get("n"):
		notes.append(
			"untracked_open_cheques are pending Pay cheques entered before signing was tracked (blank Signing "
			"Status), so they are not counted as waiting for signature. Most were probably signed already; "
			"accounts can set their Signing Status to track them."
		)
	link_filters = {
		"company": company_filter(companies),
		"payment_type": "Pay",
		"docstatus": 1,
		"custom_signing_status": "To Sign",
		"custom_signatory": signatory if signatory and not include_unassigned else None,
	}
	return {
		"count": len(rows),
		"amount": money(sum(flt(p.amount) for p in rows)),
		"by_signatory": [
			{
				"signatory": k,
				"name": frappe.utils.get_fullname(k) if "@" in k else k,
				"count": v[0],
				"amount": money(v[1]),
			}
			for k, v in sorted(by_signatory.items(), key=lambda kv: -kv[1][1])
		],
		"cheques": cap([_pdc_row(p, today_d) for p in rows], limit),
		"untracked_open_cheques": untracked_section,
		"open_in_erp": list_url("Post Dated Cheques", link_filters),
		"notes": notes,
	}


@tool("core")
def cheques_to_sign(company=None, signatory="me", limit=100):
	"""Cheques waiting for signature. signatory: "me" (default), a user email, or "all" (accounts and CEO only).

	For the CEO and System Managers, "me" also includes cheques with no signatory chosen yet.
	"""
	roles = user_roles()
	full = has_full_access(roles)
	accounts_view = full or bool(roles & TOOLSETS["accounts"])
	who = (signatory or "me").strip()
	if who == "me":
		who = frappe.session.user
	elif who.lower() == "all":
		who = None
	if not accounts_view and who != frappe.session.user:
		raise frappe.PermissionError(_("You can only see cheques where you are the signatory."))
	include_unassigned = full and who == frappe.session.user
	return cheques_to_sign_data(resolve_companies(company), who, limit, include_unassigned, accounts_view)


@tool("accounts")
def cheque_lookup(cheque_no):
	"""Everything about one cheque number: the PDC, its payment entry, invoices and projects."""
	from redtra_customisation.redtra_customisation.page.cheque_lookup.cheque_lookup import get_cheque_details

	return get_cheque_details(cheque_no)


# ------------------------------------------------------------------ bank


def bank_accounts(companies):
	return frappe.get_all(
		"Account",
		filters={"account_type": "Bank", "is_group": 0, "company": ["in", companies], "disabled": 0},
		fields=["name", "company", "account_currency"],
		order_by="company, name",
	)


def bank_balances_data(companies, as_of):
	accounts = bank_accounts(companies)
	if not accounts:
		return {"as_of": str(as_of), "accounts": [], "total": 0}
	names = [a.name for a in accounts]
	balances = dict(
		frappe.db.sql(
			"""select account, sum(debit_in_account_currency - credit_in_account_currency)
			from `tabGL Entry`
			where account in %(accounts)s and is_cancelled = 0 and posting_date <= %(as_of)s
			group by account""",
			{"accounts": names, "as_of": as_of},
		)
	)
	cleared = {}
	for doctype, field in (("Payment Entry", "paid_from"), ("Payment Entry", "paid_to")):
		for acc, last in frappe.db.sql(
			f"""select {field}, max(clearance_date) from `tab{doctype}`
			where docstatus = 1 and {field} in %(accounts)s and clearance_date is not null group by {field}""",
			{"accounts": names},
		):
			cleared[acc] = max(filter(None, [cleared.get(acc), last]))
	rows = [
		{
			"account": a.name,
			"company": a.company,
			"currency": a.account_currency,
			"balance": money(balances.get(a.name)),
			"last_reconciled_on": str(cleared[a.name]) if cleared.get(a.name) else None,
		}
		for a in accounts
		if flt(balances.get(a.name)) or cleared.get(a.name)
	]
	return {
		"as_of": str(as_of),
		"accounts": rows,
		"total_by_company": {
			c: money(sum(r["balance"] for r in rows if r["company"] == c)) for c in companies
		},
		"notes": [
			"Book balance from the general ledger. last_reconciled_on is the latest clearance date set in the ERP (blank = not reconciled in the ERP)."
		],
	}


@tool("accounts")
def bank_balances(company=None, as_of=None):
	"""Book balance of each bank account (general ledger) and when it was last reconciled in the ERP."""
	return bank_balances_data(resolve_companies(company), getdate(as_of or today()))


# ------------------------------------------------------------------ payables


def _ledger_credits(company, banks, after, up_to):
	"""Bank credits (money out) by Journal / Payment Entry posted after the reconciled date."""
	net, posted = defaultdict(float), {}
	for g in frappe.get_all(
		"GL Entry",
		filters={
			"company": company,
			"account": ["in", banks],
			"is_cancelled": 0,
			"posting_date": ["between", [add_days(after, 1), up_to]],
			"voucher_type": ["in", ["Journal Entry", "Payment Entry"]],
		},
		fields=[
			"voucher_type",
			"voucher_no",
			"account",
			"debit_in_account_currency",
			"credit_in_account_currency",
			"posting_date",
		],
	):
		key = (g.voucher_type, g.voucher_no, g.account)
		net[key] += flt(g.credit_in_account_currency) - flt(g.debit_in_account_currency)
		posted[key] = g.posting_date
	credits = {k: v for k, v in net.items() if v > 0.005}

	pe_names = sorted({k[1] for k in credits if k[0] == "Payment Entry"})
	je_names = sorted({k[1] for k in credits if k[0] == "Journal Entry"})
	pes = {
		p.name: p
		for p in frappe.get_all(
			"Payment Entry",
			filters={"name": ["in", pe_names or [""]]},
			fields=[
				"name",
				"payment_type",
				"party_type",
				"party",
				"party_name",
				"reference_no",
				"reference_date",
			],
		)
	}
	jes = {
		j.name: j
		for j in frappe.get_all(
			"Journal Entry",
			filters={"name": ["in", je_names or [""]]},
			fields=["name", "cheque_no", "cheque_date", "user_remark"],
		)
	}
	je_lines = defaultdict(list)
	for line in frappe.get_all(
		"Journal Entry Account",
		filters={"parenttype": "Journal Entry", "parent": ["in", je_names or [""]]},
		fields=["parent", "account", "party_type", "party", "debit_in_account_currency"],
	):
		je_lines[line.parent].append(line)

	items = []
	for (vt, vn, acc), amount in credits.items():
		if vt == "Payment Entry":
			p = pes[vn]
			if p.payment_type == "Internal Transfer":
				continue
			party, cheque_no, cheque_date = (
				(p.party_name or p.party or "").strip(),
				p.reference_no,
				p.reference_date,
			)
		else:
			j = jes[vn]
			others = [a for a in je_lines[vn] if a.account != acc and flt(a.debit_in_account_currency) > 0]
			parties = sorted({a.party for a in others if a.party})
			if not parties and any(a.account in banks for a in others):
				continue  # transfer between own bank accounts
			party = ", ".join(parties) or ", ".join(sorted({a.account for a in others}))
			cheque_no, cheque_date = j.cheque_no, j.cheque_date
		items.append(
			{
				"type": "Issued, not yet cleared",
				"document": vn,
				"source": vt,
				"date": str(posted[(vt, vn, acc)]),
				"party": party,
				"cheque_no": cheque_no,
				"cheque_date": str(cheque_date) if cheque_date else None,
				"bank_account": acc,
				"amount": money(amount),
			}
		)
	return items


def _returned_cheques(company, up_to):
	"""Cheque numbers mentioned with 'return' in recent journal entries (bounced cheque charges)."""
	found = {}
	for j in frappe.get_all(
		"Journal Entry",
		filters={
			"company": company,
			"docstatus": 1,
			"posting_date": ["between", [add_days(up_to, -365), up_to]],
		},
		or_filters=[["cheque_no", "like", "%return%"], ["user_remark", "like", "%return%"]],
		fields=["name", "posting_date", "cheque_no", "user_remark"],
	):
		for number in re.findall(r"\d{4,}", f"{j.cheque_no or ''} {j.user_remark or ''}"):
			found.setdefault(number.lstrip("0"), (j.name, str(j.posting_date)))
	return found


def payables_data(companies, to_d, reconciled_till, limit=100):
	today_d = getdate(today())
	items, returned = [], []
	for company in companies:
		banks = [b.name for b in bank_accounts([company])]
		if banks:
			items += [
				dict(i, company=company)
				for i in _ledger_credits(company, banks, reconciled_till, min(to_d, today_d))
			]
		returns = _returned_cheques(company, today_d)
		for p in open_pdcs([company], "Pay", to_d):
			row = _pdc_row(p, today_d)
			due = getdate(p.reference_date)
			row.update(
				{
					"type": "PDC date to check"
					if row["date_looks_wrong"]
					else "PDC overdue"
					if due < today_d
					else "PDC due",
					"document": p.name,
					"source": "Post Dated Cheques",
					"date": str(due),
					"company": company,
				}
			)
			hit = returns.get((p.reference_no or "").strip().lstrip("0"))
			if hit:
				row["returned"] = {
					"journal_entry": hit[0],
					"date": hit[1],
					"url": doc_url("Journal Entry", hit[0]),
				}
				returned.append(row)
			items.append(row)

	def period(i):
		if i["type"] == "Issued, not yet cleared":
			return "1. Issued, not yet cleared"
		if i["type"] == "PDC overdue":
			return "2. Overdue PDCs"
		if i["type"] == "PDC date to check":
			return "0. PDC cheque date looks wrong"
		return "3. Due " + i["date"][:7]

	summary = defaultdict(lambda: [0, 0.0])
	by_bank = defaultdict(lambda: [0, 0.0])
	for i in items:
		summary[period(i)][0] += 1
		summary[period(i)][1] += i["amount"]
		by_bank[i["bank_account"]][0] += 1
		by_bank[i["bank_account"]][1] += i["amount"]
	for i in items:
		i["url"] = doc_url(i.get("source") or "Post Dated Cheques", i["document"])
	items.sort(key=lambda i: (period(i), i["date"], i["document"]))
	return {
		"to_date": str(to_d),
		"reconciled_till": str(reconciled_till),
		"companies": companies,
		"total": {"count": len(items), "amount": money(sum(i["amount"] for i in items))},
		"by_period": [
			{"period": k.split(". ", 1)[1], "count": v[0], "amount": money(v[1])}
			for k, v in sorted(summary.items())
		],
		"by_bank": [
			{"bank_account": k, "count": v[0], "amount": money(v[1])}
			for k, v in sorted(by_bank.items(), key=lambda kv: -kv[1][1])
		],
		"needs_attention": {
			"returned_cheques": returned,
			"overdue_pdcs": summary.get("2. Overdue PDCs", [0, 0])[0],
			"cheque_dates_to_check": [i for i in items if i["type"] == "PDC date to check"],
		},
		"items": cap(items, limit),
		"notes": [
			"Issued, not yet cleared = bank credits by Journal/Payment Entry after the reconciled date (internal transfers excluded).",
			"PDCs = Pay cheques not yet paid (Pending, or converted to an unsubmitted Payment Entry) with cheque date up to to_date.",
			"Returned cheques are detected from journal entries that mention 'return' and the cheque number.",
		],
	}


@tool("accounts")
def payables_forecast(to_date, company=None, reconciled_till=None, limit=100):
	"""Pending payables up to a date: uncleared bank payments after the reconciled date plus Pay PDCs due."""
	to_d = getdate(to_date)
	reconciled = getdate(reconciled_till) if reconciled_till else add_days(getdate(today()), -1)
	if date_diff(to_d, reconciled) > MAX_DAYS * 2:
		frappe.throw(_("to_date is too far ahead."))
	return payables_data(resolve_companies(company), to_d, reconciled, limit)
