"""Conversations from Raven, the company chat: project channels and the other groups.

Every project has its own Raven channel; people also create groups that belong to no project.

Who sees what:

* the CEO sees every project channel;
* everyone else sees only the project channels they are a member of in Raven, as in Raven itself;
* other groups follow Raven's own rule for everyone, the CEO included: private groups only for
  their members, public and open groups for the members of the workspace;
* direct messages are never read.

What looks stuck is found with simple rules: problem and chase words, @mentions the person has
not answered, the same person asking again, and project channels that went quiet. The rules only
narrow down what to read; Claude reads the messages and judges.
"""

import re
from collections import Counter, defaultdict
from datetime import timedelta
from urllib.parse import quote

import frappe
from frappe import _
from frappe.utils import cint, get_datetime, now_datetime, strip_html

from erp_ai.api import site
from erp_ai.api._base import (
	allowed_companies,
	allowed_toolsets,
	choice,
	date_range,
	doc_url,
	erp_url,
	match_projects,
	project_scope,
	resolve_companies,
	tool,
	user_roles,
)

# Roles that see every project channel, not only the ones they are a member of.
ALL_CHANNEL_ROLES = {"CEO"}

TEXT_LIMIT = 1500
PREVIEW_LIMIT = 200
QUIET_DAYS = 3
MAX_ISSUES_PER_PROJECT = 20

# Words that suggest something is waiting, missing, blocked or wrong (English as typed on site).
SIGNALS = {
	"waiting": r"waiting|still|pending|not yet|till now|until now|no (response|reply|update)|any update|kindly update|follow(ing)? up|remind|again",
	"material": r"not (received|delivered|supplied|arrived|reached)|shortage|short of|no material|out of stock|where is|where are",
	"urgent": r"urgent|asap|immediately|today itself|critical",
	"blocked": r"stuck|on hold|stopp?ed|cannot|can'?t|unable|not able|not working|failed|rejected|not approved",
	"problem": r"issue|problem|complain|leak|damage|dispute|mismatch|difference|wrong|mistake|delay",
}
SIGNALS = {name: re.compile(rf"\b({words})", re.IGNORECASE) for name, words in SIGNALS.items()}
# Daily site posts ("Today's activity ... 4 ppl") are routine, not asks.
DAILY_REPORT = re.compile(
	r"activit|\b(ppl|people|labou?rs?|manpower)\b\s*[-:=]*\s*\d|\d+\s*(ppl|people|labou?rs?)\b", re.IGNORECASE
)
MESSAGE_FIELDS = [
	"name",
	"channel_id",
	"owner",
	"creation",
	"content",
	"text",
	"message_type",
	"file",
	"is_bot_message",
	"bot",
	"is_reply",
	"linked_message",
	"link_doctype",
	"link_document",
]
PROJECT_FIELDS = [
	"name",
	"project_name",
	"custom_project_short_name",
	"status",
	"company",
	"percent_complete",
	"expected_end_date",
	"customer",
	"custom_project_engineer",
]


# ---------------------------------------------------------------- who sees which channel


def sees_all_channels(roles=None):
	return bool((roles or user_roles()) & ALL_CHANNEL_ROLES)


def _channels(company=None, project=None, status="open"):
	"""Project channels the user may read, each with its project (``channel.project``)."""
	companies = set(resolve_companies(company))
	filters = {"linked_doctype": "Project", "is_direct_message": 0, "is_thread": 0}
	if project:
		filters["linked_document"] = ["in", match_projects(project) or [""]]
	channels = frappe.get_all(
		"Raven Channel", filters=filters, fields=["name", "channel_name", "workspace", "linked_document"]
	)
	if not sees_all_channels():
		mine = set(
			frappe.get_all(
				"Raven Channel Member", filters={"user_id": frappe.session.user}, pluck="channel_id"
			)
		)
		channels = [c for c in channels if c.name in mine]
	fields = [f for f in PROJECT_FIELDS if f == "name" or frappe.db.has_column("Project", f)]
	projects = {
		p.name: p
		for p in frappe.get_all(
			"Project", filters={"name": ["in", [c.linked_document for c in channels] or [""]]}, fields=fields
		)
	}
	wanted = {"open": {"Open"}, "completed": {"Completed"}, "all": None}[status]
	out = []
	for c in channels:
		p = projects.get(c.linked_document)
		if not p or p.company not in companies or (wanted and p.status not in wanted):
			continue
		c.project = p
		c.label = f"{p.name} - {p.get('custom_project_short_name') or p.project_name or ''}".rstrip(" -")
		out.append(c)
	return sorted(out, key=lambda c: c.linked_document)


