from datetime import date
from unittest.mock import patch

import frappe
from frappe.tests import UnitTestCase

from erp_ai.api import _base
from erp_ai.api.accounts import date_looks_wrong


class TestHelpers(UnitTestCase):
	def test_group_sum_counts_and_sums(self):
		rows = [frappe._dict(p="A", v=1.005), frappe._dict(p="B", v=2), frappe._dict(p="A", v=3)]
		out = _base.group_sum(rows, lambda r: r.p, ["v"])
		self.assertEqual(out, [{"group": "A", "count": 2, "v": 4.0}, {"group": "B", "count": 1, "v": 2.0}])

	def test_cap_marks_truncation(self):
		out = _base.cap(list(range(10)), 3)
		self.assertEqual((out["rows"], out["total_rows"], out["truncated"]), ([0, 1, 2], 10, True))
		self.assertEqual(_base.cap(list(range(900)), 0)["rows"][-1], _base.MAX_ROWS - 1)

	def test_wrong_cheque_years(self):
		today = date(2026, 12, 9)
		self.assertTrue(date_looks_wrong("0026-12-10", today))
		self.assertTrue(date_looks_wrong("2036-01-10", today))
		self.assertFalse(date_looks_wrong("2027-12-31", today))

	def test_company_hints(self):
		companies = ["M R G INSULATION WORKS L.L.C", "SKADA CONSTRUCTION L.L.C"]
		with patch.object(_base, "allowed_companies", return_value=companies):
			self.assertEqual(_base.resolve_companies("skada"), ["SKADA CONSTRUCTION L.L.C"])
			self.assertEqual(_base.resolve_companies("MRG"), ["M R G INSULATION WORKS L.L.C"])
			self.assertEqual(_base.resolve_companies(None), companies)
		with patch.object(_base, "allowed_companies", return_value=companies[:1]):
			with patch.object(frappe.db, "exists", return_value=False):
				self.assertRaises(_base.ToolDenied, _base.resolve_companies, "skada")

	def test_toolsets_follow_roles(self):
		with (
			patch.object(frappe, "session", frappe._dict(user="x@test.local")),
			patch.object(frappe, "get_installed_apps", return_value=["frappe", "raven"]),
		):
			self.assertEqual(_base.allowed_toolsets({"Site Engineer"}), [])  # no AI role
			self.assertEqual(
				_base.allowed_toolsets({"AI Assistant User", "Site Engineer"}), ["core", "site", "raven"]
			)
			self.assertEqual(
				_base.allowed_toolsets({"AI Assistant User", "Accounts User"}),
				["core", "purchase", "accounts", "raven"],
			)
			self.assertEqual(set(_base.allowed_toolsets({"AI Assistant User", "CEO"})), set(_base.TOOLSETS))

	def test_ai_team_is_for_full_access_only(self):
		with (
			patch.object(frappe, "session", frappe._dict(user="x@test.local")),
			patch.object(frappe, "get_installed_apps", return_value=["frappe", "raven"]),
		):
			for roles in ({"Projects Manager"}, {"Site Engineer"}, {"HR Manager"}, {"Accounts Manager"}):
				self.assertNotIn("ai_team", _base.allowed_toolsets({"AI Assistant User", *roles}), roles)
			self.assertIn("ai_team", _base.allowed_toolsets({"AI Assistant User", "CEO"}))
			self.assertIn("ai_team", _base.allowed_toolsets({"AI Assistant User", "System Manager"}))
		with (
			patch.object(frappe, "session", frappe._dict(user="x@test.local")),
			patch.object(frappe, "get_installed_apps", return_value=["frappe"]),
		):
			self.assertNotIn("ai_team", _base.allowed_toolsets({"AI Assistant User", "CEO"}))

	def test_raven_tools_need_the_raven_app(self):
		with (
			patch.object(frappe, "session", frappe._dict(user="x@test.local")),
			patch.object(frappe, "get_installed_apps", return_value=["frappe"]),
		):
			self.assertNotIn("raven", _base.allowed_toolsets({"AI Assistant User", "CEO"}))

	def test_hr_is_only_for_hr_roles_and_ceo(self):
		with (
			patch.object(frappe, "session", frappe._dict(user="x@test.local")),
			patch.object(frappe, "get_installed_apps", return_value=["frappe"]),
		):
			ai = {"AI Assistant User"}
			self.assertEqual(_base.allowed_toolsets(ai | {"HR User"}), ["core", "hr"])
			self.assertIn("hr", _base.allowed_toolsets(ai | {"HR Manager"}))
			self.assertIn("hr", _base.allowed_toolsets(ai | {"CEO"}))
			# System Manager unlocks everything except HR
			system_manager = _base.allowed_toolsets(ai | {"System Manager"})
			self.assertNotIn("hr", system_manager)
			self.assertIn("accounts", system_manager)
			self.assertNotIn("hr", _base.allowed_toolsets(ai | {"Accounts Manager", "Site Engineer"}))

	def test_hr_doctypes(self):
		for doctype in ("Employee", "Attendance", "Salary Slip", "Leave Application"):
			self.assertTrue(_base.is_hr_doctype(doctype), doctype)
		for doctype in ("Purchase Order", "Daily Roster", "Project"):
			self.assertFalse(_base.is_hr_doctype(doctype), doctype)

	def test_row_count(self):
		self.assertEqual(_base._row_count({"groups": {"rows": [1], "total_rows": 7}}), 7)
		self.assertEqual(_base._row_count({"count": 3}), 3)
		self.assertEqual(_base._row_count([1, 2]), 2)
		self.assertIsNone(_base._row_count({"x": 1}))
