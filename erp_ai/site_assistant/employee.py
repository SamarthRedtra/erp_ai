"""The Site Assistant as an AI employee (registered in hooks.py ``ai_employees``)."""

import frappe
from frappe.utils import add_days, getdate, now_datetime

from construction_management.ai_employees.base import AIEmployee
from erp_ai.api._base import HR_ROLES, user_roles
from erp_ai.site_assistant import bot


class SiteAssistant(AIEmployee):
	key = bot.KEY
	title = bot.BOT_NAME
	description = (
		"Answers in people's own Raven chat with it, from the ERP and within their own access: manpower, work done, "
		"missing DPRs, site reports, material, stock, pending LPOs, issues, project details."
	)
	settings_doctype = bot.SETTINGS

	def schedule(self):
		return "answers when somebody asks it in Raven"

	def status(self, day=None, projects=None):
		day = getdate(day) if day else now_datetime().date()
		rows = frappe.get_all(
			"AI Employee Activity",
			filters={"employee": self.key, "creation": ["between", [str(day), str(add_days(day, 1))]]},
			fields=["action", "user"],
		)
		return {
			"summary": {
				"answered": sum(1 for r in rows if r.action == "Answered"),
				"refused": sum(1 for r in rows if r.action == "Refused"),
				"people": len({r.user for r in rows}),
			}
		}


class HRAssistant(SiteAssistant):
	"""The same assistant with its own chat for what only HR may see."""

	key = bot.HR_KEY
	title = bot.HR_BOT_NAME
	description = "Answers HR in their own Raven chat with it: who is absent or on leave, and employee documents that expire."

	def installed(self):
		return super().installed() and bool(frappe.db.exists("Raven Bot", self.bot_name()))

	def bot_name(self):
		return self.settings().get("hr_bot") or self.title

	def shown_to(self, user):
		return bool(user_roles(user) & HR_ROLES)
