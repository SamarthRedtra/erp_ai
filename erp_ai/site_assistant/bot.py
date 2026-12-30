"""Raven side of the Site Assistant: notice a question, check access, answer in the right place.

People ask in their own chat with the Site Assistant, or with the HR Assistant for HR data (one program,
two bots): they choose a project above the message box and tap a question. "AI ..." typed in a group is
answered in that chat too. With "Show AI Options in Groups" on, site data of the group's own project is
posted in the group; HR data, approvals and other projects never are.
"""

from html import escape

import frappe
from frappe import _
from frappe.utils import cint, strip_html

from erp_ai.api._base import match_projects, project_scope, resolve_projects
from erp_ai.site_assistant import commands, parser

SETTINGS = "Site Assistant Settings"
BOT_NAME = "Site Assistant"
KEY = "site_assistant"
HR_BOT_NAME = "HR Assistant"
HR_KEY = "hr_assistant"
REMEMBER_SECONDS = 30 * 24 * 60 * 60  # the project chosen in the chat


def enabled():
	return bool(cint(frappe.db.get_single_value(SETTINGS, "enabled", cache=True)))


def shown_in_groups():
	return bool(cint(frappe.db.get_single_value(SETTINGS, "show_in_groups", cache=True)))


def get_bot(hr=False):
	"""The Site Assistant, or the HR Assistant when there is one."""
	if hr:
		name = frappe.db.get_single_value(SETTINGS, "hr_bot", cache=True) or HR_BOT_NAME
		if frappe.db.exists("Raven Bot", name):
			return frappe.get_doc("Raven Bot", name)
	return frappe.get_doc("Raven Bot", frappe.db.get_single_value(SETTINGS, "bot", cache=True) or BOT_NAME)


def on_raven_message(doc, method=None):
	"""Raven Message after_insert. Must never stop a message from being sent."""
	try:
		if cint(doc.is_bot_message) or doc.message_type != "Text" or doc.owner != frappe.session.user:
			return
		asked, _rest = parser.strip_prefix(_text(doc))
		channel = frappe.get_cached_doc("Raven Channel", doc.channel_id)
		if not (asked or channel.is_direct_message) or not enabled():
			return
		if not asked and not _is_own_dm(channel):
			return
		if _is_dpr_chat(channel):
			return
		if _answers_a_bot(doc, channel):
			return
		frappe.enqueue(
			"erp_ai.site_assistant.bot.answer",
			queue="short",
			enqueue_after_commit=True,
			message=doc.name,
			user=doc.owner,
		)
	except Exception:
		frappe.log_error(title="Site Assistant: could not read a Raven message")


def _text(doc):
	return doc.get("content") or strip_html(doc.text or "")


def _is_own_dm(channel):
	return bool(own_chat(channel))


def own_chat(channel):
	"""KEY or HR_KEY when this is a personal chat with one of the two bots, else None."""
	if not channel.is_direct_message:
		return None
	members = (channel.dm_user_1, channel.dm_user_2)
	if get_bot().raven_user in members:
		return KEY
	return HR_KEY if get_bot(hr=True).raven_user in members else None


# ---------------------------------------------------------------- the project chosen in the chat


def chosen_project(user=None):
	return frappe.cache.get_value(_choice_key(user)) or None


def choose_project(project, user=None):
	if project:
		frappe.cache.set_value(_choice_key(user), project, expires_in_sec=REMEMBER_SECONDS)
	else:
		frappe.cache.delete_value(_choice_key(user))


def _choice_key(user):
	return f"site_assistant_project:{user or frappe.session.user}"


def _is_dpr_chat(channel):
	"""The personal chat with the DPR Assistant, which answers there itself."""
	if not channel.is_direct_message:
		return False
	from construction_management.dpr_bot import chat

	return chat.is_own_dm(channel)


def _answers_a_bot(doc, channel):
	"""Replies to another bot's question belong to that bot (e.g. the DPR Assistant)."""
	if _is_own_dm(channel):
		return False
	if doc.is_reply and doc.linked_message and frappe.db.get_value("Raven Message", doc.linked_message, "is_bot_message"):
		return True
	return bool(channel.is_thread and frappe.db.get_value("Raven Message", channel.name, "is_bot_message"))


def _channel_project(channel):
	if channel.is_thread:
		parent = frappe.db.get_value("Raven Message", channel.name, "channel_id")
		channel = frappe.get_cached_doc("Raven Channel", parent) if parent else channel
	return channel.linked_document if channel.linked_doctype == "Project" else None


# ---------------------------------------------------------------- answer


