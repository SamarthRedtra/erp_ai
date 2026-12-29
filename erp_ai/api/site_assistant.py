"""For Raven's message box: the "AI ..." commands to offer while typing."""

import frappe

from erp_ai.api._base import resolve_companies, user_roles
from erp_ai.api.hr import _employees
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


@frappe.whitelist(methods=["GET"])
def employees():
	"""[{id, name, about}] to complete "AI documents ..."; only for people who may use that command."""
	if not bot.enabled() or not commands.may_use(commands.COMMANDS["documents"], user_roles()):
		return []
	return [
		{"id": e.name, "name": e.employee_name or e.name, "about": e.designation or ""}
		for e in _employees(resolve_companies(None), fields=["name", "employee_name", "designation"])
	]
