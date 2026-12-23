from datetime import datetime
from unittest.mock import patch

import frappe
from frappe.tests import UnitTestCase

from erp_ai.api import raven

CHANNEL = frappe._dict(name="Raven-1186-arady", workspace="Raven")
NAMES = {"ceo@x": "FARAAZ", "eng@x": "IBRAHIM", "store@x": "JUNAID", "site@x": "AMAIR"}


def _msg(at, owner, text, mentions=(), human=True, message_type="Text"):
	return frappe._dict(
		name=f"m{at}",
		creation=datetime(2026, 11, 28, at),
		owner=owner,
		plain=text,
		mentions=list(mentions),
		human=human,
		message_type=message_type,
		channel=CHANNEL,
		thread=None,
		sender=NAMES.get(owner, owner),
		names=NAMES,
		file=None,
		link_doctype=None,
	)


class TestRavenRules(UnitTestCase):
	def test_daily_reports_are_recognised(self):
		self.assertTrue(raven.is_daily_report("Today's activity at site 1- Top coat cl-30 with 05 supply"))
		self.assertTrue(raven.is_daily_report("28-11-2026 A-32 SLOPING 04 PPL"))
		self.assertTrue(raven.is_daily_report("Working Activity 26.11.26 Wet Area = 02 People"))
		self.assertFalse(raven.is_daily_report("@AMAIR where is the insulation board ???"))

	def test_signals(self):
		self.assertIn("material", raven.signals_in("where is the insulation board"))
		self.assertIn("waiting", raven.signals_in("Am still waiting for your clarification"))
		self.assertIn("urgent", raven.signals_in("close this site asap"))
		self.assertEqual(raven.signals_in("Ok sir"), [])

	def test_unanswered_mention_is_waiting_until_that_person_writes(self):
		messages = [
			_msg(9, "eng@x", "@AMAIR where is the insulation board ???", ["site@x"]),
			_msg(10, "store@x", "Ok sir"),
		]
		issues = raven.find_issues(messages, now=datetime(2026, 11, 28, 15))
		self.assertEqual(len(issues), 1)
		self.assertEqual(issues[0].waiting, ["site@x"])
		self.assertEqual(issues[0].hours_open, 6.0)

		messages.append(_msg(11, "site@x", "Sent today"))
		self.assertEqual(raven.find_issues(messages, now=datetime(2026, 11, 28, 15))[0].waiting, [])

	def test_repeated_ask_is_counted_once_as_raised_again(self):
		messages = [
			_msg(8, "ceo@x", "@JUNAID arrange the insulation board asap", ["store@x"]),
			_msg(12, "ceo@x", "@JUNAID still waiting for the board, urgent", ["store@x"]),
		]
		issues = raven.find_issues(messages, now=datetime(2026, 11, 28, 15))
		self.assertEqual(len(issues), 1)
		self.assertEqual(issues[0].times_raised, 2)
		self.assertEqual(issues[0].message.name, "m12")

	def test_routine_messages_are_not_flagged(self):
		messages = [
			_msg(8, "eng@x", "Today's activity: membrane 4 ppl, please note @FARAAZ", ["ceo@x"]),
			_msg(9, "eng@x", "Noted sir"),
			_msg(10, "eng@x", "PO approved", human=False),
			_msg(11, "eng@x", "[image: site.jpg] issue at roof", message_type="Image"),
		]
		self.assertEqual(raven.find_issues(messages, now=datetime(2026, 11, 28, 15)), [])

	def test_links(self):
		with patch.object(raven, "erp_url", return_value="https://erp.x"):
			self.assertEqual(raven.raven_url("Raven", "Raven-1186"), "https://erp.x/raven/Raven/Raven-1186")
			self.assertEqual(
				raven.raven_url("Raven", "Raven-1186", "abc"),
				"https://erp.x/raven/Raven/Raven-1186?message_id=abc",
			)
			self.assertEqual(
				raven.raven_url("Raven", "Raven-1186", "abc", "thr1"),
				"https://erp.x/raven/Raven/threads/thr1?message_id=abc",
			)
			self.assertEqual(raven.raven_url(None, "Raven-1186"), "https://erp.x/raven")

	def test_only_ceo_sees_every_channel(self):
		self.assertTrue(raven.sees_all_channels({"CEO", "AI Assistant User"}))
		self.assertFalse(raven.sees_all_channels({"System Manager", "Projects Manager"}))

	def test_non_members_only_see_their_own_channels(self):
		channels = [
			frappe._dict(name="A", channel_name="1186-A", workspace="Raven", linked_document="1186"),
			frappe._dict(name="B", channel_name="1188-B", workspace="Raven", linked_document="1188"),
		]
		projects = [
			frappe._dict(name="1186", project_name="A", status="Open", company="MRG"),
			frappe._dict(name="1188", project_name="B", status="Open", company="MRG"),
		]

		def get_all(doctype, **kwargs):
			return {"Raven Channel": channels, "Raven Channel Member": ["B"], "Project": projects}[doctype]

		with (
			patch.object(raven, "resolve_companies", return_value=["MRG"]),
			patch.object(raven, "user_roles", return_value={"AI Assistant User", "System Manager"}),
			patch.object(frappe, "get_all", side_effect=get_all),
			patch.object(frappe.db, "has_column", return_value=False),
		):
			self.assertEqual([c.name for c in raven._channels()], ["B"])
		with (
			patch.object(raven, "resolve_companies", return_value=["MRG"]),
			patch.object(raven, "user_roles", return_value={"AI Assistant User", "CEO"}),
			patch.object(frappe, "get_all", side_effect=get_all),
			patch.object(frappe.db, "has_column", return_value=False),
		):
			self.assertEqual([c.name for c in raven._channels()], ["A", "B"])


class TestRavenGroups(UnitTestCase):
	"""Groups not linked to a project: same access as in Raven, with no CEO exception."""

	def _groups(self, readable):
		rows = [
			frappe._dict(name="g1", channel_name="Accounts", linked_doctype=None),
			frappe._dict(name="g2", channel_name="Accounts Payable", linked_doctype=None),
			frappe._dict(name="g3", channel_name="Private", linked_doctype=None),
			frappe._dict(name="p1", channel_name="1186-A", linked_doctype="Project"),
		]
		return (
			patch.object(frappe, "get_all", return_value=rows),
			patch.object(frappe, "get_cached_doc", side_effect=lambda _dt, name: frappe._dict(name=name)),
			patch(
				"raven.permissions.channel_has_permission",
				side_effect=lambda doc, user, ptype: doc.name in readable,
			),
			patch.object(raven, "user_roles", return_value={"AI Assistant User", "CEO"}),
		)

	def test_only_groups_raven_allows_and_no_project_channels(self):
		a, b, c, d = self._groups({"g1", "g2", "p1"})
		with a as get_all, b, c, d:
			self.assertEqual([g.name for g in raven._groups()], ["g1", "g2"])
			self.assertEqual(get_all.call_args.kwargs["filters"]["is_direct_message"], 0)

	def test_group_is_found_by_exact_name_part_or_id(self):
		a, b, c, d = self._groups({"g1", "g2"})
		with a, b, c, d:
			self.assertEqual(raven._one_group("accounts").name, "g1")
			self.assertEqual(raven._one_group("payable").name, "g2")
			self.assertEqual(raven._one_group("g2").name, "g2")
			for bad in ("acc", "Private", "1186-A", ""):
				self.assertRaises(frappe.ValidationError, raven._one_group, bad)
