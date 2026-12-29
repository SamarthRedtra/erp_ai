from unittest.mock import patch

import frappe
from frappe.tests import UnitTestCase
from frappe.utils import add_days, getdate, today

from erp_ai.api import site_assistant
from erp_ai.site_assistant import bot, commands, parser


def _parse(text):
	asked, rest = parser.strip_prefix(text)
	return parser.parse(rest) if asked else None


class TestParser(UnitTestCase):
	def test_commands_as_people_type_them(self):
		for text, key, extra in (
			("AI show documents details", "documents", ""),
			("ai show the list of employees documents", "documents", ""),
			("AI documents Ahmed Khan", "documents", "Ahmed Khan"),
			("AI expired visa", "documents", ""),
			("AI manpower today", "roster", ""),
			("Ai, who is on site?", "roster", ""),
			("AI work done this week", "work", ""),
			("AI missing DPR", "missing", ""),
			("AI site report", "report", ""),
			("AI material used last 7 days", "material", ""),
			("AI stock cement", "stock", "cement"),
			("AI pending LPO", "lpo", ""),
			("AI pending material", "lpo", ""),
			("AI issues", "issues", ""),
			("AI project details", "project", ""),
			("AI absent today", "attendance", ""),
			("AI approvals", "approvals", ""),
			("AI help", "help", ""),
			("AI DPR", "fill", ""),
			("AI fill today's DPR", "fill", ""),
			("AI add the DPR yesterday", "fill", ""),
			("AI DPR 1145", "fill", "1145"),
			("AI DPR this week", "work", ""),
			("AI who has not sent, missing DPR", "missing", None),
		):
			command = _parse(text)
			self.assertIsNotNone(command, text)
			self.assertEqual(command.key, key, text)
			if extra is not None:
				self.assertEqual(command.extra, extra, text)

	def test_ordinary_messages_are_left_alone(self):
		for text in ("material not received", "Said AI help", "AI is taking over our work", "AIR conditioning work", "AI"):
			self.assertIsNone(_parse(text), text)
		self.assertTrue(
			parser.looks_like_prose(_parse("AI material Ravi told Junaid yesterday truck broke near Sharjah again"))
		)

	def test_period_project_and_filters(self):
		t = getdate(today())
		self.assertEqual(_parse("AI manpower yesterday").from_date, add_days(t, -1))
		self.assertEqual(str(_parse("AI manpower 18-12-2026").from_date), "2026-12-18")
		self.assertEqual(str(_parse("AI manpower 2026-12-18").to_date), "2026-12-18")
		self.assertEqual(_parse("AI material last 10 days").from_date, add_days(t, -9))
		command = _parse("AI stock cement project 1188")
		self.assertEqual((command.extra, command.project_text), ("cement", "1188"))
		command = _parse("AI passport expiring 30 days")
		self.assertEqual((command.documents, command.expiring, command.days), (["passport"], True, 30))
		self.assertTrue(_parse("AI documents all employees").everyone)


class TestAccess(UnitTestCase):
	def test_hr_data_needs_an_hr_role_and_is_always_private(self):
		for key in ("documents", "attendance"):
			command = commands.COMMANDS[key]
			self.assertTrue(command.private)
			self.assertFalse(commands.may_use(command, {"Site Engineer", "Projects Manager"}))
			self.assertFalse(commands.may_use(command, {"System Manager"}))
			self.assertTrue(commands.may_use(command, {"HR User"}))
			self.assertTrue(commands.may_use(command, {"CEO"}))

	def test_site_data_needs_a_site_role(self):
		self.assertTrue(commands.may_use(commands.COMMANDS["roster"], {"Site Engineer"}))
		self.assertFalse(commands.may_use(commands.COMMANDS["roster"], {"HR User"}))

	def test_every_keyword_has_a_command(self):
		self.assertEqual(set(parser.KEYWORDS) - {"help"}, set(commands.COMMANDS))

	def test_suggestions_work_when_picked(self):
		for key, text, _about in commands.SUGGESTIONS:
			command = _parse(text)
			self.assertEqual((command.key, command.extra), (key, ""), text)
		self.assertEqual({s[0] for s in commands.SUGGESTIONS}, set(commands.COMMANDS) | {"help"})

	def test_only_allowed_commands_are_suggested(self):
		def offered(roles, enabled=True):
			with (
				patch.object(bot, "enabled", return_value=enabled),
				patch.object(site_assistant, "user_roles", return_value=set(roles)),
			):
				return {s["text"] for s in site_assistant.suggestions()}

		engineer = offered({"Site Engineer"})
		self.assertIn("AI manpower today", engineer)
		self.assertFalse({t for t in engineer if "documents" in t or "absent" in t})
		self.assertIn("AI show documents", offered({"HR User"}))
		self.assertEqual(offered({"CEO"}, enabled=False), set())

	def test_employee_names_are_only_offered_for_hr(self):
		staff = [frappe._dict(name="SK0001", employee_name="AHMED KHAN", designation="Mason")]

		def offered(roles):
			with (
				patch.object(bot, "enabled", return_value=True),
				patch.object(site_assistant, "user_roles", return_value=set(roles)),
				patch.object(site_assistant, "resolve_companies", return_value=["SKADA"]),
				patch.object(site_assistant, "_employees", return_value=staff),
			):
				return site_assistant.employees()

		self.assertEqual(offered({"HR User"}), [{"id": "SK0001", "name": "AHMED KHAN", "about": "Mason"}])
		self.assertEqual(offered({"Site Engineer"}), [])

	def test_picked_employee_is_understood(self):
		command = _parse("AI show documents SK0093 SUVEESH VARUKALAYILPARAMBIL")
		self.assertEqual((command.key, command.extra), ("documents", "SK0093 SUVEESH VARUKALAYILPARAMBIL"))
		self.assertFalse(parser.looks_like_prose(command))

	def test_cells_are_escaped(self):
		self.assertNotIn("<img", commands.table(["a"], [("<img src=x>",)]))


