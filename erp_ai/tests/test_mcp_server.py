import inspect
import re
from pathlib import Path

from frappe.tests import UnitTestCase

from erp_ai import mcp_server
from erp_ai.api import _base

DESKTOP_TOOLS = Path(__file__).parents[2] / "mcp" / "mrg-erp-connector" / "server" / "tools.js"


class TestMcpServer(UnitTestCase):
	def test_web_and_desktop_offer_the_same_tools(self):
		source = DESKTOP_TOOLS.read_text()
		desktop = dict(re.findall(r'name: "(\w+)",\s*toolset: "(\w+)"', source))
		web = {t["name"]: t["toolset"] for t in mcp_server.TOOLS}
		self.assertTrue(desktop, "could not read tool names from tools.js")
		self.assertEqual(web, desktop)

	def test_tool_schemas_match_python_signatures(self):
		for t in mcp_server.TOOLS:
			self.assertIn(t["toolset"], _base.TOOLSETS, t["name"])
			params = inspect.signature(t["fn"]).parameters
			for prop in t["properties"]:
				self.assertIn(prop, params, f"{t['name']}: {prop} is not an argument")
			for prop in t.get("required") or []:
				self.assertIn(prop, t["properties"], t["name"])

	def test_tool_definition_is_read_only(self):
		d = mcp_server._tool_definition(mcp_server.TOOLS_BY_NAME["get_record"])
		self.assertTrue(d["annotations"]["readOnlyHint"])
		self.assertFalse(d["inputSchema"]["additionalProperties"])
		self.assertEqual(d["inputSchema"]["required"], ["doctype", "name"])

	def test_unknown_method_and_notifications(self):
		self.assertIsNone(mcp_server._dispatch({"jsonrpc": "2.0", "method": "notifications/initialized"}))
		out = mcp_server._dispatch({"jsonrpc": "2.0", "id": 7, "method": "nope"})
		self.assertEqual(out["error"]["code"], -32601)
