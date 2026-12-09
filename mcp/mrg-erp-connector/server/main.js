#!/usr/bin/env node
import { main } from "./index.js";

main().catch((e) => {
  console.error(`[mrg-erp] fatal: ${e?.stack || e}`);
  process.exit(1);
});