class TestWhereTheAnswerGoes(UnitTestCase):
	def _ask(self, text, linked="1188", roles=("Site Engineer",), own_dm=False):
		"""Returns (delivered privately?, lines said in the group)."""
		message = frappe._dict(name="m1", owner=frappe.session.user, channel_id="c1", content=text)
		channel = frappe._dict(linked_doctype="Project" if linked else None, linked_document=linked)
		delivered, said = [], []

		def projects(text):
			return [text]

		fakes = {k: commands.Command(**{**c.__dict__, "fn": lambda r: commands.Answer("x")}) for k, c in commands.COMMANDS.items()}
		with (
			patch.object(frappe, "get_doc", side_effect=lambda dt, _n: message if dt == "Raven Message" else channel),
			patch.object(frappe, "set_user"),
			patch.object(frappe.db, "rollback"),
			patch.object(frappe.db, "get_value", side_effect=lambda dt, f, *a: f if f in ("1188", "1200") else None),
			patch.object(bot, "enabled", return_value=True),
			patch.object(bot, "_is_own_dm", return_value=own_dm),
			patch.object(bot, "resolve_projects", side_effect=projects),
			patch.object(bot, "match_projects", return_value=[]),
			patch.object(bot, "project_scope", return_value=None),
			patch.object(commands, "user_roles", return_value=set(roles)),
			patch.dict(commands.COMMANDS, fakes),
			patch.object(bot, "_deliver", side_effect=lambda d, r, private: delivered.append(private)),
			patch.object(bot, "_say", side_effect=lambda d, html: said.append(html)),
			patch.object(bot, "_log"),
		):
			bot.answer("m1", message.owner)
		return delivered, said

	def test_own_project_in_the_group_other_projects_privately(self):
		self.assertEqual(self._ask("AI manpower"), ([False], []))
		self.assertEqual(self._ask("AI manpower project 1200"), ([True], []))
		self.assertEqual(self._ask("AI manpower", linked=None), ([True], []))

	def test_documents_never_go_to_the_group(self):
		self.assertEqual(self._ask("AI show documents", roles=("HR User",)), ([True], []))
		delivered, said = self._ask("AI show documents")
		self.assertEqual((delivered, len(said)), ([], 1))

	def test_needs_a_project(self):
		delivered, said = self._ask("AI stock", linked=None)
		self.assertEqual(delivered, [])
		self.assertIn("Which project", said[0])

	def test_dpr_form_is_for_the_site_team_whatever_their_erp_role(self):
		self.assertEqual(self._ask("AI DPR", roles=()), ([False], []))
		self.assertEqual(self._ask("AI DPR 1200", roles=()), ([True], []))
		delivered, said = self._ask("AI DPR", linked=None, roles=())
		self.assertEqual(delivered, [])
		self.assertIn("Which project", said[0])

	def test_the_dpr_assistant_answers_in_its_own_chat(self):
		message = frappe._dict(message_type="Text", owner=frappe.session.user, channel_id="c1", content="AI DPR")
		channel = frappe._dict(is_direct_message=1, dm_user_1="DPR Assistant", dm_user_2="x")
		for dpr_chat, calls in ((True, 0), (False, 1)):
			with (
				patch.object(frappe, "get_cached_doc", return_value=channel),
				patch.object(bot, "enabled", return_value=True),
				patch.object(bot, "_is_own_dm", return_value=False),
				patch.object(bot, "_is_dpr_chat", return_value=dpr_chat),
				patch.object(frappe, "enqueue") as enqueue,
			):
				bot.on_raven_message(message)
			self.assertEqual(enqueue.call_count, calls)

	def test_unknown_text(self):
		self.assertEqual(self._ask("AI lunch"), ([], []))
		self.assertEqual(len(self._ask("AI show lunch")[1]), 1)
		self.assertEqual(len(self._ask("lunch", own_dm=True)[1]), 1)
