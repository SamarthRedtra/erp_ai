from unittest.mock import patch

import frappe
from frappe.tests import UnitTestCase
from frappe.utils import add_days, getdate, today

from erp_ai.api import _base, site_ops
from erp_ai.site_assistant import commands


class TestSiteOps(UnitTestCase):
	def _run(self, fn, *args, **kwargs):
		"""The function without the log entry; the role check stays."""
		with patch.object(_base, "_write_log"), patch.object(_base, "allowed_toolsets", return_value=["site", "hr"]):
			return fn(*args, **kwargs)

	def test_document_status(self):
		t = getdate(today())
		for value, expected in (
			(None, "not_recorded"),
			("0208-01-01", "date_looks_wrong"),
			(add_days(t, -1), "expired"),
			(t, "expiring"),
			(add_days(t, 60), "expiring"),
			(add_days(t, 61), "valid"),
		):
			self.assertEqual(site_ops.document_status(value, 60, t)[0], expected, value)

	def test_document_numbers_are_never_returned(self):
		person = frappe._dict(
			name="E1", employee_name="A", company="C", passport_number="SECRET-P", custom_emirates_id="SECRET-E",
			health_insurance_no="SECRET-H", custom_driving_license_no="SECRET-L", valid_upto=add_days(today(), 5),
		)  # fmt: skip
		with (
			patch.object(site_ops, "resolve_companies", return_value=["C"]),
			patch.object(site_ops, "_employees", return_value=[person]),
		):
			result = self._run(site_ops.employee_documents)
			only = self._run(site_ops.employee_documents, status="expiring")
		self.assertNotIn("SECRET", frappe.as_json(result))
		passport = next(d for d in result["items"]["rows"][0]["documents"] if d["document"] == "Passport")
		self.assertEqual((passport["status"], passport["days_left"], passport["number_recorded"]), ("expiring", 5, True))
		self.assertEqual([d["document"] for d in only["items"]["rows"][0]["documents"]], ["Passport"])

	def test_toolsets(self):
		self.assertEqual(site_ops.employee_documents.erp_ai_toolset, "hr")
		for fn in (site_ops.site_workers, site_ops.site_stock, site_ops.pending_deliveries, site_ops.project_details):
			self.assertEqual(fn.erp_ai_toolset, "site")

	def test_a_project_is_needed(self):
		for fn in (site_ops.site_workers, site_ops.site_stock, site_ops.project_details):
			self.assertRaises(frappe.ValidationError, site_ops._need_project, " ")

	def test_pending_lines(self):
		def get_all(doctype, **kwargs):
			if doctype == "Purchase Order":
				return [frappe._dict(name="LPO-1", supplier_name="S", project="P1", transaction_date=today())]
			line = {"parent": "LPO-1", "item_code": "I", "uom": "Nos", "schedule_date": add_days(today(), -3)}
			return [
				frappe._dict(line, item_name="Cement", qty=10, received_qty=4, project=None),
				frappe._dict(line, item_name="Sand", qty=5, received_qty=5, project=None),
				frappe._dict(line, item_name="Steel", qty=5, received_qty=0, project="P2"),
			]

		with patch.object(commands.frappe, "get_all", side_effect=get_all):
			everything = commands.lpo_rows(["C"], None)
			mine = commands.lpo_rows(["C"], ["P1"])
			nothing = commands.lpo_rows(["C"], [])
		self.assertEqual([r["item"] for r in everything], ["Cement", "Steel"])
		self.assertEqual([(r["pending"], r["days_late"]) for r in mine], [(6, 3)])
		self.assertEqual(nothing, [])