def _one_channel(project):
	channels = _channels(None, project, "all")
	if not channels:
		frappe.throw(_("No Raven project channel matching '{0}' that you can read.").format(project))
	if len(channels) > 1:
		frappe.throw(
			_("'{0}' matches several projects: {1}. Use the project ID.").format(
				project, "; ".join(c.label for c in channels[:10])
			)
		)
	return channels[0]


def _groups():
	"""Raven groups not linked to a project that the user can open in Raven itself."""
	from raven.permissions import channel_has_permission

	groups = frappe.get_all(
		"Raven Channel",
		filters={"is_direct_message": 0, "is_self_message": 0, "is_thread": 0, "is_archived": 0},
		fields=["name", "channel_name", "workspace", "type", "linked_doctype", "channel_description"],
		order_by="channel_name asc",
	)
	return [
		g
		for g in groups
		if g.linked_doctype != "Project"
		and channel_has_permission(
			frappe.get_cached_doc("Raven Channel", g.name), frappe.session.user, "read"
		)
	]


def _one_group(group):
	needle = (group or "").strip().lstrip("#").lower()
	groups = _groups() if needle else []
	found = [g for g in groups if needle in (g.name.lower(), g.channel_name.lower())] or [
		g for g in groups if needle in g.channel_name.lower()
	]
	if not found:
		frappe.throw(_("No Raven group matching '{0}' that you can read.").format(group))
	if len(found) > 1:
		frappe.throw(
			_("'{0}' matches several groups: {1}. Use the group ID.").format(
				group, "; ".join(f"{g.channel_name} ({g.name})" for g in found[:10])
			)
		)
	return found[0]


# ---------------------------------------------------------------- messages


def raven_url(workspace, channel, message=None, thread=None):
	"""Link that opens a channel, a message or a thread in Raven."""
	if not workspace:
		return f"{erp_url()}/raven"
	base = f"{erp_url()}/raven/{quote(workspace, safe='')}"
	if thread:
		return f"{base}/threads/{quote(thread, safe='')}" + (
			f"?message_id={quote(message)}" if message else ""
		)
	return f"{base}/{quote(channel, safe='')}" + (f"?message_id={quote(message)}" if message else "")


def _plain(m):
	text = (m.content or strip_html(m.text or "")).strip()
	text = re.sub(r"\n{3,}", "\n\n", text)
	if m.message_type in ("File", "Image"):
		name = (m.file or "").rsplit("/", 1)[-1]
		return f"[{m.message_type.lower()}: {name}] {text}".strip()
	if m.message_type == "Poll":
		return f"[poll] {text}"
	return text


def _load(channels, since, until):
	"""Messages of these channels and their threads between two datetimes, oldest first.

	Each message gets ``channel`` (the project channel), ``thread`` (thread ID or None),
	``sender`` (full name), ``plain`` (text), ``mentions`` (users) and ``human``.
	"""
	by_name = {c.name: c for c in channels}
	if not by_name:
		return []
	thread_of = {}
	for t in frappe.get_all(
		"Raven Message",
		filters={"channel_id": ["in", list(by_name)], "is_thread": 1},
		fields=["name", "channel_id"],
	):
		thread_of[t.name] = t.channel_id
	rows = frappe.get_all(
		"Raven Message",
		filters={
			"channel_id": ["in", [*by_name, *thread_of]],
			"creation": ["between", [str(since), str(until)]],
		},
		fields=MESSAGE_FIELDS,
		order_by="creation asc",
	)
	mentions = defaultdict(list)
	if rows:
		for r in frappe.get_all(
			"Raven Mention",
			filters={"parenttype": "Raven Message", "parent": ["in", [m.name for m in rows]]},
			fields=["parent", "user"],
		):
			mentions[r.parent].append(r.user)
	names = _full_names(
		{m.owner for m in rows} | {m.bot for m in rows if m.bot} | {u for v in mentions.values() for u in v}
	)
	for m in rows:
		m.thread = m.channel_id if m.channel_id in thread_of else None
		m.channel = by_name[thread_of.get(m.channel_id, m.channel_id)]
		m.human = not m.is_bot_message and m.message_type != "System"
		m.sender = names.get(m.bot if m.is_bot_message and m.bot else m.owner) or m.owner
		m.plain = _plain(m)
		m.mentions = list(dict.fromkeys(mentions.get(m.name, [])))
		m.names = names
	loaded = {m.name: m for m in rows}
	for m in rows:
		if m.is_reply and m.linked_message in loaded:
			replied = loaded[m.linked_message]
			m.reply_to = f"{replied.sender}: {replied.plain[:PREVIEW_LIMIT]}"
		elif m.is_reply:
			m.reply_to = m.linked_message
	return rows


