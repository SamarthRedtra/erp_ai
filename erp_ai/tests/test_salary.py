import inspect
import unittest

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, today

from erp_ai.api import _arrears, core, hr, salary

REASON = "October overtime of 12 hours was missed"
# The tool wrapper rolls back on an error, which would remove this test's own records
add = inspect.unwrap(salary.additional_salary_add)


class TestArrears(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		if not _arrears.has_field() or not frappe.db.exists("Salary Component", "Arrear"):
			raise unittest.SkipTest("Needs the Reason for Arrears field and an Arrear component")
		cls.employee = frappe.db.sql_list(
			"""select e.name from tabEmployee e join `tabSalary Structure Assignment` s on s.employee = e.name
			where e.status = 'Active' and s.docstatus = 1 and e.relieving_date is null limit 1"""
		)
		if not cls.employee:
			raise unittest.SkipTest("No employee with a salary structure")
		cls.employee = cls.employee[0]
		cls.day = add_days(today(), 40)  # nothing real in that payroll

	def tearDown(self):
		frappe.set_user("Administrator")

	def _args(self, **values):
		return {"employee": self.employee, "salary_component": "Arrear", "amount": 125, "payroll_date": self.day, **values}

	def _count(self):
		return frappe.db.count("Additional Salary", {"employee": self.employee, "payroll_date": self.day})

	def test_arrears_need_a_reason_and_a_yes(self):
		before = self._count()
		with self.assertRaises(frappe.MandatoryError):
			add(**self._args())
		preview = add(**self._args(reason=REASON))
		self.assertFalse(preview["done"])
		self.assertEqual(preview["entry"]["reason"], REASON)
		self.assertEqual(self._count(), before)

	def test_every_salary_answer_carries_the_reason(self):
		entry = add(**self._args(reason=REASON, submit=True, confirm=True))["entry"]
		self.assertEqual(entry["status"], "Submitted")
		name = entry["additional_salary"]
		listed = salary.arrears(self.day, self.day, self.employee)
		self.assertEqual([(r["additional_salary"], r["reason"]) for r in listed["rows"] if r["additional_salary"] == name], [(name, REASON)])
		self.assertIn(REASON, [r["reason"] for r in hr.employee_profile(self.employee)["arrears_last_12_months"]["rows"]])
		found = core.find_records("Additional Salary", {"name": name}, fields=["name", "amount"])["rows"][0]
		self.assertEqual(found[_arrears.FIELD], REASON)
		self.assertEqual(core.get_record("Additional Salary", name)[_arrears.FIELD], REASON)

		slip = frappe.get_doc({"doctype": "Salary Slip", "name": "TEST-SLIP", "employee": self.employee})
		slip.db_insert()
		frappe.get_doc(
			{
				"doctype": "Salary Detail", "parent": slip.name, "parenttype": "Salary Slip", "parentfield": "earnings",
				"salary_component": "Arrear", "amount": 125, "additional_salary": name,
			}
		).db_insert()  # fmt: skip
		self.assertEqual([r["reason"] for r in core.get_record("Salary Slip", slip.name)["arrears_reasons"]], [REASON])

	def test_payroll_lists_arrears_without_a_reason_too(self):
		name = add(**self._args(reason=REASON, submit=True, confirm=True))["entry"]["additional_salary"]
		frappe.db.set_value("Additional Salary", name, _arrears.FIELD, None)
		company = frappe.db.get_value("Employee", self.employee, "company")
		day = frappe.utils.getdate(self.day)
		row = next(r for r in hr.payroll_data(day, day, [company])["arrears"]["rows"] if r["additional_salary"] == name)
		self.assertEqual(row["reason"], _arrears.NO_REASON)
		preview = salary.arrears_set_reason(name, REASON)
		self.assertFalse(preview["done"])
		self.assertEqual(salary.arrears_set_reason(name, REASON, confirm=True)["entry"]["reason"], REASON)

	def test_only_with_the_erp_permission(self):
		frappe.set_user("Guest")
		for call in (
			lambda: add(**self._args(reason=REASON, confirm=True)),
			lambda: salary.arrears(),
		):
			with self.assertRaises(frappe.PermissionError):
				call()