def answer(message, user):
	"""Background job: look it up as ``user`` and reply."""
	doc = frappe.get_doc("Raven Message", message)
	if doc.owner != user or not enabled():
		return
	frappe.set_user(user)
	channel = frappe.get_doc("Raven Channel", doc.channel_id)
	own_dm = _is_own_dm(channel)
	channel_project = chosen_project(user) if own_dm else _channel_project(channel)
	_asked, text = parser.strip_prefix(_text(doc))
	command = None
	try:
		request = parser.parse(text)
		if not request or (parser.looks_like_prose(request) and not own_dm):
			if own_dm or not text or parser.ASKING.match(text):
				_say(doc, _("I did not understand that. Type <strong>AI help</strong> to see what you can ask."))
			return
		if request.key == "help":
			_deliver(doc, commands.help_text(hr=own_chat(channel) == HR_KEY if own_dm else None), private=not own_dm)
			return
		command = commands.COMMANDS[request.key]
		if not commands.may_use(command):
			_say(doc, _("Sorry, your ERP role does not allow this. Type <strong>AI help</strong> to see what you can ask."))
			_log(request.key, "Refused", text, user, message)
			return
		if own_dm and command.one_project and not (channel_project or request.project_text or request.extra):
			frappe.throw(_("Please choose the project above the message box first."))
		_set_projects(request, command, channel_project)
		result = command.fn(request)
		in_group = (
			not command.private
			and channel_project
			and request.projects == [channel_project]
			and (request.key == "fill" or shown_in_groups())
		)
		_deliver(doc, result, private=not (own_dm or in_group), hr=command.toolset == "hr")
		_log(request.key, "Answered", text, user, message, channel_project)
	except (frappe.PermissionError, frappe.ValidationError, frappe.DoesNotExistError) as e:
		frappe.db.rollback()
		frappe.clear_messages()
		_say(doc, escape(strip_html(str(e))) or _("That could not be answered."))
	except Exception:
		frappe.db.rollback()
		frappe.log_error(title="Site Assistant: a command failed")
		_say(doc, _("Something went wrong with that request. The office has been given the details in the Error Log."))


def _set_projects(request, command, channel_project):
	"""request.projects: the project named in the message, else the group's own; [] = all."""
	projects = []
	if command.toolset is None:  # the command checks the person itself, whatever their ERP roles are
		request.projects = _any_project(request, channel_project, command)
		return
	if request.project_text:
		projects = resolve_projects(request.project_text)
	elif request.extra:
		words = request.extra.split()
		# A project ID or number anywhere in the message.
		for word in words:
			exact = frappe.db.get_value("Project", word) or frappe.db.get_value("Project", {"custom_project_no": word})
			if exact:
				projects = resolve_projects(exact)
				request.extra = " ".join(w for w in words if w != word)
				break
		if not projects and not command.takes_name:
			if match_projects(request.extra):
				projects = resolve_projects(request.extra)
			elif not channel_project:
				frappe.throw(_("No project matching '{0}'.").format(request.extra))
	if not projects and channel_project:
		scope = project_scope()
		if scope is not None and channel_project not in scope:
			raise frappe.PermissionError(_("Your ERP access does not include this project."))
		projects = [channel_project]
	if command.one_project and len(projects) != 1:
		frappe.throw(
			_("Which project? {0}").format(", ".join(projects[:10]))
			if projects
			else _("Which project? Ask in the project's group, or add it, for example: {0} project 1188").format(command.example)
		)
	request.projects = projects


def _any_project(request, channel_project, command):
	"""One project from the message, else the group's own, without the ERP role limits."""
	text = request.project_text or request.extra
	for word in (text or "").split():
		exact = frappe.db.get_value("Project", word) or frappe.db.get_value("Project", {"custom_project_no": word})
		if exact:
			return [exact]
	if channel_project and not request.project_text:
		return [channel_project]
	found = match_projects(text) if text else []
	if len(found) == 1:
		return found
	frappe.throw(
		_("I found no single project for '{0}'. Use the project number, for example: {1} 1188").format(text, command.example)
		if text
		else _("Which project? Ask in the project's group, or add its number, for example: {0} 1188").format(command.example)
	)


# ---------------------------------------------------------------- posting


def _say(doc, html):
	"""A short line where the person asked. Never contains data."""
	from construction_management.ai_employees.raven import as_bot_runner, post

	with as_bot_runner():
		post(_bot_here(doc), doc.channel_id, f"<p>{html}</p>", doc.name)


def _bot_here(doc):
	"""The bot whose chat this is; the Site Assistant everywhere else."""
	return get_bot(hr=own_chat(frappe.get_cached_doc("Raven Channel", doc.channel_id)) == HR_KEY)


def _deliver(doc, result, private, hr=False):
	from construction_management.ai_employees.raven import as_bot_runner, dm, post

	asker = doc.owner
	with as_bot_runner():
		bot = get_bot(hr) if private else _bot_here(doc)
		if private:
			sent = dm(bot, asker, result.html)
			channel_id = frappe.db.get_value("Raven Message", sent, "channel_id")
		else:
			channel_id = doc.channel_id
			post(bot, channel_id, result.html, doc.name)
		for name, content in result.files:
			_send_file(bot, channel_id, name, content)
		if private:
			note = _("I sent this to you in your own chat with {0}.").format(bot.bot_name)
			post(get_bot(), doc.channel_id, f"<p>{escape(note)}</p>", doc.name)


def _send_file(bot, channel_id, name, content):
	"""A private file, readable by whoever can read the message it is attached to."""
	file = frappe.get_doc(
		{"doctype": "File", "file_name": name, "content": content, "is_private": 1}
	).insert(ignore_permissions=True)
	message = bot.send_message(channel_id, text=f"<p>{escape(name)}</p>", file=file.file_url)
	file.db_set({"attached_to_doctype": "Raven Message", "attached_to_name": message, "attached_to_field": "file"})


def _log(key, action, text, user, message, project=None):
	from construction_management.ai_employees import activity

	command = commands.COMMANDS.get(key)
	activity.log(HR_KEY if command and command.toolset == "hr" else KEY, action, f"{key}: {text}", project, None, user, message)