def _full_names(users):
	users = [u for u in users if u]
	if not users:
		return {}
	return {
		r.name: r.full_name
		for r in frappe.get_all("Raven User", filters={"name": ["in", users]}, fields=["name", "full_name"])
	}


def _row(m, text_limit=TEXT_LIMIT):
	out = {
		"at": str(m.creation)[:16],
		"from": m.sender,
		"text": m.plain[:text_limit] + ("…" if len(m.plain) > text_limit else ""),
		"url": raven_url(m.channel.workspace, m.channel.name, m.name, m.thread),
	}
	if m.thread:
		out["in_thread"] = True
	if m.mentions:
		out["mentions"] = [m.names.get(u, u) for u in m.mentions]
	if m.get("reply_to"):
		out["reply_to"] = m.reply_to
	if m.file:
		out["file"] = f"{erp_url()}{m.file}" if m.file.startswith("/") else m.file
	if m.link_doctype and m.link_document:
		out["document"] = {
			"doctype": m.link_doctype,
			"name": m.link_document,
			"url": doc_url(m.link_doctype, m.link_document),
		}
	if not m.human:
		out["bot"] = True
	return out


def _last_human_messages(channels):
	"""Latest message by a person in each channel (any date): {channel: (creation, owner)}."""
	if not channels:
		return {}
	rows = frappe.db.sql(
		"""
		select m.channel_id, m.creation, m.owner
		from `tabRaven Message` m
		join (
			select channel_id, max(creation) as last
			from `tabRaven Message`
			where channel_id in %(channels)s and is_bot_message = 0 and message_type != 'System'
			group by channel_id
		) latest on latest.channel_id = m.channel_id and latest.last = m.creation
		""",
		{"channels": tuple(c.name for c in channels)},
		as_dict=True,
	)
	return {r.channel_id: (r.creation, r.owner) for r in rows}


# ---------------------------------------------------------------- what looks stuck


def is_daily_report(text):
	return bool(DAILY_REPORT.search(text or ""))


def signals_in(text):
	return [name for name, pattern in SIGNALS.items() if pattern.search(text or "")]


def find_issues(messages, now=None):
	"""Messages that look like a problem, an open ask or a chase, newest concern first.

	An ask is "waiting on" a person it @mentions until that person writes in the channel (or its
	threads) afterwards. A chase is the same person raising it again with the same people.
	"""
	now = now or now_datetime()
	posts = defaultdict(list)  # channel -> [(time, user)] of people's messages
	for m in messages:
		if m.human:
			posts[m.channel.name].append((get_datetime(m.creation), m.owner))

	issues = []
	for m in messages:
		if not m.human or m.message_type != "Text" or is_daily_report(m.plain):
			continue
		found = signals_in(m.plain)
		asks = "?" in m.plain
		targets = [u for u in m.mentions if u != m.owner]
		if not ((found and (targets or asks or len(found) > 1)) or (asks and targets)):
			continue
		at = get_datetime(m.creation)
		answered = {user for t, user in posts[m.channel.name] if t > at}
		waiting = [u for u in targets if u not in answered]
		issues.append(
			frappe._dict(
				message=m,
				at=at,
				signals=found + (["question"] if asks else []),
				targets=set(targets),
				waiting=waiting,
				later_messages=sum(1 for t, _user in posts[m.channel.name] if t > at),
			)
		)

	for issue in issues:
		issue.raised_again = sum(
			1
			for other in issues
			if other.message.channel.name == issue.message.channel.name
			and other.message.owner == issue.message.owner
			and other.at > issue.at
			and other.targets & issue.targets
		)
	# An ask raised again later is represented by the latest one.
	latest = [i for i in issues if not i.raised_again]
	for issue in latest:
		issue.times_raised = 1 + sum(
			1
			for other in issues
			if other is not issue
			and other.message.channel.name == issue.message.channel.name
			and other.message.owner == issue.message.owner
			and other.at < issue.at
			and other.targets & issue.targets
		)
		issue.score = (
			len(issue.signals)
			+ (3 if issue.waiting else 0)
			+ 2 * (issue.times_raised - 1)
			+ (2 if "urgent" in issue.signals else 0)
		)
		issue.hours_open = round((now - issue.at).total_seconds() / 3600, 1)
	return sorted(latest, key=lambda i: (-i.score, i.at))


