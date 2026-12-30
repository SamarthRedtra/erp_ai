app_name = "erp_ai"
app_title = "ERP AI"
app_publisher = "samarth.upare@redtra.com"
app_description = "Read-only ERP endpoints for the MRG ERP connector for Claude"
app_email = "samarth.upare@redtra.com"
app_license = "mit"

# Apps
# ------------------

required_apps = ["erpnext", "hrms", "construction_management", "redtra_customisation", "skada_custom"]

# Each item in the list will be shown as an app in the apps page
# add_to_apps_screen = [
# 	{
# 		"name": "erp_ai",
# 		"logo": "/assets/erp_ai/logo.png",
# 		"title": "ERP AI",
# 		"route": "/erp_ai",
# 		"has_permission": "erp_ai.api.permission.has_app_permission"
# 	}
# ]

# Includes in <head>
# ------------------

# include js, css files in header of desk.html
# app_include_css = "/assets/erp_ai/css/erp_ai.css"
# app_include_js = "/assets/erp_ai/js/erp_ai.js"

# include js, css files in header of web template
# web_include_css = "/assets/erp_ai/css/erp_ai.css"
# web_include_js = "/assets/erp_ai/js/erp_ai.js"

# include custom scss in every website theme (without file extension ".scss")
# website_theme_scss = "erp_ai/public/scss/website"

# include js, css files in header of web form
# webform_include_js = {"doctype": "public/js/doctype.js"}
# webform_include_css = {"doctype": "public/css/doctype.css"}

# include js in page
# page_js = {"page" : "public/js/file.js"}

# include js in doctype views
# Cheque signing: "Mark as Signed" button for the cheque's signatory.
doctype_js = {"Post Dated Cheques": "public/js/post_dated_cheques_signing.js"}
# doctype_list_js = {"doctype" : "public/js/doctype_list.js"}
# doctype_tree_js = {"doctype" : "public/js/doctype_tree.js"}
# doctype_calendar_js = {"doctype" : "public/js/doctype_calendar.js"}

# Svg Icons
# ------------------
# include app icons in desk
# app_include_icons = "erp_ai/public/icons.svg"

# Home Pages
# ----------

# application home page (will override Website Settings)
# home_page = "login"

# website user home page (by Role)
# role_home_page = {
# 	"Role": "home_page"
# }

# Generators
# ----------

# automatically create page for each record of this doctype
# website_generators = ["Web Page"]

# automatically load and sync documents of this doctype from downstream apps
# importable_doctypes = [doctype_1]

# Jinja
# ----------

# add methods and filters to jinja environment
# jinja = {
# 	"methods": "erp_ai.utils.jinja_methods",
# 	"filters": "erp_ai.utils.jinja_filters"
# }

# Installation
# ------------

# before_install = "erp_ai.install.before_install"
after_install = "erp_ai.install.after_install"
after_migrate = "erp_ai.install.after_migrate"

# Uninstallation
# ------------

# before_uninstall = "erp_ai.uninstall.before_uninstall"
# after_uninstall = "erp_ai.uninstall.after_uninstall"

# Integration Setup
# ------------------
# To set up dependencies/integrations with other apps
# Name of the app being installed is passed as an argument

# before_app_install = "erp_ai.utils.before_app_install"
# after_app_install = "erp_ai.utils.after_app_install"

# Integration Cleanup
# -------------------
# To clean up dependencies/integrations with other apps
# Name of the app being uninstalled is passed as an argument

# before_app_uninstall = "erp_ai.utils.before_app_uninstall"
# after_app_uninstall = "erp_ai.utils.after_app_uninstall"

# Build
# ------------------
# To hook into the build process

# after_build = "erp_ai.build.after_build"

# Desk Notifications
# ------------------
# See frappe.core.notifications.get_notification_config

# notification_config = "erp_ai.notifications.get_notification_config"

# Permissions
# -----------
# Permissions evaluated in scripted ways

# permission_query_conditions = {
# 	"Event": "frappe.desk.doctype.event.event.get_permission_query_conditions",
# }
#
# has_permission = {
# 	"Event": "frappe.desk.doctype.event.event.has_permission",
# }

# Document Events
# ---------------
# Hook on document methods and events

doc_events = {
	"Post Dated Cheques": {
		"before_insert": "erp_ai.signing.set_default_signing_status",
	},
	# Site Assistant: "AI ..." typed in Raven is answered from the ERP
	"Raven Message": {
		"after_insert": "erp_ai.site_assistant.bot.on_raven_message",
	},
}

# Raven bots that run on construction_management's AI employees framework
ai_employees = ["erp_ai.site_assistant.employee.SiteAssistant", "erp_ai.site_assistant.employee.HRAssistant"]

# Scheduled Tasks
# ---------------

# scheduler_events = {
# 	"all": [
# 		"erp_ai.tasks.all"
# 	],
# 	"daily": [
# 		"erp_ai.tasks.daily"
# 	],
# 	"hourly": [
# 		"erp_ai.tasks.hourly"
# 	],
# 	"weekly": [
# 		"erp_ai.tasks.weekly"
# 	],
# 	"monthly": [
# 		"erp_ai.tasks.monthly"
# 	],
# }

# Testing
# -------

# before_tests = "erp_ai.install.before_tests"

# Extend DocType Class
# ------------------------------
#
# Specify custom mixins to extend the standard doctype controller.
# extend_doctype_class = {
# 	"Task": "erp_ai.custom.task.CustomTaskMixin"
# }

# Overriding Methods
# ------------------------------
#
# override_whitelisted_methods = {
# 	"frappe.desk.doctype.event.event.get_events": "erp_ai.event.get_events"
# }
#
# each overriding function accepts a `data` argument;
# generated from the base implementation of the doctype dashboard,
# along with any modifications made in other Frappe apps
# override_doctype_dashboards = {
# 	"Task": "erp_ai.task.get_dashboard_data"
# }

# exempt linked doctypes from being automatically cancelled
#
# auto_cancel_exempted_doctypes = ["Auto Repeat"]

# Ignore links to specified DocTypes when deleting documents
# -----------------------------------------------------------

# ignore_links_on_delete = ["Communication", "ToDo"]

# Request Events
# ----------------
# Lets OAuth clients send their secret as HTTP Basic on the token endpoint (see oauth_compat.py)
before_request = ["erp_ai.oauth_compat.accept_client_secret_basic"]
# after_request = ["erp_ai.utils.after_request"]

# Job Events
# ----------
# before_job = ["erp_ai.utils.before_job"]
# after_job = ["erp_ai.utils.after_job"]

# User Data Protection
# --------------------

# user_data_fields = [
# 	{
# 		"doctype": "{doctype_1}",
# 		"filter_by": "{filter_by}",
# 		"redact_fields": ["{field_1}", "{field_2}"],
# 		"partial": 1,
# 	},
# 	{
# 		"doctype": "{doctype_2}",
# 		"filter_by": "{filter_by}",
# 		"partial": 1,
# 	},
# 	{
# 		"doctype": "{doctype_3}",
# 		"strict": False,
# 	},
# 	{
# 		"doctype": "{doctype_4}"
# 	}
# ]

# Authentication and authorization
# --------------------------------

# auth_hooks = [
# 	"erp_ai.auth.validate"
# ]

# Automatically update python controller files with type annotations for this app.
# export_python_type_annotations = True

# Keep 180 days of connector audit logs (Log Settings can change this).
default_log_clearing_doctypes = {"MCP Request Log": 180}

# Translation
# ------------
# List of apps whose translatable strings should be excluded from this app's translations.
# ignore_translatable_strings_from = []
