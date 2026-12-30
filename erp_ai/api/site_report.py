"""Fill, send and approve a daily site report (DPR) from the connector.

Everything goes through the site report page's own functions (construction_management.dpr_bot.api), so the
same people may do the same things: the site team fills and sends, the approvers in DPR Bot Settings (or CEO /
System Manager) approve. Sending and approving run only with confirm=true.
"""

import frappe
from frappe import _
from frappe.utils import cint, flt, getdate, today

from erp_ai.api._base import ToolDenied, as_list, confirm_first, doc_url, tool
from erp_ai.api.dpr_bot import REPORT, _chat, _engine, _one_project

TEXTS = ("work_done", "remarks", "blockers", "plan_for_tomorrow", "needs_from_office", "equipment_used")
NUMBERS = ("subcontractor_workers", "staff_on_site", "labour_worked")
TIMES = ("day_in", "day_out", "night_in", "night_out")


def _open(project, date, start=False):
	"""(report name, the form's data). ``start`` opens an empty report when there is none, as "AI DPR" does."""
	_engine()
	from construction_management.dpr_bot import api

	project, day = _one_project(project), getdate(date or today())
	name = frappe.db.get_value(REPORT, {"project": project, "report_date": day})
	if not name and start:
		_chat().open_dpr(project, day)
		name = frappe.db.get_value(REPORT, {"project": project, "report_date": day})
	if not name:
		frappe.throw(_("{0} has no site report for {1}. Start it with dpr_fill.").format(project, day))
	return name, api.get_site_report(name)


def _pick(text, rows, key, label, what):
	"""The one row meant by an ID, a name or part of a name; otherwise an error that lists the choices."""
	text = str(text or "").strip().lower()
	exact = [r for r in rows if text in (str(r[key]).lower(), str(r[label] or "").lower())]
	found = exact or [r for r in rows if text and text in f"{r[key]} {r[label] or ''}".lower()]
	if len({r[key] for r in found}) != 1:
		options = "; ".join(f"{r[key]} = {r[label]}" for r in (found or rows)[:15])
		frappe.throw(_("Which {0} is '{1}'? {2}").format(what, text, options or _("There is none.")))
	return found[0]


def _summary(name, form):
	sites = {s["name"]: s["label"] for s in form["sites"]}
	missing = []
	if form["status"] != "Submitted":
		from construction_management.dpr_bot import form_data

		report = frappe.get_doc(REPORT, name)
		missing = [*form_data.missing_times(frappe._dict({**form, "workers": [frappe._dict(w) for w in form["workers"]]})), *form_data.incomplete_lines(report)]
		if form["boq_items"] and not form["work_items"]:
			missing.append(_("Today's quantity for a BOQ item"))
		elif not form["boq_items"] and not form["work_done"]:
			missing.append(_("Work done today"))
	return {
		"project": form["project_label"],
		"date": form["report_date"],
		"status": form["status"],
		"attendance_approval": form["attendance_status"] or None,
		"dpr_approval": form["dpr_status"] or None,
		"times": {t: form[t] for t in TIMES if form.get(t)},
		"people": [
			{k: w[k] for k in ("employee", "employee_name", "shift", "status", "moved_to", "time_in", "time_out", "extra_hours", "staff_role") if w.get(k)}
			for w in form["workers"]
		],
		**{f: form[f] for f in (*NUMBERS, *TEXTS) if form.get(f)},
		"work": [
			{
				"boq_item": w["boq_item"], "label": w["label"], "qty": w["qty"], "unit": w["unit"],
				"site": sites.get(w["project_site"]), "activity": w["activity"], "subcontractors": w["subcontractors"], "dpr": w["dpr"], "dpr_url": doc_url("Daily Progress Record", w["dpr"]) if w["dpr"] else None,
				"approved": w["approved"], "problem": w["dpr_note"] or None,
				**({"site_wrote": w["said"]} if w["said"] else {}), **({"people_reported": w["people_said"]} if w["people_said"] else {}), **({"matched_by_bot": True} if w["suggested"] else {}),
			}
			for w in form["work_items"]
		],
		"materials": [
			{
				"item_code": m["item_code"], "item_name": m["item_name"], "qty": m["qty"], "uom": m["uom"],
				"boq_item": m["boq_item"], "site": sites.get(m["project_site"]), "activity": m["activity"], "already_issued": m["source"] == "Issued in ERP",
				**({"site_wrote": m["said"]} if m["said"] else {}), **({"counted_on_site": m["physical_stock"], "erp_stock_after_use": m["system_stock"]} if m["stock_counted"] else {}), **({"matched_by_bot": True} if m["suggested"] else {}),
			}
			for m in form["materials"]
		],
		"questions": [c["question"] for c in form["checks"] if c["question"] and not c["answer"]],
		"still_missing": missing,
		"form": _engine().form_url(name),
	}  # fmt: skip


