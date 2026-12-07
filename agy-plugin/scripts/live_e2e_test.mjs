import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import os from "node:os";
import path from "node:path";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";

const VIBEWAND_ROOT = path.join(
  os.homedir(),
  ".gemini",
  "antigravity",
  "scratch",
  "vibe-coding-wand",
);
const PYTHON_EXE = path.join(
  os.homedir(),
  "AppData",
  "Local",
  "Programs",
  "Python",
  "Python312",
  "python.exe",
);
const SERVER_BIN = path.join(
  os.homedir(),
  ".gemini",
  "config",
  "plugins",
  "vibe-coding-wand",
  "bin",
  "wand-mcp-server.cjs",
);

async function waitForHttp(url, timeoutMs = 8000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    try {
      const r = await fetch(url, { signal: AbortSignal.timeout(600) });
      if (r.ok) return true;
    } catch {}
    await new Promise((res) => setTimeout(res, 200));
  }
  throw new Error(`Timed out waiting for ${url}`);
}

async function main() {
  const httpPort = 18765;
  const pyProc = spawn(
    PYTHON_EXE,
    [
      "-X",
      "utf8",
      "-u",
      path.join(VIBEWAND_ROOT, "host-bridge", "main.py"),
      "--http-port",
      String(httpPort),
      "--tcp-port",
      "18766",
      "--udp-port",
      "18767",
      "--mouse-port",
      "18768",
      "--dry-run-input",
    ],
    {
      cwd: path.join(VIBEWAND_ROOT, "host-bridge"),
      stdio: "ignore",
      windowsHide: true,
    },
  );

  try {
    await waitForHttp(`http://127.0.0.1:${httpPort}/api/status`);

    const transport = new StdioClientTransport({
      command: process.execPath,
      args: [SERVER_BIN],
      env: {
        ...process.env,
        VIBEWAND_BRIDGE_URL: `http://127.0.0.1:${httpPort}`,
      },
      stderr: "pipe",
    });
    const client = new Client({ name: "live-e2e-tester", version: "1.0.0" }, {});
    await client.connect(transport);

    try {
      // 1. Live status check
      const st1 = await client.callTool({ name: "app_get_status", arguments: {} });
      assert.equal(st1.structuredContent.bridge_online, true);

      // 2. Switch TTS voice to Xiaoyi
      const cfgRes = await client.callTool({
        name: "app_update_config",
        arguments: {
          patch: {
            tts_mode: "host_edgetts",
            edge_tts_voice: "zh-CN-XiaoyiNeural",
          },
        },
      });
      assert.equal(cfgRes.structuredContent.action_ok, true);
      assert.equal(cfgRes.structuredContent.status.edge_tts_voice, "zh-CN-XiaoyiNeural");

      // 3. Trigger live test approval & resolve it via `app_resolve_approval`
      const trigRes = await client.callTool({
        name: "app_trigger_test_approval",
        arguments: {
          tool: "run_command",
          summary: "E2E test approval",
          command: "echo test",
          timeout: 20,
        },
      });
      const aprId = trigRes.structuredContent.triggered_approval_id;
      assert(aprId, "Expected triggered_approval_id");
      const pendingList = trigRes.structuredContent.status.pending_approvals;
      assert(
        pendingList.some((p) => p.id === aprId),
        "Pending approval must immediately appear in snapshot",
      );

      const resApr = await client.callTool({
        name: "app_resolve_approval",
        arguments: { id: aprId, decision: "allow" },
      });
      assert.equal(resApr.structuredContent.action_ok, true);

      // Restore default offline Sisi mode cleanly
      await client.callTool({
        name: "app_update_config",
        arguments: { patch: { tts_mode: "pen_offline" } },
      });

      console.log(
        JSON.stringify({
          ok: true,
          live_bridge_online: true,
          tested_approval_id: aprId,
          resolved: true,
        }),
      );
    } finally {
      await client.close();
    }
  } finally {
    pyProc.kill();
  }
}

main().catch((err) => {
  console.error("LIVE E2E FAILED:", err);
  process.exit(1);
});