def _issue_row(issue):
	m = issue.message
	row = _row(m)
	row["signals"] = issue.signals
	if issue.waiting:
		row["waiting_on"] = [m.names.get(u, u) for u in issue.waiting]
		row["hours_without_answer"] = issue.hours_open
	if issue.times_raised > 1:
		row["times_raised"] = issue.times_raised
	row["messages_after"] = issue.later_messages
	return row


# ---------------------------------------------------------------- tools


def _window(days, default):
	days = min(max(cint(days) or default, 1), 90)
	now = now_datetime()
	return days, now - timedelta(days=days), now


def _project_info(channel):
	p = channel.project
	engineer = p.get("custom_project_engineer")
	return {
		"project": channel.label,
		"status": p.status,
		"company": p.company,
		"percent_complete": p.get("percent_complete"),
		"expected_end_date": str(p.expected_end_date) if p.get("expected_end_date") else None,
		"customer": p.get("customer"),
		"project_engineer": frappe.db.get_value("Employee", engineer, "employee_name") if engineer else None,
		"url": doc_url("Project", p.name),
		"channel": channel.channel_name,
		"channel_url": raven_url(channel.workspace, channel.name),
	}


def _days_quiet(last, now):
	return (now.date() - get_datetime(last[0]).date()).days if last else None


@tool("raven")
def project_channels(company=None, project=None, status="open", days=7, sort="attention", limit=100):
	"""Project channels the user can read, with activity and stuck signals over the last N days."""
	status = "all" if project else choice(status, ["open", "completed", "all"], "open")
	sort = choice(sort, ["attention", "activity", "quiet", "project"], "attention")
	days, since, now = _window(days, 7)
	channels = _channels(company, project, status)
	messages = _load(channels, since, now)
	human = defaultdict(list)
	for m in messages:
		if m.human:
			human[m.channel.name].append(m)
	issues = defaultdict(list)
	for issue in find_issues(messages, now):
		issues[issue.message.channel.name].append(issue)
	last = _last_human_messages(channels)
	names = _full_names({owner for _t, owner in last.values()})

	rows = []
	for c in channels:
		posts = human[c.name]
		reports = [m for m in posts if is_daily_report(m.plain)]
		latest = posts[-1] if posts else None
		rows.append(
			{
				"project": c.label,
				"status": c.project.status,
				"company": c.project.company,
				"messages": len(posts),
				"people": len({m.owner for m in posts}),
				"daily_reports": len(reports),
				"last_daily_report": str(reports[-1].creation)[:10] if reports else None,
				"days_quiet": _days_quiet(last.get(c.name), now),
				"last_message": {
					"at": str(last[c.name][0])[:16],
					"from": names.get(last[c.name][1], last[c.name][1]),
					**({"text": latest.plain[:PREVIEW_LIMIT], "url": _row(latest)["url"]} if latest else {}),
				}
				if c.name in last
				else None,
				"flagged": len(issues[c.name]),
				"waiting_on_someone": sum(1 for i in issues[c.name] if i.waiting),
				"channel_url": raven_url(c.workspace, c.name),
				"project_url": doc_url("Project", c.linked_document),
			}
		)
	order = {
		"attention": lambda r: (-r["waiting_on_someone"], -r["flagged"], -(r["days_quiet"] or 0)),
		"activity": lambda r: -r["messages"],
		"quiet": lambda r: -(r["days_quiet"] if r["days_quiet"] is not None else 9999),
		"project": lambda r: r["project"],
	}[sort]
	rows.sort(key=order)
	limit = min(cint(limit) or 100, 500)
	return {
		"from": str(since)[:16],
		"to": str(now)[:16],
		"sees_all_project_channels": sees_all_channels(),
		"channels_total": len(rows),
		"summary": {
			"active_channels": sum(1 for r in rows if r["messages"]),
			"messages": sum(r["messages"] for r in rows),
			"flagged": sum(r["flagged"] for r in rows),
			"waiting_on_someone": sum(r["waiting_on_someone"] for r in rows),
			f"quiet_{QUIET_DAYS}_days_or_more": sum(
				1 for r in rows if r["days_quiet"] is None or r["days_quiet"] >= QUIET_DAYS
			),
		},
		"channels": rows[:limit],
		"truncated": len(rows) > limit,
		"notes": _notes(),
	}