@tool("site")
def dpr_form(project, date=None):
	from construction_management.dpr_bot import conversation

	name, form = _open(project, date)
	return {
		**_summary(name, form),
		"one_message_format": conversation.format_of(name) if form["can_edit"] else [],
		"you_can": {
			"fill_and_send": form["can_edit"],
			"add_another_dpr": form["can_add_dpr"],
			"add_people_not_on_the_roster": form["can_add_people"],
			"approve_attendance": form["approve_attendance"],
			"approve_dpr": form["approve_dpr"],
		},
		"choices": {
			"sites": [s["label"] for s in form["sites"]],
			"boq_items": [
				{"boq_item": i["boq_item"], "label": i["label"], "unit": i["unit"], "balance": (form["boq_progress"].get(i["boq_item"]) or {}).get("balance")}
				for i in form["boq_items"]
			],
			"site_stock": form["warehouse_items"][:200],
		},
	}  # fmt: skip


def _people(name, form, changes):
	from construction_management.dpr_bot import api

	rows = [dict(w) for w in form["workers"]]
	for change in changes:
		shift = "Night" if str(change.get("shift") or "").lower() == "night" else "Day"
		who = change.get("employee")
		known = [w for w in rows if str(who or "").strip().lower() in f"{w['employee']} {w['employee_name']}".lower()]
		person = _pick(who, known or api.search_workers(name, who), "employee", "employee_name", _("person"))
		row = next((w for w in rows if w["employee"] == person["employee"] and w["shift"] == shift), None)
		if not row:
			row = {"employee": person["employee"], "employee_name": person["employee_name"], "shift": shift, "status": "Present"}
			rows.append(row)
		if change.get("status"):
			row["status"] = str(change["status"]).title()
			if row["status"] not in ("Present", "Absent", "Moved"):
				frappe.throw(_("Status is Present, Absent or Moved."))
		if change.get("extra_hours") is not None:
			row["extra_hours"] = flt(change["extra_hours"])
		if row["status"] == "Moved" and change.get("moved_to"):
			row["moved_to"] = _pick(change["moved_to"], form["projects"], "name", "label", _("project"))["name"]
		for field in ("time_in", "time_out"):
			if field in change:
				row[field] = change[field]
	return rows


def _site(form, site):
	if site:
		return _pick(site, form["sites"], "name", "label", _("site"))["name"]
	return form["sites"][0]["name"] if len(form["sites"]) == 1 else None


def _new_sites(name, changes):
	"""Adds the places marked as new to the project, as "+ New site" in the chat does. True when there was one."""
	from construction_management.dpr_bot import api

	new = [c for c in changes or [] if c.get("new_site")]
	for change in new:
		if not change.get("site"):
			frappe.throw(_("Give the name of the new site."))
		change["site"] = api.add_site(name, change["site"])["name"]
	return bool(new)


def _upsert(rows, key, values):
	"""Change the line with this key, add it, or drop it when its quantity is 0."""
	old = next((r for r in rows if all(r.get(k) == v for k, v in key.items())), None)
	if flt(values.get("qty")) <= 0:
		return [r for r in rows if r is not old]
	if old:
		old.update(values)
		return rows
	return [*rows, {**key, **values}]


def _work(form, changes):
	rows = [dict(w) for w in form["work_items"]]
	for change in changes:
		item = _pick(change.get("boq_item"), form["boq_items"], "boq_item", "label", _("BOQ item"))
		key = {"boq_item": item["boq_item"], "project_site": _site(form, change.get("site")), "activity": cint(change.get("activity")) or 1}
		values = {} if change.get("subcontractors") is None else {"subcontractors": cint(change["subcontractors"])}
		if change.get("qty") is None:
			line = next((r for r in rows if all(r.get(k) == v for k, v in key.items())), None)
			if not line:
				frappe.throw(_("Give the quantity of {0}.").format(item["label"]))
			values["qty"] = line["qty"]
		else:
			values["qty"] = flt(change["qty"])
		rows = _upsert(rows, key, values)
	return rows


