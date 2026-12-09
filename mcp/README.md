# MRG ERP connector for Claude

Lets staff ask Claude about the ERP ("how many DPRs did we make yesterday?", "which cheques do I need to sign?", "payables till March"). Each person connects with their **own** ERP API key, so Claude only sees what that person can see in the ERP. Everything is read-only.

Everything lives in the `erp_ai` app repo:

| Path (in the erp_ai repo) | What it is |
|---|---|
| `erp_ai/` | Frappe app installed on the ERP: the read-only endpoints, the "AI Assistant User" role, cheque signing fields, and the "MCP Request Log" audit log |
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

Check: the **MCP Request Log** list opens, and a Post Dated Cheque (Pay) shows a "Cheque Signing" section.

## 2. Give a person access

1. In the ERP, open the person's **User** and add the role **AI Assistant User**. What they can see still depends on their other roles:

   | Their ERP roles | What Claude can answer |
   |---|---|
   | any | search records, open a record, run the reports they already have, cheques they must sign |
   | Site Engineer, Projects User, Project Manager, QS | DPRs, manpower, missing DPRs, material consumption |
   | Project Manager / Projects Manager, Accounts Manager, HR Manager | labour cost (per employee only for HR Manager, Accounts Manager, CEO) |
   | Purchase / Stock / Accounts | pending approvals |
   | Accounts User / Manager | cheques due, cheque lookup, bank balances, payables forecast |
   | CEO or System Manager | everything, plus the daily brief |

   Companies and projects are limited by their **User Permissions** (Company, Project) and **Project Tab Access**.
2. The person (or IT) generates keys: click your name > **My Settings** > **API Access** > **Generate Keys**. Copy the **API Secret** at once; it is shown only once.
3. To remove access: take away the role, or regenerate the keys.

## 3. Connect Claude

### Claude Desktop (recommended for most staff)
- **Admin, once:** Organization settings > Connectors > Desktop extensions: upload `dist/mrg-erp.mcpb` and allow it.
- **Each person:** Claude Desktop > Settings > Extensions > **MRG ERP** > Install. Enter:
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

After deploying the ERP side, run the read-only smoke test with any full-access user's keys:
```bash
ERP_BASE_URL=https://erp.mrggroup.ae ERP_API_KEY=... ERP_API_SECRET=... node scripts/smoke.mjs
```

Server-side tests: `bench --site <site> run-tests --module erp_ai.tests.test_helpers`.

## 5. Tools

| Tool | Area | Answers |
|---|---|---|
| `whoami` | any | which ERP user, roles, companies, report areas |
| `find_records`, `count_records`, `get_record` | any | search, count and open any document the user can read |
| `list_reports`, `report_filters`, `run_report` | any | run ERP reports the user may run |
| `cheques_to_sign` | any | cheques waiting for my signature (accounts/CEO: everyone's) |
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
| `daily_brief` | CEO | one-call summary of a day |

## 6. Security notes
- Read-only: no tool creates, changes or deletes anything. (The "Mark as Signed" button on a cheque is in the ERP, not in Claude.)
- Every call is logged in **MCP Request Log** (user, tool, arguments, rows, time); kept 180 days.
- Never share API keys. Each person uses their own; regenerate keys if a laptop is lost.
- User, OAuth, email, file and log records are never exposed; salary records only to HR Manager, Accounts Manager and CEO.