@tool("raven")
def project_issues(project=None, company=None, days=14, limit=100):
	"""What looks stuck in project channels: open asks nobody answered, repeated chases, problems, quiet channels."""
	return issues_data(project, company, days, limit)


def issues_data(project=None, company=None, days=14, limit=100):
	days, since, now = _window(days, 14)
	channels = _channels(company, project, "all" if project else "open")
	messages = _load(channels, since, now)
	grouped = defaultdict(list)
	for issue in find_issues(messages, now):
		grouped[issue.message.channel.name].append(issue)

	projects = []
	for c in channels:
		found = grouped.get(c.name)
		if not found:
			continue
		projects.append(
			{
				"project": c.label,
				"channel_url": raven_url(c.workspace, c.name),
				"flagged": len(found),
				"waiting_on_someone": sum(1 for i in found if i.waiting),
				"issues": [_issue_row(i) for i in found[:MAX_ISSUES_PER_PROJECT]],
				"more_issues": max(len(found) - MAX_ISSUES_PER_PROJECT, 0),
			}
		)
	projects.sort(key=lambda p: (-p["waiting_on_someone"], -p["flagged"]))
	limit = min(cint(limit) or 100, 500)

	out = {
		"from": str(since)[:16],
		"to": str(now)[:16],
		"projects_scanned": len(channels),
		"summary": {
			"projects_with_issues": len(projects),
			"flagged": sum(p["flagged"] for p in projects),
			"waiting_on_someone": sum(p["waiting_on_someone"] for p in projects),
		},
		"projects": projects[:limit],
		"truncated": len(projects) > limit,
		"notes": _notes(),
	}
	if not project:
		last = _last_human_messages(channels)
		out["quiet_projects"] = [
			{
				"project": c.label,
				"days_quiet": _days_quiet(last.get(c.name), now),
				"channel_url": raven_url(c.workspace, c.name),
			}
			for c in channels
			if c.name not in last or _days_quiet(last[c.name], now) >= QUIET_DAYS
		]
		out["quiet_projects"].sort(key=lambda r: -(r["days_quiet"] if r["days_quiet"] is not None else 9999))
	return out


@tool("raven")
def project_messages(
	project, from_date=None, to_date=None, search=None, sender=None, include_bots=False, limit=200
):
	"""Read one project's Raven channel (with thread replies) for a period, default the last 3 days."""
	channel = _one_channel(project)
	return {
		"project": channel.label,
		**_conversation(channel, from_date, to_date, search, sender, include_bots, limit),
	}


@tool("raven")
def group_channels(search=None, days=7, limit=100):
	"""Raven groups not linked to a project that the user can read, with activity over the last N days."""
	days, since, now = _window(days, 7)
	groups = _groups()
	if search:
		groups = [g for g in groups if search.strip().lower() in g.channel_name.lower()]
	human = defaultdict(list)
	for m in _load(groups, since, now):
		if m.human:
			human[m.channel.name].append(m)
	last = _last_human_messages(groups)
	names = _full_names({owner for _t, owner in last.values()})
	rows = []
	for g in groups:
		at, owner = last.get(g.name) or (None, None)
		rows.append(
			{
				"group": g.channel_name,
				"group_id": g.name,
				"type": g.type,
				"description": g.channel_description,
				"messages": len(human[g.name]),
				"people": len({m.owner for m in human[g.name]}),
				"days_quiet": _days_quiet(last.get(g.name), now),
				"last_message": {"at": str(at)[:16], "from": names.get(owner, owner)} if at else None,
				"channel_url": raven_url(g.workspace, g.name),
			}
		)
	rows.sort(key=lambda r: -r["messages"])
	limit = min(cint(limit) or 100, 500)
	return {
		"from": str(since)[:16],
		"to": str(now)[:16],
		"groups_total": len(rows),
		"groups": rows[:limit],
		"truncated": len(rows) > limit,
		"notes": [
			"Private groups are listed only for their members, the CEO included. Project channels are in project_channels. Archived groups and direct messages are left out."
		],
	}


