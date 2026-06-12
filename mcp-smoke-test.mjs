// Minimal JSON-RPC/stdio client to smoke-test the cloned meta-mcp-server
// without depending on the MCP SDK being installed at this level.
//
// Usage:
//   node mcp-smoke-test.mjs smoke   -> initialize + tools/list (no tokens)
//   node mcp-smoke-test.mjs live    -> also calls threads_get_profile etc.
//                                       (requires THREADS_ACCESS_TOKEN in env)

import { spawn } from "node:child_process";
import { createInterface } from "node:readline";

const mode = process.argv[2] ?? "smoke";
const cwd = "C:\\Users\\PC\\Desktop\\DevOPS\\Threads MCP\\_reference\\meta-mcp-server";

const env = { ...process.env };
if (mode === "smoke") {
  delete env.THREADS_ACCESS_TOKEN;
  delete env.META_ACCESS_TOKEN;
}

const child = spawn("node", ["dist/index.js"], { cwd, env, stdio: ["pipe", "pipe", "pipe"] });

const pending = new Map();
let nextId = 1;

const rl = createInterface({ input: child.stdout });
rl.on("line", (line) => {
  if (!line.trim()) return;
  let msg;
  try {
    msg = JSON.parse(line);
  } catch {
    console.error("[non-JSON stdout]", line);
    return;
  }
  if (msg.id !== undefined && pending.has(msg.id)) {
    pending.get(msg.id)(msg);
    pending.delete(msg.id);
  } else {
    console.error("[unhandled message]", JSON.stringify(msg).slice(0, 300));
  }
});

child.stderr.on("data", (d) => {
  process.stderr.write(`[server stderr] ${d}`);
});

child.on("error", (err) => {
  console.error("[spawn error]", err);
  process.exit(1);
});

function send(method, params, expectResponse = true) {
  return new Promise((resolve) => {
    const msg = { jsonrpc: "2.0", method, params };
    if (expectResponse) {
      const id = nextId++;
      msg.id = id;
      pending.set(id, resolve);
    }
    child.stdin.write(JSON.stringify(msg) + "\n");
    if (!expectResponse) resolve(undefined);
  });
}

function firstText(result) {
  return result?.content?.[0]?.text;
}

(async () => {
  const initRes = await send("initialize", {
    protocolVersion: "2024-11-05",
    capabilities: {},
    clientInfo: { name: "smoke-test", version: "0.1.0" },
  });
  console.log("initialize ->", JSON.stringify(initRes.result?.serverInfo ?? initRes.error));

  await send("notifications/initialized", {}, false);

  const toolsRes = await send("tools/list", {});
  const tools = toolsRes.result?.tools ?? [];
  console.log(`tools/list -> ${tools.length} total tools`);
  const threadsTools = tools.filter((t) => t.name.startsWith("threads_"));
  console.log(`threads_* tools (${threadsTools.length}):`);
  for (const t of threadsTools) console.log(`  - ${t.name}`);

  if (mode === "live") {
    if (!env.THREADS_ACCESS_TOKEN) {
      console.error("\nTHREADS_ACCESS_TOKEN not set — skipping live calls.");
    } else {
      const profileRes = await send("tools/call", {
        name: "threads_get_profile",
        arguments: { response_format: "json" },
      });
      console.log("\nthreads_get_profile ->");
      console.log(firstText(profileRes.result) ?? JSON.stringify(profileRes.error));

      let userId;
      try {
        userId = JSON.parse(firstText(profileRes.result) ?? "{}").id;
      } catch {
        // ignore parse errors; userId stays undefined
      }

      if (userId) {
        const limitsRes = await send("tools/call", {
          name: "threads_check_rate_limits",
          arguments: { response_format: "json", threads_user_id: userId },
        });
        console.log("\nthreads_check_rate_limits ->");
        console.log(firstText(limitsRes.result) ?? JSON.stringify(limitsRes.error));

        const postsRes = await send("tools/call", {
          name: "threads_get_posts",
          arguments: { response_format: "json", threads_user_id: userId, limit: 5 },
        });
        console.log("\nthreads_get_posts ->");
        console.log(firstText(postsRes.result) ?? JSON.stringify(postsRes.error));
      } else {
        console.error("\nCould not extract Threads user ID from profile response; skipping further calls.");
      }
    }
  }

  child.kill();
  process.exit(0);
})();
