"""For Raven: the questions to offer in the chats with the Site Assistant and the HR Assistant."""

import frappe
from frappe import _

from erp_ai.api._base import project_scope, resolve_companies, user_roles
from erp_ai.api.hr import _employees
from erp_ai.site_assistant import bot, commands


def _offered(key, roles, hr=None):
	"""``hr``: only questions of the HR Assistant (True) or of the Site Assistant (False)."""
	if key == "help":
		return True
	command = commands.COMMANDS[key]
	return (
		commands.may_use(command, roles)
		and (key != "stock" or commands.may_see_stock())
		and hr in (None, command.toolset == "hr")
	)


def _own_chat(channel_id):
	"""Which of the two bots this person's chat is with (bot.KEY, bot.HR_KEY), or None."""
	channel = channel_id and frappe.db.get_value(
		"Raven Channel", channel_id, ["is_direct_message", "dm_user_1", "dm_user_2"], as_dict=True
	)
	if not channel or not channel.is_direct_message:
		return None
	me = frappe.db.get_value("Raven User", {"user": frappe.session.user}) or frappe.session.user
	return bot.own_chat(channel) if me in (channel.dm_user_1, channel.dm_user_2) else None


@frappe.whitelist(methods=["GET"])
def suggestions(channel_id: str | None = None):
	"""[{text, about}] to offer while "AI ..." is typed: in the bots' own chats, in groups only when that is switched on."""
	if not bot.enabled():
		return []
	own = _own_chat(channel_id)
	if not own and not bot.shown_in_groups():
		return []
	roles = user_roles()
	hr = own == bot.HR_KEY if own else None
	return [{"text": text, "about": about} for key, text, about in commands.SUGGESTIONS if _offered(key, roles, hr)]


@frappe.whitelist(methods=["GET"])
def menu(channel_id: str):
	"""{questions, projects, project} for the chat with one of the bots; None in every other chat."""
	own = bot.enabled() and _own_chat(channel_id)
	if not own:
		return None
	roles = user_roles()
	questions = []
	for key, text in commands.MENU:
		if _offered(key, roles, own == bot.HR_KEY):
			question = {"text": text, "label": commands.MENU_LABELS.get(text, text)}
			questions.append({**question, "fill": f"<p>{text}</p>"} if text.endswith(" ") else question)
	projects = _projects() if questions else []
	chosen = bot.chosen_project()
	return {
		"questions": [*questions, {"text": "Help", "label": "Help"}],
		"projects": projects,
		"project": chosen if chosen in [p["value"] for p in projects] else None,
	}


@frappe.whitelist(methods=["POST"])
def choose_project(channel_id: str, project: str | None = None):
	"""The project the next questions in this chat are about; empty for all."""
	if not _own_chat(channel_id):
		frappe.throw(_("This is not your chat with the Site Assistant."), frappe.PermissionError)
	if project and project not in [p["value"] for p in _projects()]:
		frappe.throw(_("Your ERP access does not include this project."), frappe.PermissionError)
	bot.choose_project(project)


def _projects():
	"""Open projects this person may see, those of their own site team first."""
	filters = {"status": "Open", "company": ["in", resolve_companies(None)]}
	scope = project_scope()
	if scope is not None:
		filters["name"] = ["in", scope or [""]]
	rows = frappe.get_all(
		"Project", filters=filters, fields=["name", "project_name", "custom_project_short_name"], order_by="creation desc"
	)
	from construction_management.dpr_bot.chat import my_projects

	mine = my_projects()
	rows.sort(key=lambda r: r.name not in mine)
	return [{"value": r.name, "label": f"{r.name} {r.custom_project_short_name or r.project_name or ''}".strip()} for r in rows]


@frappe.whitelist(methods=["GET"])
def employees():
	"""[{id, name, about}] to complete "AI documents ..."; only for people who may use that command."""
	if not bot.enabled() or not commands.may_use(commands.COMMANDS["documents"], user_roles()):
		return []
	return [
		{"id": e.name, "name": e.employee_name or e.name, "about": e.designation or ""}
		for e in _employees(resolve_companies(None), fields=["name", "employee_name", "designation"])
	]