@tool("raven")
def group_messages(
	group, from_date=None, to_date=None, search=None, sender=None, include_bots=False, limit=200
):
	"""Read one Raven group that is not linked to a project, for a period, default the last 3 days."""
	channel = _one_group(group)
	return {
		"group": channel.channel_name,
		"group_id": channel.name,
		**_conversation(channel, from_date, to_date, search, sender, include_bots, limit),
	}


def _conversation(channel, from_date, to_date, search, sender, include_bots, limit):
	from_d, to_d = date_range(from_date, to_date, default_days=2)
	messages = _load([channel], f"{from_d} 00:00:00", f"{to_d} 23:59:59.999999")
	if not cint(include_bots):
		messages = [m for m in messages if m.human]
	if search:
		messages = [m for m in messages if search.lower() in m.plain.lower()]
	if sender:
		needle = sender.lower()
		messages = [m for m in messages if needle in m.sender.lower() or needle in m.owner.lower()]
	limit = min(cint(limit) or 200, 500)
	return {
		"channel_url": raven_url(channel.workspace, channel.name),
		"from_date": str(from_d),
		"to_date": str(to_d),
		"total_rows": len(messages),
		"truncated": len(messages) > limit,
		"messages": [_row(m) for m in messages[-limit:]],
		"notes": ["Oldest first. When truncated, the newest messages are kept."]
		if len(messages) > limit
		else [],
	}


@tool("raven")
def project_update(project, days=7):
	"""One project's picture: status, chat activity, daily reports, what looks stuck, recent messages, and DPRs and manpower when the user may see them."""
	channel = _one_channel(project)
	days, since, now = _window(days, 7)
	messages = _load([channel], since, now)
	human = [m for m in messages if m.human]
	reports = [m for m in human if is_daily_report(m.plain)]
	issues = find_issues(messages, now)
	last = _last_human_messages([channel]).get(channel.name)

	out = {
		"project": _project_info(channel),
		"from": str(since)[:16],
		"to": str(now)[:16],
		"chat": {
			"messages": len(human),
			"by_person": [
				{"name": name, "messages": n} for name, n in Counter(m.sender for m in human).most_common(10)
			],
			"days_quiet": _days_quiet(last, now),
			"bot_notifications": len(messages) - len(human),
		},
		"daily_reports": {
			"count": len(reports),
			"days_with_report": sorted({str(m.creation)[:10] for m in reports}),
			"latest": [_row(m) for m in reports[-3:]],
		},
		"issues": [_issue_row(i) for i in issues[:MAX_ISSUES_PER_PROJECT]],
		"more_issues": max(len(issues) - MAX_ISSUES_PER_PROJECT, 0),
		"recent_messages": [_row(m, 600) for m in human[-40:]],
		"notes": _notes(),
	}
	out["erp"] = _erp_side(channel.project, since.date(), now.date())
	return out


def _erp_side(project, from_d, to_d):
	"""DPRs and manpower for the project, only for users whose roles and project scope allow them."""
	scope = project_scope()
	if "site" not in allowed_toolsets() or project.company not in allowed_companies():
		return {"note": "Your ERP roles do not include site reports."}
	if scope is not None and project.name not in scope:
		return {"note": "This project is outside your ERP project access."}
	out = {}
	try:
		dpr = site.dpr_summary_data(
			from_d, to_d, [project.company], [project.name], "date", None, "work_date", 0
		)
		out["dprs"] = {k: dpr.get(k) for k in ("totals", "groups", "open_in_erp")}
		people = site.manpower_data(from_d, to_d, [project.company], [project.name], "date")
		out["manpower"] = {k: people.get(k) for k in ("totals", "groups", "open_in_erp")}
	except Exception as e:
		frappe.log_error(title="erp_ai project_update: ERP section failed")
		out["error"] = str(e)[:300]
	return out


def _notes():
	return [
		"Flags come from keyword rules (problem, chase and urgency words, @mentions not answered yet): read the message before calling it stuck.",
		"waiting_on = people @mentioned who have not written in the channel since.",
		"CEO sees all project channels; everyone else only the project channels they are a member of. Direct messages are never read.",
	]
