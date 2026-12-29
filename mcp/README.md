# MRG AI ERP connector for Claude

Lets staff ask Claude about the ERP ("how many DPRs did we make yesterday?", "which cheques do I need to sign?", "payables till March"). Each person connects as **themselves** (ERP sign-in on claude.ai, or their own API key in Claude Desktop/Code), so Claude only sees what that person can see in the ERP. Most tools only read. A few do what the person may already do in the ERP: fill, send and approve site reports, add Additional Salary, and, for the CEO and System Managers, control the DPR Assistant.

There are two ways to connect, with the same tools and the same permission checks:

| Where people use Claude | How it connects | Set-up |
|---|---|---|
| **claude.ai web, mobile app, Desktop app** (most staff) | Remote connector `https://erp.mrggroup.ae/api/method/erp_ai.mcp_server.handle`, ERP sign-in (OAuth) | add the URL once, each person clicks Connect and logs in to the ERP |
| Claude Desktop extension / Claude Code plugin | Local program on the computer, ERP API key | install, paste API key and secret |

Everything lives in the `erp_ai` app repo:

| Path (in the erp_ai repo) | What it is |
|---|---|
| `erp_ai/` | Frappe app installed on the ERP: the endpoints, the remote connector endpoint for claude.ai (`mcp_server.py`), the "AI Assistant User" role, cheque signing fields, and the "MCP Request Log" audit log |
| `mcp/mrg-erp-connector/` | Connector source (Node.js MCP server), tests and build script |
| `mcp/plugins/mrg-erp/` | Built Claude Code plugin (generated; commit it) |
| `.claude-plugin/marketplace.json` | Private plugin marketplace "mrg-group" (must stay at the repo root) |
| `mcp/mrg-erp-connector/dist/mrg-erp.mcpb` | Built Claude Desktop extension (generated; not committed) |

The `mcp/` folder is outside the Python package, so it is not installed on the ERP server and does not affect `bench build`.

---

## 1. Install on the ERP (once per release)

```bash
cd ~/frappe-bench
bench get-app <git url of erp_ai>            # or copy apps/erp_ai and: ./env/bin/pip install -e apps/erp_ai
bench --site erp.mrggroup.ae install-app erp_ai
bench --site erp.mrggroup.ae migrate          # needed: creates the MCP Request Log table and the signing fields
bench restart
```

On Frappe Cloud: Bench Group > Apps > Add App (this repo, branch `version-16`) > Deploy, then Site > Apps > Install App > erp_ai, then run Migrate.

Check: the **MCP Request Log** list opens, and a Post Dated Cheque (Pay) shows a "Cheque Signing" section.

For claude.ai, also check **OAuth Settings** in the ERP (already set on erp.mrggroup.ae as of 9 Dec 2026):
- **Enable Dynamic Client Registration**, **Show Auth Server Metadata** and **Show Protected Resource Metadata** are ticked.
- **Skip Authorization** is left at "Force", so people see the ERP's Allow/Deny screen once.
- **Resource Name** is what claude.ai shows as the service name. Migrate sets it to "MRG AI ERP" when it still has Frappe's default ("Frappe Framework Application"); a name you set yourself is kept.

The site must be reachable over https from the internet, because claude.ai connects from Anthropic's servers rather than from the person's computer.

## 2. Give a person access

