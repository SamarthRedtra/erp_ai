# Copyright (c) 2026, samarth.upare@redtra.com and contributors
# For license information, please see license.txt

import frappe
from frappe.model.document import Document
from frappe.query_builder import Interval
from frappe.query_builder.functions import Now


class MCPRequestLog(Document):
	"""One row per connector call: who asked, which tool, arguments, rows returned, duration."""

	@staticmethod
	def clear_old_logs(days=180):
		table = frappe.qb.DocType("MCP Request Log")
		frappe.db.delete(table, filters=(table.creation < (Now() - Interval(days=days))))
