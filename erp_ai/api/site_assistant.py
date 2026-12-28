"""For Raven's message box: the "AI ..." commands to offer while typing."""

import frappe

from erp_ai.api._base import user_roles
from erp_ai.site_assistant import bot, commands


@frappe.whitelist(methods=["GET"])
def suggestions():
	"""[{text, about}] this person may use; empty while the Site Assistant is off."""
	if not bot.enabled():
		return []
	roles = user_roles()
	return [
		{"text": text, "about": about}
		for key, text, about in commands.SUGGESTIONS
		if key == "help" or commands.may_use(commands.COMMANDS[key], roles)
	]