1. In the ERP, open the person's **User** and add the role **AI Assistant User**. What they can see still depends on their other roles:

   | Their ERP roles | What Claude can answer |
   |---|---|
   | any | search records, open a record, run the reports they already have, cheques they must sign, and the **chat** of the Raven project channels they are a member of and the other Raven groups they can open |
   | Site Engineer, Projects User, Project Manager, QS | DPRs, manpower, missing DPRs, material consumption |
   | Project Manager / Projects Manager, Accounts Manager, HR Manager | labour cost (per employee only for HR Manager, Accounts Manager, CEO) |
   | Purchase / Stock / Accounts | pending approvals |
   | Accounts User / Manager | cheques due, cheque lookup, bank balances, payables forecast |
   | HR Manager, HR User, CEO | HR: headcount, attendance, leave, payroll, document expiry, employee profile |
   | CEO or System Manager | everything, plus the daily brief (HR only for CEO; a System Manager without an HR role gets no HR) |
   | CEO | project chat of **every** Raven project channel, also the ones they are not a member of |

   **HR data is only for HR Manager, HR User and CEO.** Other users get no HR tools, and the general tools refuse HR documents (Employee, Attendance, Leave, Salary Slip, Payroll and the rest of the HR and Payroll modules) and HR reports, even if their ERP roles could open them.

   **Project chat (Raven)**: everyone reads only the project channels they are a member of in Raven, like in Raven itself; only the CEO role reads every project channel. **Other groups** (not linked to a project) follow Raven's own rule for everyone, the CEO included: private groups only for their members, public and open groups for the members of the workspace. Direct messages are never read by Claude.

   Companies and projects are limited by their **User Permissions** (Company, Project) and **Project Tab Access**.
2. **claude.ai users need nothing else**: they sign in with their normal ERP login.
   **Desktop extension / Claude Code users** also need keys: click your name > **My Settings** > **API Access** > **Generate Keys**. Copy the **API Secret** at once; it is shown only once.
3. To remove access: take away the role. Also revoke their claude.ai sign-ins (ERP list **OAuth Bearer Token**, filter by user, set Status to Revoked) or regenerate their API keys. Disabling the user stops everything.

## 3. Connect Claude

### claude.ai web, mobile and Desktop app (recommended: nothing to install, no keys)
Connector URL: **`https://erp.mrggroup.ae/api/method/erp_ai.mcp_server.handle`**

- **Team / Enterprise plan:** an Owner adds it once: Organization settings > **Connectors** > **Add custom connector**. Name it `MRG AI ERP`, paste the URL, and leave the advanced OAuth fields empty. Then each member opens **Settings > Connectors**, finds **MRG AI ERP** and clicks **Connect**.
- **Pro / Max plan:** each person adds it in **Settings > Connectors > Add custom connector** with the same name and URL, then clicks **Connect**.
- **Connect** opens the ERP login page. Sign in with your ERP account and click **Allow** on "Confirm Access". It then works in claude.ai on the web, in the Claude mobile apps and in the Claude Desktop app with the same Claude account.
- In a chat, make sure **MRG AI ERP** is switched on in the tools menu, then ask "What does the ERP say about yesterday?"

Claude acts as the person who signed in, with their roles, companies and projects. The sign-in lasts one hour and renews itself; it stops working when their role is removed, their tokens are revoked or the user is disabled.

**Links into the ERP.** Answers carry links built from the ERP address (`https://erp.mrggroup.ae`). Each cheque, LPO, DPR, roster, payment or record opens directly. Each total ("open in ERP") opens the matching ERP list or report with the same filters (dates, company, project, status). The ERP asks the person to log in if their browser isn't logged in already. This works the same in the Desktop extension and Claude Code.

### Claude Desktop extension (local, API key)
- **Admin, once:** Organization settings > Connectors > Desktop extensions: upload `dist/mrg-erp.mcpb` and allow it.
- **Each person:** Claude Desktop > Settings > Extensions > **MRG AI ERP** > Install. Enter:
  - **ERP address**: `https://erp.mrggroup.ae` (already filled)
  - **API Key** and **API Secret** from step 2

  The key and secret are kept in the computer's keychain. Then ask, for example, "What does the ERP say about yesterday?"

### Claude Code (IT and power users; needs Node.js 18+)
The plugin list is the erp_ai GitHub repo itself (private; each person needs read access to it):
```bash
claude plugin marketplace add <github-owner>/erp_ai
claude plugin install mrg-erp@mrg-group --scope user
```
Claude Code asks for the ERP address, key and secret when the plugin is enabled (change later in `/config`).

To make it available to everyone, an org Owner can add this to managed settings:
```json
{
  "extraKnownMarketplaces": {
    "mrg-group": { "source": { "source": "github", "repo": "<github-owner>/erp_ai" }, "autoUpdate": true }
  },
  "enabledPlugins": { "mrg-erp@mrg-group": true }
}
```
Each person still enters their own key and secret.

