"""The Site Assistant as an AI employee (registered in hooks.py ``ai_employees``)."""

import frappe
from frappe.utils import add_days, getdate, now_datetime

from construction_management.ai_employees.base import AIEmployee
from erp_ai.site_assistant import bot


class SiteAssistant(AIEmployee):
	key = bot.KEY
	title = bot.BOT_NAME
	description = (
		'Answers people who type "AI ..." in Raven from the ERP, within their own access: employee documents, '
		"manpower, work done, missing DPRs, site reports, material, stock, pending LPOs, issues, project details."
	)
	settings_doctype = bot.SETTINGS

	def schedule(self):
		return 'answers when somebody types "AI ..." in Raven'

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
