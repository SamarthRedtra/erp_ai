import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

AI_ROLE = "AI Assistant User"


def after_install():
	after_migrate()


BRAND = "MRG AI ERP"
FRAPPE_DEFAULT_RESOURCE_NAME = "Frappe Framework Application"
FRAPPE_DEFAULT_RESOURCE_DOCS = "https://docs.frappe.io/framework"


def after_migrate():
	ensure_role()
	create_custom_fields(SIGNING_FIELDS, update=True)
	set_oauth_branding()
	ensure_site_assistant_bot()


def set_oauth_branding():
	"""Name the ERP "MRG AI ERP" in the OAuth metadata that claude.ai shows when people connect.

	Only replaces Frappe's defaults, so a name set by hand in OAuth Settings is kept.
	"""
	settings = (
		frappe.db.get_value(
			"OAuth Settings", "OAuth Settings", ["resource_name", "resource_documentation"], as_dict=True
		)
		or frappe._dict()
	)
	if (settings.resource_name or FRAPPE_DEFAULT_RESOURCE_NAME) == FRAPPE_DEFAULT_RESOURCE_NAME:
		frappe.db.set_single_value("OAuth Settings", "resource_name", BRAND)
	if settings.resource_documentation == FRAPPE_DEFAULT_RESOURCE_DOCS:
		frappe.db.set_single_value("OAuth Settings", "resource_documentation", "")


def ensure_site_assistant_bot():
	"""Raven Bots of the Site Assistant and its HR side (plain bots, no AI model). Off until enabled in the settings."""
	from erp_ai.site_assistant.bot import BOT_NAME, HR_BOT_NAME

	if "raven" not in frappe.get_installed_apps():
		return
	for name, description in (
		(BOT_NAME, "Choose a project and tap what you want to know: manpower, work done, material, stock, LPOs."),
		(HR_BOT_NAME, "For HR: who is absent, and the documents of employees."),
	):
		if frappe.db.exists("Raven Bot", name):
			continue
		try:
			frappe.get_doc(
				{"doctype": "Raven Bot", "bot_name": name, "description": description, "is_ai_bot": 0}
			).insert(ignore_permissions=True)
		except Exception:
			frappe.log_error(title=f"{name}: could not create the Raven Bot")


def ensure_role():
	if not frappe.db.exists("Role", AI_ROLE):
		frappe.get_doc(
			{
				"doctype": "Role",
				"role_name": AI_ROLE,
				"desk_access": 1,
				"description": "Can use the MRG AI ERP connector for Claude. Data access still follows the user's other roles.",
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
