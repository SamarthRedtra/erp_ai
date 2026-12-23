#!/usr/bin/env node
// MRG AI ERP connector for Claude (MCP over stdio).
// Settings come from environment variables filled in by Claude Desktop / Claude Code:
//   ERP_BASE_URL, ERP_API_KEY, ERP_API_SECRET   (ERP_SITE_HOST only for local testing)
import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { StdioServerTransport } from "@modelcontextprotocol/sdk/server/stdio.js";

import { ErpClient, ErpError } from "./erp.js";
import { INSTRUCTIONS, PROMPTS, TOOLS } from "./tools.js";

const VERSION = "0.6.0";

function asText(value) {
  return { content: [{ type: "text", text: JSON.stringify(value, null, 1) }] };
}

function asError(message) {
  return { content: [{ type: "text", text: message }], isError: true };
}

export async function buildServer(env = process.env, { fetchImpl, log = (m) => console.error(m) } = {}) {
  const server = new McpServer({ name: "mrg-ai-erp", title: "MRG AI ERP", version: VERSION }, { instructions: INSTRUCTIONS });

  let client;
  let me;
  let setupError;
  try {
    client = new ErpClient({
      baseUrl: env.ERP_BASE_URL,
      apiKey: env.ERP_API_KEY,
      apiSecret: env.ERP_API_SECRET,
      siteHost: env.ERP_SITE_HOST,
      fetchImpl,
    });
    me = await client.call("erp_ai.api.core.whoami");
  } catch (e) {
    setupError = e instanceof ErpError ? e.message : `Connector start-up failed: ${e?.message || e}`;
    log(`[mrg-erp] ${setupError}`);
  }

  if (setupError) {
    // Offer one tool that explains what is wrong, so the user sees it inside Claude.
    server.registerTool(
      "connection_status",
      {
        title: "ERP connection status",
        description: "Explains why the ERP connector could not connect. Call it when the user asks about the ERP.",
        inputSchema: {},
        annotations: { readOnlyHint: true },
      },
      async () =>
        asError(
          `${setupError}\nFix it in Claude: Settings > Extensions (or Connectors) > MRG AI ERP > Configure, then restart Claude. ` +
            "Your API key and secret are under your user in the ERP: Settings > My Settings > API Access > Generate Keys.",
        ),
    );
    return { server, me: null, tools: ["connection_status"] };
  }

  const allowed = new Set(me.toolsets || []);
  const registered = [];
  for (const tool of TOOLS) {
    if (!allowed.has(tool.toolset)) continue;
    server.registerTool(
      tool.name,
      {
        title: tool.title,
        description: tool.description,
        inputSchema: tool.input,
        annotations: {
          readOnlyHint: tool.readOnly !== false,
          destructiveHint: false,
          openWorldHint: false,
          title: tool.title,
        },
      },
      async (args) => {
        try {
          return asText(await client.call(tool.method, args || {}));
        } catch (e) {
          return asError(e instanceof ErpError ? e.message : `Unexpected error: ${e?.message || e}`);
        }
      },
    );
    registered.push(tool.name);
  }
  const prompts = [];
  for (const prompt of PROMPTS) {
    if (!allowed.has(prompt.toolset)) continue;
    server.registerPrompt(
      prompt.name,
      { title: prompt.title, description: prompt.description, argsSchema: prompt.args },
      (args) => ({
        description: prompt.description,
        messages: [{ role: "user", content: { type: "text", text: prompt.text(args || {}) } }],
      }),
    );
    prompts.push(prompt.name);
  }
  log(`[mrg-erp] connected as ${me.user} (${(me.roles || []).join(", ")}); tools: ${registered.join(", ")}`);
  return { server, me, tools: registered, prompts };
}

export async function main() {
  const { server } = await buildServer();
  await server.connect(new StdioServerTransport());
}