def _switch(form, changes):
	"""Lines with change_to get another BOQ item; quantity, labour, materials and photos stay. The form as it is then."""
	form = {**form, **{part: [dict(r) for r in form[part]] for part in ("work_items", "materials", "photos")}}
	left = []
	for change in changes:
		if not change.get("change_to"):
			left.append(change)
			continue
		old = _pick(change.get("boq_item"), form["boq_items"], "boq_item", "label", _("BOQ item"))["boq_item"]
		new = _pick(change["change_to"], form["boq_items"], "boq_item", "label", _("BOQ item"))["boq_item"]
		site, activity = _site(form, change.get("site")), cint(change.get("activity")) or 1
		key = (old, site, activity)
		of = lambda r: (r["boq_item"], r["project_site"], r["activity"])  # noqa: E731
		if key not in map(of, form["work_items"]):
			frappe.throw(_("There is no such line to change: {0}").format(change.get("boq_item")))
		number = max([r["activity"] for r in form["work_items"] if (r["boq_item"], r["project_site"]) == (new, site)], default=0) + 1
		for row in [*form["work_items"], *form["materials"], *form["photos"]]:
			if of(row) == key:
				row.update({"boq_item": new, "activity": number})
		next(r for r in form["work_items"] if of(r) == (new, site, number))["suggested"] = 0
		if any(change.get(k) is not None for k in ("qty", "subcontractors")):
			left.append({**change, "boq_item": new, "activity": number})
	return form, left


def _materials(form, work, changes):
	rows = [dict(m) for m in form["materials"] if m["source"] != "Issued in ERP"]
	for change in changes:
		item = _pick(change.get("item"), form["warehouse_items"], "item_code", "item_name", _("material in the site store"))
		boq_item = change.get("boq_item")
		if boq_item:
			line = _pick(boq_item, [{**w, "label": w.get("label") or w["boq_item"]} for w in work], "boq_item", "label", _("work line"))
		elif len(work) == 1:
			line = work[0]
		else:
			frappe.throw(_("Say for which BOQ item {0} was used.").format(item["item_name"]))
		site = _site(form, change["site"]) if change.get("site") else line.get("project_site")
		activity = cint(change.get("activity")) or (line["activity"] if len(work) == 1 else 1)
		rows = _upsert(
			rows,
			{"item_code": item["item_code"], "boq_item": line["boq_item"], "project_site": site, "activity": activity},
			{"item_name": item["item_name"], "uom": item["uom"], "qty": flt(change.get("qty")), "source": "Reported by site"},
		)
	return rows


@tool("site")
def dpr_fill(
	project, date=None, people=None, work=None, materials=None, day_in=None, day_out=None, night_in=None, night_out=None,
	subcontractor_workers=None, staff_on_site=None, labour_worked=None, work_done=None, remarks=None, blockers=None,
	plan_for_tomorrow=None, needs_from_office=None, equipment_used=None,
):  # fmt: skip
	given = {k: v for k, v in locals().items() if k in (*TEXTS, *NUMBERS, *TIMES) and v is not None}
	name, form = _open(project, date, start=True)
	from construction_management.dpr_bot import api

	data = dict(given)
	if form["can_edit"] or people:
		# A new report shows the roster; saving it is what keeps those people
		data["workers"] = _people(name, form, as_list(people))
	lines = form["work_items"]
	if work:
		work = as_list(work)
		if _new_sites(name, work):
			form["sites"] = api.get_site_report(name)["sites"]
		if any(change.get("change_to") for change in work):
			form, work = _switch(form, work)
			data.update({part: form[part] for part in ("materials", "photos")})
		lines = data["work_items"] = _work(form, work)
	if materials:
		data["materials"] = _materials(form, lines, as_list(materials))
	saved = api.save_site_report(name, data)
	return {"done": True, "sent": saved["status"] == "Submitted", **_summary(name, saved)}


@tool("site")
def dpr_send(project, date=None, confirm=False):
	name, form = _open(project, date)
	from construction_management.dpr_bot import api

	if form["status"] == "Submitted":
		frappe.throw(_("This report is already sent."))
	if not form["can_edit"]:
		raise ToolDenied(_("This report is closed. Ask the project manager."))
	if not cint(confirm):
		return confirm_first(
			"Send this report for approval. The site team cannot change it afterwards; a draft DPR is made per BOQ line.",
			report=_summary(name, form),
		)
	return {"done": True, **_summary(name, api.submit_site_report(name, {"workers": form["workers"]}))}


