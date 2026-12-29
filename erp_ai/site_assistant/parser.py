"""Reads "AI show documents expired", "AI manpower yesterday", "AI stock cement" ..."""

import re

import frappe
from frappe.utils import add_days, get_first_day, getdate, today

PREFIX = re.compile(r"^\s*[@/]?ai\b[\s:,.!-]*", re.IGNORECASE)
# "AI is ...", "AI will ...": people talking about AI, not asking the bot.
NOT_A_COMMAND = re.compile(
	r"^(is|are|was|were|will|can|could|has|have|had|does|did|and|or|in|generated|based|tools?|bots?)\b", re.IGNORECASE
)
ASKING = re.compile(r"^(show|list|give|get|send|help|tell|check)\b", re.IGNORECASE)
MAX_EXTRA_WORDS = 5

# Checked in this order: the first command with a matching keyword wins.
KEYWORDS = {
	"help": r"help|commands?|options?|menu",
	"missing": r"(missing|pending|not submitted|no) (dprs?|site reports?|daily reports?|reports?)|(dprs?|reports?) (missing|pending|not submitted)",
	"fill": r"(fill|add|enter|start|open|create|new)( in| up)?(\s+(the|a|an|my|our|new))*\s+(dpr|site report|daily report)|^\s*(the |my )?dpr",
	"documents": r"documents?|docs?|papers|visas?|passports?|emirates ids?|eids?|(medical |health )?insurances?|(driving )?licen[cs]es?|expired|expir(y|ing|es)",
	"attendance": r"attendance|absent(ees?)?|on leave|leaves?",
	"approvals": r"approvals?|to approve",
	"lpo": r"lpos?|purchase orders?|deliver(y|ies)|incoming|on the way|(pending|awaited) materials?|materials? (pending|awaited|not received)",
	"stock": r"stocks?|balance|available|warehouse|in store",
	"material": r"materials?|consumption|consumed|issued",
	"report": r"(site |daily )+reports?|reports?",
	"issues": r"issues?|problems?|stuck|blockers?|blocked",
	"work": r"work( done)?|dprs?|progress|activit(y|ies)",
	"roster": r"manpower|roster|workers?|labou?rs?|who is (on|at) site|on site|headcount",
	"project": r"projects?|team|contacts?|engineers?|status|summary|details?",
}
KEYWORDS = {k: re.compile(rf"\b({v})\b", re.IGNORECASE) for k, v in KEYWORDS.items()}
DOCUMENT_WORDS = {
	"visa": r"visas?",
	"emirates_id": r"emirates ids?|eids?",
	"passport": r"passports?",
	"medical_insurance": r"insurances?",
	"driving_license": r"licen[cs]es?",
}
FILLER = re.compile(
	r"\b(show|list|give|get|send|tell|check|see|me|us|the|its?|their|all|of|for|from|at|in|on|to|with|and|a|an|is|are|what|which|who|"
	r"please|pls|kindly|details?|full|complete|employees?|workers?|staff|labou?rs?|people|persons?|names?|every|each|"
	r"site|this|our|my|current|now|used|open|there|items?|expir(ed|y|ing|es)|soon|within|next|status|data|info|pending|late|total|report)\b",
	re.IGNORECASE,
)
EVERYONE = re.compile(r"\b(everyone|everybody|all (the )?(employees?|staff|workers)|(whole |entire |all )?company)\b", re.IGNORECASE)
MARKED_PROJECT = re.compile(r"\bproject\s+(\S.*)$", re.IGNORECASE)


def strip_prefix(text):
	"""(had the AI prefix, the rest)."""
	found = PREFIX.match(text or "")
	return (True, text[found.end() :].strip()) if found else (False, (text or "").strip())


def parse(text):
	"""A command from the text after "AI", or None. ``extra`` is what is left: a name, an item or a project."""
	text = re.sub(r"['’]s\b", "", " ".join((text or "").split())).strip(" ?.!")
	if not text or NOT_A_COMMAND.match(text):
		return None
	period, rest = _period(text)
	key = next((k for k, pattern in KEYWORDS.items() if pattern.search(rest)), None)
	if not key:
		return None
	if key == "fill" and period[0] != period[1]:  # "DPR this week": what was done, not one day to fill
		key = "work"
	everyone = bool(EVERYONE.search(rest))
	marked = None
	if key != "project" and (found := MARKED_PROJECT.search(rest)):
		marked = _clean(KEYWORDS[key].sub(" ", found.group(1))) or None
		rest = rest[: found.start()]
	extra = _clean(KEYWORDS[key].sub(" ", EVERYONE.sub(" ", rest)))
	return frappe._dict(
		key=key,
		text=text,
		from_date=period[0],
		to_date=period[1],
		days=period[2],
		everyone=everyone,
		project_text=marked,
		extra=extra,
		documents=[d for d, words in DOCUMENT_WORDS.items() if re.search(rf"\b({words})\b", text, re.IGNORECASE)],
		expired=bool(re.search(r"\bexpired\b", text, re.IGNORECASE)),
		expiring=bool(re.search(r"\bexpir(ing|es)\b", text, re.IGNORECASE)),
	)


def looks_like_prose(command):
	return len(command.extra.split()) > MAX_EXTRA_WORDS


def _clean(text):
	return " ".join(FILLER.sub(" ", re.sub(r"[?!,;:]", " ", text)).split())


def _period(text):
	"""((from, to, days), text without the period); dates are None when none was given."""
	t = getdate(today())
	monday = add_days(t, -t.weekday())
	fixed = [
		(r"\btoday\b", (t, t)),
		(r"\byesterday\b", (add_days(t, -1), add_days(t, -1))),
		(r"\bthis week\b", (monday, t)),
		(r"\blast week\b", (add_days(monday, -7), add_days(monday, -1))),
		(r"\bthis month\b", (get_first_day(t), t)),
		(r"\blast month\b", (get_first_day(t, d_months=-1), add_days(get_first_day(t), -1))),
	]
	for pattern, (start, end) in fixed:
		if re.search(pattern, text, re.IGNORECASE):
			return (getdate(start), getdate(end), None), re.sub(pattern, " ", text, flags=re.IGNORECASE)
	if found := re.search(r"\b(?:last |past |next |in |within )?(\d{1,3}) days?\b", text, re.IGNORECASE):
		days = min(max(int(found.group(1)), 1), 366)
		return (add_days(t, 1 - days), t, days), text[: found.start()] + " " + text[found.end() :]
	if found := re.search(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b|\b(\d{1,2})[-/.](\d{1,2})[-/.](\d{4}|\d{2})\b", text):
		y, m, d = found.group(1, 2, 3) if found.group(1) else found.group(6, 5, 4)
		try:
			day = getdate(f"{int(y) + 2000 if len(y) == 2 else y}-{int(m):02d}-{int(d):02d}")
		except Exception:
			frappe.throw(frappe._("{0} is not a date. Use day-month-year.").format(found.group(0)))
		return (day, day, None), text[: found.start()] + " " + text[found.end() :]
	return (None, None, None), text
