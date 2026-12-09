frappe.ui.form.on("Post Dated Cheques", {
	refresh(frm) {
		const doc = frm.doc;
		const is_signatory =
			doc.custom_signatory === frappe.session.user || frappe.user.has_role("System Manager");
		if (
			doc.docstatus === 1 &&
			doc.payment_type === "Pay" &&
			doc.status !== "Cancelled" &&
			doc.custom_signing_status === "To Sign" &&
			is_signatory
		) {
			frm.add_custom_button(__("Mark as Signed"), () => {
				frappe.confirm(
					__("Confirm you have signed cheque {0} for {1}?", [
						doc.reference_no,
						format_currency(doc.amount, doc.account_currency),
					]),
					() =>
						frappe
							.call("erp_ai.signing.mark_cheque_signed", { pdc: doc.name })
							.then(() => frm.reload_doc())
				);
			}).addClass("btn-primary");
		}
	},
});