@tool("site")
def dpr_add(project, date=None, work=None, materials=None, confirm=False):
	name, form = _open(project, date)
	from construction_management.dpr_bot import api

	if form["status"] != "Submitted":
		frappe.throw(_("This report is not sent yet. Put the work in it with dpr_fill (activity 2 or 3 for the same item and site)."))
	if not form["can_add_dpr"]:
		raise ToolDenied(_("A DPR can no longer be added to this day. Ask the project manager."))
	lines = _work({**form, "work_items": []}, as_list(work))
	if not lines:
		frappe.throw(_("Say which BOQ item was done and its quantity."))
	used = _materials({**form, "materials": []}, lines, as_list(materials)) if materials else []
	sites = {s["name"]: s["label"] for s in form["sites"]}
	labels = {i["boq_item"]: i for i in form["boq_items"]}
	preview, there = [], [*form["work_items"], *form["other_dprs"]]
	for line in lines:
		same = [d for d in there if d["boq_item"] == line["boq_item"] and (d["project_site"] or None) == line["project_site"]]
		if len(same) >= form["dprs_per_day"]:
			frappe.throw(_("{0} already has {1} DPRs for this site and day, which is the limit.").format(labels[line["boq_item"]]["label"], len(same)))
		line["materials"] = [m for m in used if all(m[k] == line[k] for k in ("boq_item", "project_site", "activity"))]
		preview.append(
			{
				"boq_item": line["boq_item"], "label": labels[line["boq_item"]]["label"], "qty": line["qty"], "unit": labels[line["boq_item"]]["unit"],
				"site": sites.get(line["project_site"]), "materials": [{k: m[k] for k in ("item_code", "item_name", "qty", "uom")} for m in line["materials"]],
				"number_today": f"DPR {len(same) + 1} of {form['dprs_per_day']} for this item and site",
				"already_there": [{"qty": d["qty"], "dpr": d.get("dpr") or d.get("name")} for d in same],
			}
		)  # fmt: skip
		there.append(line)
	if len(used) != sum(len(line["materials"]) for line in lines):
		frappe.throw(_("A material is for a BOQ item, site or activity that is not in this new DPR."))
	if not cint(confirm):
		return confirm_first(
			"Add these as separate DPRs to the report that was already sent, and ask the DPR approver to approve them. What was sent before stays as it is. If already_there is not empty, tell the user which DPR of the day this is.",
			new_dprs=preview,
		)
	return {"done": True, "added": preview, **_summary(name, api.add_dpr(name, {"work_items": lines}))}


def _for_approval(project, date, part):
	from construction_management.dpr_bot import approvals

	name, form = _open(project, date)
	if not approvals.can_approve(part):
		raise ToolDenied(_("You are not an approver for this in DPR Bot Settings."))
	if form["status"] != "Submitted":
		frappe.throw(_("The site engineer has not sent this report yet."))
	return name, form


@tool("site")
def attendance_approve(project, date=None, create_checkins=False, confirm=False):
	name, form = _for_approval(project, date, "attendance")
	from construction_management.dpr_bot import api, checkins

	if not cint(confirm):
		site = checkins.site_row(frappe.get_doc(REPORT, name))
		return confirm_first(
			"Approve the attendance and create an IN and an OUT Employee Checkin for each person marked create; payroll uses them."
			if cint(create_checkins)
			else "Approve the attendance. No Employee Checkins are created.",
			attendance=site,
		)
	out = api.approve_site_attendance(name, cint(create_checkins))
	return {"done": True, "attendance": out["site"], "checkins": out["checkin_result"], "form": _engine().form_url(name)}


@tool("site")
def dpr_approve(project, date=None, confirm=False):
	name, form = _for_approval(project, date, "dpr")
	from construction_management.dpr_bot import api

	if form["dpr_status"] == "Approved":
		frappe.throw(_("The DPR of this report is already approved."))
	if not cint(confirm):
		return confirm_first(
			"Approve and submit these DPRs. Their materials are deducted from the site stock and the cost is posted to the project.",
			report=_summary(name, form),
		)
	after = _summary(name, api.approve_dpr(name, matches_checked=1))  # shown in the preview
	done = after["dpr_approval"] == "Approved"
	return {"done": done, **after, "notes": [] if done else ["Some lines could not be submitted: see problem on each. The others are approved."]}