## 4. Release a new version

```bash
cd apps/erp_ai/mcp/mrg-erp-connector
npm install
npm test                    # connector unit tests
# bump "version" in package.json (plugin users only update when it changes)
npm run package             # builds dist/mrg-erp.mcpb and ../plugins/mrg-erp
```
Upload the new `.mcpb` in Organization settings, and commit `mcp/plugins/mrg-erp`.

claude.ai users get changes as soon as the erp_ai app is deployed, because their tools come from `erp_ai/mcp_server.py`. When you add or change a tool, change it in **both** `server/tools.js` and `erp_ai/mcp_server.py`; the test `erp_ai.tests.test_mcp_server` fails if the two lists differ.

After deploying the ERP side, run the read-only smoke test with any full-access user's keys:
```bash
ERP_BASE_URL=https://erp.mrggroup.ae ERP_API_KEY=... ERP_API_SECRET=... node scripts/smoke.mjs
```

Server-side tests: `bench --site <site> run-tests --app erp_ai`.

Quick check of the claude.ai endpoint (no login needed): `curl -si -X POST https://erp.mrggroup.ae/api/method/erp_ai.mcp_server.handle` must answer `401` with a `WWW-Authenticate: Bearer resource_metadata=...` header.

## 5. Tools

| Tool | Area | Answers |
|---|---|---|
| `whoami` | any | which ERP user, roles, companies, report areas |
| `find_records`, `count_records`, `get_record` | any | search, count and open any document the user can read |
| `list_reports`, `report_filters`, `run_report` | any | run ERP reports the user may run |
| `cheques_to_sign` | any | cheques waiting for my signature. CEO: also cheques with no signatory chosen yet; accounts/CEO can ask for everyone's, and see open cheques entered before signing was tracked |
| `dpr_summary` | site | DPR count, work quantity, cost by project / date / person / BOQ line |
| `manpower` | site | workers on site from Daily Roster |
| `dpr_missing` | site | roster days with no DPR |
| `material_consumption` | site | materials issued by item / project / date / source |
| `labour_cost` | labour | roster wages (salary/30) + overtime, by project / date / employee |
| `pending_approvals` | purchase | manual LPOs, price changes, catalogue items, buying prices, quotations |
| `cheques_due` | accounts | PDCs due and overdue, by week and bank |
| `cheque_lookup` | accounts | one cheque number end to end |
| `bank_balances` | accounts | book balance per bank account, last reconciled date |
| `payables_forecast` | accounts | uncleared bank payments + PDCs up to a date, returned cheques flagged |
| `daily_brief` | CEO | one-call summary of a day, with projects whose chat shows stuck items in the last 3 days (and attendance and expiring documents for the CEO) |
| `hr_headcount` | HR | active employees by department / designation / nationality / ..., joiners and leavers |
| `attendance_summary` | HR | present, absent, on leave, late, and employees with no attendance marked |
| `leave_summary` | HR | who is on leave, applications waiting for approval, one employee's balance |
| `payroll_summary` | HR | a payroll month (26th to 25th): slips, gross / deductions / net, payroll entries, additional salary, arrears with their reasons, overtime, missing slips, advances |
| `hr_document_expiry` | HR | visas, Emirates IDs, passports, medical insurance, driving licences expired or due, mistyped dates flagged |
| `arrears` | HR | arrears with the reason HR gave, and how many have none |
| `additional_salary_add` | HR, with ERP permission on Additional Salary | **adds** an Additional Salary, a draft unless asked to submit, after a preview; arrears need a reason |
| `additional_salary_submit` | same | **submits** a draft, after a preview |
| `arrears_set_reason` | same | **saves** the reason on an existing arrears entry, after a preview |
| `employee_profile` | HR | one employee: job, documents, salary, leave balance, attendance, last slip |
| `project_issues` | project chat | what looks stuck across project channels: @mentions not answered, the same thing raised again, urgent / blocked / material not received, quiet channels |
| `project_update` | project chat | one project: status and dates, chat activity, daily activity reports, what is stuck and who it waits on, latest messages, DPRs and manpower |
| `project_channels` | project chat | project channels with activity, days quiet, flagged and unanswered items |
| `project_messages` | project chat | read one project's conversation (with thread replies) for a period; filter by text or sender |
| `group_channels` | project chat | Raven groups not linked to a project that the user can open, with activity and days quiet |
| `group_messages` | project chat | read one such group's conversation (with thread replies) for a period; filter by text or sender |
| `site_workers` | site | names and designations on a project's Daily Roster (`manpower` gives the numbers) |
| `site_stock` | site | what a project's site warehouse holds, no values |
| `pending_deliveries` | site | LPO material not received yet, late lines marked, no prices |
| `project_details` | site | status, dates, site warehouse and team |
| `employee_documents` | HR | visa, Emirates ID, passport, insurance and licence per person: one employee, a site's workers or everybody. Says whether a number is recorded but never sends numbers or scans |
| `dpr_status` | site | DPR Assistant: which sites were asked for the daily site report, who submitted (on time / late), who has not (and how many days in a row), reminders and escalation, what looked unusual and the engineer's answer |
| `site_daily_reports` | site | what the sites reported: manpower vs roster, work done, material used, overheads, blockers, needs from office, the bot's checks with explanations |
| `dpr_open` | site | **starts** the day's DPR (empty) when there is none and gives the form link, or tells who sent it and the approvals; same as "AI DPR" in Raven |
| `my_dprs` | site | the user's own site reports of the last days, and those waiting for their approval |
| `site_attendance` | site (attendance approvers, CEO, System Manager) | attendance of all sites on a day, project by project, with the check-in of each person; approving stays on the page it links to |
| `dpr_explain` | site | one day's DPR in words: people against the roster, work and material against the usual day, what is unusual and the reason given |
| `dpr_questions` | site | the DPR Assistant's open questions on the user's own sites |
| `dpr_answer` | site | **saves** the user's reason to one of those questions, in their name |
| `dpr_form` | site | one site's report in detail, what is still missing, and the choices for filling it |
| `dpr_fill` | site (the project's site team; approvers after sending) | **saves** people, work and materials into the report, not sent yet |
| `dpr_send` | site (the project's site team) | **sends** the report for approval, after a preview |
| `dpr_add` | site (the project's site team) | **adds** another DPR to a report already sent, also for the same BOQ item and site (at most 3 a day), after a preview |
| `attendance_approve` | site (attendance approvers, CEO, System Manager) | **approves** a site's attendance and, if asked, creates the Employee Checkins, after a preview |
| `dpr_approve` | site (DPR approvers, CEO, System Manager) | **approves** and submits a site's DPRs, which issues the material, after a preview |
| `dpr_bot_settings` | AI team (CEO, System Manager) | **changes** the DPR Assistant: on/off, pilot projects, roster rule, skip days, ask / follow-up / CEO report times, who gets the report, how strict the checks are |
| `ai_employees` | AI team (CEO, System Manager) | the AI employees (Raven bots with a job): on/off, schedule, steps, today's numbers, open escalations |
| `ai_employee_questions` | AI team (CEO, System Manager) | what people did not explain to the bots (no answer, vague answer, escalated), or any status, with the answers and a Raven link |
| `ai_employee_activity` | AI team (CEO, System Manager) | timeline of what each bot did: asked, reminded, answer received or not clear, escalated, reported |
| `ai_employee_run` | AI team (CEO, System Manager) | **acts now**: run one step of a bot, e.g. DPR Assistant ask / follow_up / ceo_report (posts in Raven) |
| `ai_employee_resolve` | AI team (CEO, System Manager) | **closes** a question with a note (posted in the project channel; the bot stops chasing it) |

**What the DPR Assistant checks.** Rules, not AI, against the project's own last 14 days (ERP material issues and earlier site reports): a material more than 2x its usual daily quantity, a material not used on the project before, overheads more than 2x the usual, labour more than 20% off the Daily Roster, work done copied from the last report, workers but no material, material used on site but not issued in the ERP, and the same blocker or office request on 3 reports in a row. For the first four the bot asks the engineer why in Raven; the answer (a reply to the bot, or in the form) is kept on the report and shown to the CEO. Thresholds are in DPR Bot Settings.

**When the answer is not good enough.** Every question is an **AI Employee Question**. An empty or vague answer ("ok", "as per site requirement", "required for work", one word, or the question repeated) is marked Not Clear and the bot asks once more for the specific reason. Open questions get one reminder at the next follow-up time. Whatever is still not explained at the CEO report time (questions asked at least an hour before) goes to the CEO's personal Raven chat with the bot, right after the daily summary, with the answer given, why it is not enough and a link to the conversation; the site is told it went to management. If the engineer explains later, the CEO gets a "now explained" message. The CEO closes a point from Claude (`ai_employee_resolve`) or in the ERP. Every step is in **AI Employee Activity** (kept 180 days).

**How "stuck" is found.** Simple rules, not AI: a message is flagged when it has problem, chase or urgency words (waiting, still, pending, not received, where is, urgent, asap, stuck, hold, rejected, issue, leak, delay, ...) together with an @mention, a question or a second such word. An @mentioned person counts as "waiting on" until they write in that channel or its threads. Daily activity posts are not flagged. Claude reads the flagged messages and leaves out what was resolved later.

### Ready-made prompts

| Prompt | What it does |
|---|---|
| **Project update** (`project_update`, asks for a project) | where the project stands, what is stuck and who it waits on, problems raised, what to push |
| **What is stuck** (`stuck_projects`) | scans all open projects, ranks stuck items by urgency, lists quiet projects |
| **Site report follow-up** (`dpr_followup`) | who sent the daily site report, who did not, what to act on and whom to push |
| **AI team report** (`ai_team_report`, CEO) | what each bot did, what people did not explain, which answers to doubt, whom to call |

In claude.ai and Claude Desktop they are in the **+** menu under the connector; in Claude Code they are slash commands (`/mcp__mrg-erp__project_update`). Users can also just ask, e.g. "what is stuck on 1188?".

## 6. Security notes
- Project chat: Claude reads Raven messages only through these tools, with the rules in section 2. The text of the messages Claude reads goes to Anthropic like any other tool result.
- Site users can start their own site's daily report (`dpr_open`, empty) and answer the DPR Assistant's questions (`dpr_answer`); both check the project's site team and are marked as not read-only.
- `dpr_fill`, `dpr_send`, `dpr_add`, `attendance_approve` and `dpr_approve` run the site report page's own functions, so its rules apply. `additional_salary_add`, `additional_salary_submit` and `arrears_set_reason` use the person's ERP permission on Additional Salary. All but `dpr_fill` return a preview and change nothing until called with `confirm=true`.
- `dpr_bot_settings`, `ai_employee_run` and `ai_employee_resolve` change a bot's settings, make it post in project channels and DM the CEO, or close a question. They are only offered to CEO and System Manager, are marked as not read-only so Claude asks before calling them, and are logged like every call. No other tool creates, changes or deletes ERP transactions. (The "Mark as Signed" button on a cheque is in the ERP, not in Claude.)
- Every call is logged in **MCP Request Log** (user, tool, arguments, rows, time); kept 180 days.
- Never share API keys. Each person uses their own; regenerate keys if a laptop is lost.
- claude.ai sign-ins are standard ERP OAuth tokens held by Anthropic for that person. Frappe gives them the scope "all", so the token could call the ERP API as that person, just like their browser session can. Claude itself only gets the tools above. Every claude.ai connection creates an **OAuth Client** named "Claude" in the ERP; tokens can be revoked in **OAuth Bearer Token**.
- Frappe advertises HTTP Basic client authentication on its token endpoint, but on its own it rejects Basic as a wrong API key. `erp_ai/oauth_compat.py` (a `before_request` hook) fixes that only for the OAuth token and revoke endpoints, and only for a real OAuth Client ID and secret.
- User, OAuth, email, file and log records are never exposed; salary records only to HR Manager, Accounts Manager and CEO.
