// Builds both packages from one bundle:
//   dist/server.mjs          - single-file server (used by the Claude Code plugin)
//   dist/mrg-erp.mcpb        - Claude Desktop extension
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { TOOLS } from "../server/tools.js";

const root = path.dirname(path.dirname(fileURLToPath(import.meta.url)));
const pkg = JSON.parse(fs.readFileSync(path.join(root, "package.json"), "utf8"));
const run = (cmd, args) => execFileSync(cmd, args, { cwd: root, stdio: "inherit" });

run("npm", ["run", "-s", "build"]);

const stage = path.join(root, "dist", "mcpb");
fs.rmSync(stage, { recursive: true, force: true });
fs.mkdirSync(path.join(stage, "server"), { recursive: true });
fs.copyFileSync(path.join(root, "dist", "server.mjs"), path.join(stage, "server", "index.mjs"));

const manifest = {
  manifest_version: "0.3",
  name: "mrg-erp",
  display_name: "MRG AI ERP",
  version: pkg.version,
  description: "Ask Claude about the MRG / SKADA ERP with your own ERP permissions.",
  long_description:
    "DPRs, manpower, material consumption, labour cost, cheques due and to sign, payables, bank balances, pending approvals and a CEO daily brief, " +
    "plus search, reports, project chat and the AI employees (DPR Assistant). Mostly read-only; it can also fill, send and approve site reports, add Additional Salary and control the AI employees, each only if your ERP role allows it. You only see what your ERP user can see.",
  author: { name: "MRG Group IT" },
  server: {
    type: "node",
    entry_point: "server/index.mjs",
    mcp_config: {
      command: "node",
      args: ["${__dirname}/server/index.mjs"],
      env: {
        ERP_BASE_URL: "${user_config.base_url}",
        ERP_API_KEY: "${user_config.api_key}",
        ERP_API_SECRET: "${user_config.api_secret}",
      },
    },
  },
  user_config: {
    base_url: {
      type: "string",
      title: "ERP address",
      description: "The ERP web address.",
      default: "https://erp.mrggroup.ae",
      required: true,
    },
    api_key: {
      type: "string",
      title: "API Key",
      description: "From the ERP: click your name > My Settings > API Access > Generate Keys.",
      sensitive: true,
      required: true,
    },
    api_secret: {
      type: "string",
      title: "API Secret",
      description: "Shown once when you generate the keys.",
      sensitive: true,
      required: true,
    },
  },
  tools: TOOLS.map((t) => ({ name: t.name, description: t.description })),
  tools_generated: true,
  keywords: ["erp", "erpnext", "construction", "accounts", "dpr"],
  license: "Proprietary",
  compatibility: { platforms: ["darwin", "win32"], runtimes: { node: ">=18.0.0" } },
};
fs.writeFileSync(path.join(stage, "manifest.json"), JSON.stringify(manifest, null, 2));

const mcpb = path.join(root, "node_modules", ".bin", "mcpb");
run(mcpb, ["validate", path.join(stage, "manifest.json")]);
run(mcpb, ["pack", stage, path.join(root, "dist", "mrg-erp.mcpb")]);
// Claude Code plugin: only the manifest and the bundle, so no npm install runs on users' machines.
const pluginDir = path.join(root, "..", "plugins", "mrg-erp");
fs.rmSync(pluginDir, { recursive: true, force: true });
fs.mkdirSync(path.join(pluginDir, ".claude-plugin"), { recursive: true });
const pluginManifest = JSON.parse(fs.readFileSync(path.join(root, "plugin", "plugin.json"), "utf8"));
pluginManifest.version = pkg.version;
fs.writeFileSync(path.join(pluginDir, ".claude-plugin", "plugin.json"), JSON.stringify(pluginManifest, null, 2) + "\n");
fs.copyFileSync(path.join(root, "dist", "server.mjs"), path.join(pluginDir, "server.mjs"));

console.log("built dist/mrg-erp.mcpb (Claude Desktop) and ../plugins/mrg-erp (Claude Code plugin)");
