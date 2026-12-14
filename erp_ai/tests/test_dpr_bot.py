import unittest
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from erp_ai.api import ai_team, dpr_bot


class TestDPRBotTools(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		if not frappe.db.exists("DocType", "Site Daily Report") or "raven" not in frappe.get_installed_apps():
			raise unittest.SkipTest("Needs the DPR Assistant (construction_management) and Raven")
		cls.project = frappe.db.get_value("Project", {"status": "Open"}, "name", order_by="creation desc")
		if not cls.project:
			raise unittest.SkipTest("No open project")
		cls.saved = frappe.get_single("DPR Bot Settings").as_dict()

	@classmethod
	def tearDownClass(cls):
		settings = frappe.get_single("DPR Bot Settings")
		settings.enabled = cls.saved.get("enabled")
		settings.pilot_mode = cls.saved.get("pilot_mode")
		settings.set("pilot_projects", [{"project": r.project} for r in cls.saved.get("pilot_projects") or []])
		settings.set("ceo_users", [{"user": r.user} for r in cls.saved.get("ceo_users") or []])
		settings.flags.ignore_validate = True
		settings.save(ignore_permissions=True)
		frappe.db.commit()
		super().tearDownClass()

	def setUp(self):
		frappe.set_user("Administrator")

	def test_settings_without_arguments_only_shows_them(self):
		before = frappe.db.get_single_value("DPR Bot Settings", "modified")
		out = dpr_bot.dpr_bot_settings()
		self.assertEqual(out["changed"], [])
		self.assertIn("ask_time", out["settings"])
		self.assertEqual(frappe.db.get_single_value("DPR Bot Settings", "modified"), before)

	def test_settings_resolve_pilot_projects_and_users(self):
		out = dpr_bot.dpr_bot_settings(pilot_projects=[self.project], ceo_users=["Administrator"])
		self.assertEqual([p["project"] for p in out["settings"]["pilot_projects"]], [self.project])
		self.assertEqual(out["settings"]["ceo_users"], ["Administrator"])
		with self.assertRaises(frappe.ValidationError):
			dpr_bot.dpr_bot_settings(pilot_projects=["no-such-project-xyz"])

	def test_status_and_reports_have_the_expected_shape(self):
		status = dpr_bot.dpr_status()
		self.assertIn("summary", status)
		self.assertIn("settings", status)
		self.assertIn("open_in_erp", status)
		reports = dpr_bot.site_daily_reports(status="all")
		self.assertIn("rows", reports)
		self.assertFalse(reports["truncated"])

	def test_run_checks_the_employee_and_step(self):
		with self.assertRaises(frappe.ValidationError):
			ai_team.ai_employee_run("DPR Assistant", "dance")
		with self.assertRaises(frappe.ValidationError):
			ai_team.ai_employee_run("nobody", "ask")

	def test_ai_team_reads(self):
		team = ai_team.ai_employees()
		self.assertIn("dpr_assistant", [e["key"] for e in team["employees"]])
		dpr = next(e for e in team["employees"] if e["key"] == "dpr_assistant")
		self.assertEqual(dpr["steps"], ["ask", "follow_up", "ceo_report"])
		self.assertIn("rows", ai_team.ai_employee_questions())
		self.assertIn("rows", ai_team.ai_employee_questions(employee="DPR Assistant", status="all"))
		self.assertIn("rows", ai_team.ai_employee_activity())
		with self.assertRaises(frappe.ValidationError):
			ai_team.ai_employee_questions(status="maybe")

	def test_resolve_needs_a_known_question_and_a_note(self):
		with self.assertRaises(frappe.ValidationError):
			ai_team.ai_employee_resolve("no-such-question", "done")

	def test_controls_are_refused_without_full_access(self):
		with patch("erp_ai.api._base.allowed_toolsets", return_value=["core", "site"]):
			frappe.set_user("Guest")
			try:
				with self.assertRaises(frappe.PermissionError):
					dpr_bot.dpr_bot_settings()
				with self.assertRaises(frappe.PermissionError):
					ai_team.ai_employee_questions()
			finally:
				frappe.set_user("Administrator")
