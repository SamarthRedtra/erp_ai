from unittest.mock import patch
from urllib.parse import parse_qsl, urlsplit

from frappe.tests import UnitTestCase

from erp_ai.api import _base
from erp_ai.api.core import _filters_for_link

BASE = "https://erp.example.com"


class TestLinks(UnitTestCase):
	def setUp(self):
		patcher = patch("frappe.utils.get_url", return_value=BASE + "/")
		patcher.start()
		self.addCleanup(patcher.stop)

	def test_doc_url_quotes_names(self):
		self.assertEqual(
			_base.doc_url("Post Dated Cheques", "PDC-1255"), f"{BASE}/app/post-dated-cheques/PDC-1255"
		)
		self.assertEqual(_base.doc_url("Item", "A/B 1"), f"{BASE}/app/item/A%2FB%201")
		self.assertIsNone(_base.doc_url("Item", None))

	def test_list_url_encodes_operators_as_json(self):
		url = _base.list_url(
			"Daily Roster",
			{"date": _base.between("2026-11-01", "2026-11-30"), "project": None, "docstatus": 1},
		)
		parts = urlsplit(url)
		self.assertEqual(parts.path, "/app/daily-roster")
		self.assertEqual(
			parse_qsl(parts.query),
			[("date", '["between",["2026-11-01","2026-11-30"]]'), ("docstatus", "1")],
		)
		self.assertEqual(_base.between("2026-11-25", "2026-11-25"), "2026-11-25")

	def test_report_url_and_company_filter(self):
		self.assertEqual(
			_base.report_url("General Ledger", {"company": "MRG"}),
			f"{BASE}/app/query-report/General%20Ledger?company=MRG",
		)
		self.assertEqual(_base.company_filter(["A"]), "A")
		self.assertIsNone(_base.company_filter(["A", "B"]))

	def test_find_records_filters_become_link_filters(self):
		self.assertEqual(
			_filters_for_link([["status", "=", "Draft"], ["Purchase Order", "grand_total", ">", 5]]),
			{"status": "Draft", "grand_total": [">", 5]},
		)
		self.assertEqual(_filters_for_link({"supplier": "X"}), {"supplier": "X"})
		self.assertEqual(_filters_for_link(None), {})
