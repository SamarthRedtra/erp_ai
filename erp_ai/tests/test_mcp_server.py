import inspect
import re
from pathlib import Path
from unittest.mock import patch

from frappe.tests import UnitTestCase

from erp_ai import mcp_server
from erp_ai.api import _base

DESKTOP_TOOLS = Path(__file__).parents[2] / "mcp" / "mrg-erp-connector" / "server" / "tools.js"


class TestMcpServer(UnitTestCase):
	def _desktop(self):
		tools, prompts = DESKTOP_TOOLS.read_text().split("export const PROMPTS", 1)
		pattern = r'name: "(\w+)",\s*toolset: "(\w+)"'
		return dict(re.findall(pattern, tools)), dict(re.findall(pattern, prompts))

	def test_web_and_desktop_offer_the_same_tools(self):
		desktop, _prompts = self._desktop()
		web = {t["name"]: t["toolset"] for t in mcp_server.TOOLS}
		self.assertTrue(desktop, "could not read tool names from tools.js")
		self.assertEqual(web, desktop)

	def test_web_and_desktop_offer_the_same_prompts(self):
		_tools, desktop = self._desktop()
		self.assertEqual({p["name"]: p["toolset"] for p in mcp_server.PROMPTS}, desktop)
		for p in mcp_server.PROMPTS:
			self.assertIn(p["toolset"], _base.TOOLSETS)
			placeholders = set(re.findall(r"{(\w+)}", p["text"]))
			self.assertEqual(placeholders, {a["name"] for a in p["arguments"]}, p["name"])

	def test_prompts_list_and_get(self):
		with patch.object(mcp_server, "allowed_toolsets", return_value=["core", "raven"]):
			listed = mcp_server._dispatch({"jsonrpc": "2.0", "id": 1, "method": "prompts/list"})
			self.assertEqual(
				{p["name"] for p in listed["result"]["prompts"]}, {"project_update", "stuck_projects"}
			)
			got = mcp_server._dispatch(
				{
					"jsonrpc": "2.0",
					"id": 2,
					"method": "prompts/get",
					"params": {"name": "project_update", "arguments": {"project": "1188"}},
				}
			)
			text = got["result"]["messages"][0]["content"]["text"]
			self.assertIn("project 1188 for the last 7 days", text)
			missing = mcp_server._dispatch(
				{"jsonrpc": "2.0", "id": 3, "method": "prompts/get", "params": {"name": "project_update"}}
			)
			self.assertEqual(missing["error"]["code"], -32602)
		with patch.object(mcp_server, "allowed_toolsets", return_value=["core"]):
			listed = mcp_server._dispatch({"jsonrpc": "2.0", "id": 4, "method": "prompts/list"})
			self.assertEqual(listed["result"]["prompts"], [])
			refused = mcp_server._dispatch(
				{"jsonrpc": "2.0", "id": 5, "method": "prompts/get", "params": {"name": "stuck_projects"}}
			)
			self.assertEqual(refused["error"]["code"], -32602)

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

	def test_only_ai_employee_controls_are_not_read_only(self):
		writes = {t["name"] for t in mcp_server.TOOLS if not mcp_server._tool_definition(t)["annotations"]["readOnlyHint"]}
		self.assertEqual(writes, {"dpr_bot_settings", "ai_employee_run", "ai_employee_resolve"})
		self.assertEqual({mcp_server.TOOLS_BY_NAME[n]["toolset"] for n in writes}, {"ai_team"})

	def test_ai_team_report_prompt(self):
		with patch.object(mcp_server, "allowed_toolsets", return_value=["core", "ai_team"]):
			got = mcp_server._dispatch(
				{"jsonrpc": "2.0", "id": 10, "method": "prompts/get", "params": {"name": "ai_team_report"}}
			)
			self.assertIn("AI team report for today", got["result"]["messages"][0]["content"]["text"])

	def test_dpr_followup_prompt(self):
		with patch.object(mcp_server, "allowed_toolsets", return_value=["core", "site"]):
			got = mcp_server._dispatch(
				{"jsonrpc": "2.0", "id": 9, "method": "prompts/get", "params": {"name": "dpr_followup"}}
			)
			self.assertIn("site reports for today", got["result"]["messages"][0]["content"]["text"])

	def test_unknown_method_and_notifications(self):
		self.assertIsNone(mcp_server._dispatch({"jsonrpc": "2.0", "method": "notifications/initialized"}))
		out = mcp_server._dispatch({"jsonrpc": "2.0", "id": 7, "method": "nope"})
		self.assertEqual(out["error"]["code"], -32601)
