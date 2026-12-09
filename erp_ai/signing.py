"""Cheque signing on Post Dated Cheques (Pay cheques only)."""

import frappe
from frappe import _
from frappe.utils import now_datetime


def set_default_signing_status(doc, method=None):
	if doc.payment_type == "Pay" and not doc.get("custom_signing_status"):
		doc.custom_signing_status = "To Sign"


@frappe.whitelist(methods=["POST"])
def mark_cheque_signed(pdc: str):
	"""Mark a Pay cheque as signed. Only its signatory (or a System Manager) may do this."""
	doc = frappe.get_doc("Post Dated Cheques", pdc)
	doc.check_permission("read")
	user = frappe.session.user

	if doc.payment_type != "Pay":
		frappe.throw(_("Only Pay cheques are signed."))
	if doc.docstatus != 1:
		frappe.throw(_("Submit the cheque before marking it signed."))
	if doc.status == "Cancelled":
		frappe.throw(_("This cheque is cancelled."))
	if doc.get("custom_signing_status") in ("Signed", "Handed Over"):
		frappe.throw(_("This cheque is already marked {0}.").format(doc.custom_signing_status))
	if doc.get("custom_signatory") != user and "System Manager" not in frappe.get_roles(user):
		frappe.throw(_("Only the cheque's signatory can mark it signed."), frappe.PermissionError)

	doc.db_set(
		{"custom_signing_status": "Signed", "custom_signed_by": user, "custom_signed_on": now_datetime()},
		notify=True,
	)
	doc.add_comment("Info", _("Cheque {0} marked signed").format(doc.reference_no))
	return {"name": doc.name, "custom_signing_status": "Signed"}
