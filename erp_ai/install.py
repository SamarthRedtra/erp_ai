import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

AI_ROLE = "AI Assistant User"


def after_install():
	after_migrate()


def after_migrate():
	ensure_role()
	create_custom_fields(SIGNING_FIELDS, update=True)


def ensure_role():
	if not frappe.db.exists("Role", AI_ROLE):
		frappe.get_doc(
			{
				"doctype": "Role",
				"role_name": AI_ROLE,
				"desk_access": 1,
				"description": "Can use the MRG ERP connector for Claude. Data access still follows the user's other roles.",
			}
		).insert(ignore_permissions=True)


SIGNING_FIELDS = {
	"Post Dated Cheques": [
		{
			"fieldname": "custom_signing_section",
			"fieldtype": "Section Break",
			"label": "Cheque Signing",
			"insert_after": "notes",
			"collapsible": 0,
			"depends_on": "eval:doc.payment_type=='Pay'",
		},
		{
			"fieldname": "custom_signatory",
			"fieldtype": "Link",
			"options": "User",
			"label": "Signatory",
			"insert_after": "custom_signing_section",
			"allow_on_submit": 1,
			"in_standard_filter": 1,
			"description": "Who has to sign this cheque.",
		},
		{
			"fieldname": "custom_signing_status",
			"fieldtype": "Select",
			"options": "\nTo Sign\nSigned\nHanded Over",
			"label": "Signing Status",
			"insert_after": "custom_signatory",
			"allow_on_submit": 1,
			"in_list_view": 0,
			"in_standard_filter": 1,
			"description": "New Pay cheques start as To Sign. Blank means recorded before signing was tracked.",
		},
		{
			"fieldname": "custom_signing_col",
			"fieldtype": "Column Break",
			"insert_after": "custom_signing_status",
		},
		{
			"fieldname": "custom_signed_by",
			"fieldtype": "Link",
			"options": "User",
			"label": "Signed By",
			"insert_after": "custom_signing_col",
			"read_only": 1,
			"allow_on_submit": 1,
		},
		{
			"fieldname": "custom_signed_on",
			"fieldtype": "Datetime",
			"label": "Signed On",
			"insert_after": "custom_signed_by",
			"read_only": 1,
			"allow_on_submit": 1,
		},
	]
}
