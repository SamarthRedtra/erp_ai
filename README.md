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
