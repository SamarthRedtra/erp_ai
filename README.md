### ERP AI

Read-only ERP endpoints for the MRG AI ERP connector for Claude.

Staff ask Claude questions about the ERP (DPRs, manpower, material consumption, labour cost, cheques due and to sign,
payables, bank balances, pending approvals, CEO daily brief). The connector calls the endpoints in `erp_ai/api/` with the
person's own identity (ERP sign-in on claude.ai, or their API key in Claude Desktop/Code), so every answer follows their ERP
roles, companies and projects.

What the app adds:

- `erp_ai.api.*`: POST-only, read-only endpoints. Each checks the **AI Assistant User** role plus a role for its area,
  limits results to the user's companies and projects, and writes a row to **MCP Request Log**.
- `erp_ai.mcp_server.handle`: a remote MCP endpoint (Streamable HTTP) for claude.ai web, mobile and Desktop. People
  connect with their ERP login through Frappe's built-in OAuth (dynamic client registration and PKCE).
- `erp_ai.oauth_compat`: lets OAuth clients authenticate with HTTP Basic on the token endpoint, which Frappe advertises
  but otherwise rejects.
- **AI Assistant User** role (created on install/migrate).
- Cheque signing on Post Dated Cheques: Signatory, Signing Status (To Sign / Signed / Handed Over), Signed By / On,
  and a "Mark as Signed" button for the signatory.
- **MCP Request Log** audit DocType (kept 180 days).

The connector itself (Claude Desktop extension and Claude Code plugin) is in [`mcp/`](mcp/README.md) in this repo, and
this repo is also the private Claude plugin marketplace (`.claude-plugin/marketplace.json`). See `mcp/README.md` for roll-out steps.

### Installation

You can install this app using the [bench](https://github.com/frappe/bench) CLI:

```bash
cd $PATH_TO_YOUR_BENCH
bench get-app $URL_OF_THIS_REPO --branch version-16
bench install-app erp_ai
bench migrate   # creates the MCP Request Log table and the signing fields
```

Run the tests with `bench --site <site> run-tests --app erp_ai`.

### Contributing

This app uses `pre-commit` for code formatting and linting. Please [install pre-commit](https://pre-commit.com/#installation) and enable it for this repository:

```bash
cd apps/erp_ai
pre-commit install
```

Pre-commit is configured to use the following tools for checking and formatting your code:

- ruff
- eslint
- prettier
- pyupgrade
### CI

- Linters: runs [Frappe Semgrep Rules](https://github.com/frappe/semgrep-rules) and [pip-audit](https://pypi.org/project/pip-audit/) on every pull request.
- The unit-test workflow from the Frappe template is not included: this app requires the private apps
  construction_management, redtra_customisation and skada_custom, which a public CI runner cannot fetch.


### License

mit
# erp_ai
# erp_ai

## Site Assistant (Raven)

People open their own chat with the **Site Assistant** (or, for HR, the **HR Assistant**), choose a project and tap a question; the bot answers from the ERP. Both show only what the person's ERP role allows. It uses fixed keywords, not an AI model: nothing leaves the ERP and there is no usage cost.

**Switch it on:** run `bench migrate` (creates both bots), then tick **Enabled** in **Site Assistant Settings**.

| Type (in the bot's own chat the word AI is not needed) | You get | Who |
|---|---|---|
| `AI help` | the commands this person may use | everyone |
| `AI show documents` | visa, Emirates ID, passport, insurance and licence of the site's workers, plus an Excel with the numbers. Also `AI documents Ahmed`, `AI expired visa`, `AI documents expiring 30 days`, `AI documents all employees` | HR Manager, HR User, CEO |
| `AI absent today` | absent and on leave | HR Manager, HR User, CEO |
| `AI manpower` | names on the Daily Roster | site roles |
| `AI work done this week` | DPR quantities per BOQ line | site roles |
| `AI missing DPR` | roster days without a DPR | site roles |
| `AI site report` | latest daily site report | site roles |
| `AI material used last 7 days` | material issued | site roles |
| `AI stock cement` | what the site warehouse holds | site roles |
| `AI pending LPO` | ordered material not received, late ones marked | site roles |
| `AI issues` | unanswered or stuck points in the project chat | members of the channel |
| `AI project details` | status, dates, team | site roles |
| `AI approvals` | what waits for your approval | purchase and accounts roles, CEO |

Site roles are those of the `site` toolset in `erp_ai/api/_base.py`; System Manager and CEO have them too. Company and project access apply as everywhere else. The AI Assistant User role is not needed.

**Where the answer goes.** In the person's own chat with the bot, also when "AI ..." was typed in a group; HR data comes from the HR Assistant. `AI DPR` still opens the DPR from the group. With **Show AI Options in Groups** on in the settings, site data of the group's own project is posted in the group, without prices or costs; HR data, approvals and other projects never are.

**Buttons.** `MENU` in `site_assistant/commands.py`, drawn by `AssistantMenu.tsx` in the Raven app. HR questions are only in the HR Assistant, which only HR Manager, HR User and CEO see in the sidebar.

**Pick-list.** When a message in the bot's chat (or in a group, with the setting above) starts with "AI", the message box lists the commands this person may use (arrow keys and Enter, Tab, or tap). This part is in the Raven app (`AICommandSuggestion.tsx`) and needs `bench build --app raven`. The list itself is `SUGGESTIONS` in `site_assistant/commands.py`.

**Same questions in Claude.** The connector has a tool for each command: `employee_documents`, `attendance_summary`, `site_workers` / `manpower`, `dpr_summary`, `dpr_missing`, `site_daily_reports`, `material_consumption`, `site_stock`, `pending_deliveries`, `project_issues`, `project_details`, `pending_approvals`. Unlike in Raven, what Claude reads there goes to Anthropic, so ID and passport numbers are left out.

Every question is logged in **AI Employee Activity**. To add a command: a keyword in `site_assistant/parser.py` and a function in `site_assistant/commands.py`.
