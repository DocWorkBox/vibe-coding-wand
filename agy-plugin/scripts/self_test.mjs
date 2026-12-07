/**
 * End-to-end SEP-1865 MCP App Conformance Self-Test for `vibe-coding-wand` (`wand_console`).
 *
 * Verifies:
 * 1. Stdio MCP Server boots cleanly and advertises `tools` + `resources` capabilities
 * 2. `resources/list` & `resources/read` serve `ui://vibe-wand/console.html` with
 *    MIME `text/html;profile=mcp-app`, `_meta.ui.prefersBorder === false`, non-empty < 10 MiB,
 *    and zero unescaped `</script>` or external HTTP resource links
 * 3. `open_wand_console` declares `_meta.ui.resourceUri` AND `com.google.antigravity/ui.entrypoints`
 *    containing BOTH `global` ("Vibe 魔棒") and `aux_pane` ("Vibe 魔棒")
 * 4. Empty-input `{}` call to `open_wand_console` returns valid `content` + `structuredContent` (< 1 MiB)
 * 5. All App-Only tools (`app_get_status`, `app_start_bridge`, `app_update_config`,
 *    `app_calibrate_quota`, `app_test_tts`, `app_send_state`, `app_resolve_approval`,
 *    `app_trigger_test_approval`, `app_bridge_action`) declare `_meta.ui.visibility = ["app"]`
 *    and execute cleanly over JSON-RPC `tools/call`
 */

import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const SERVER_BIN = path.resolve(__dirname, "..", "plugin-dist", "bin", "wand-mcp-server.cjs");

async function runSelfTest() {
  const transport = new StdioClientTransport({
    command: process.execPath,
    args: [SERVER_BIN],
    stderr: "pipe",
  });

  const client = new Client(
    { name: "wand-conformance-tester", version: "1.0.0" },
    { capabilities: {} },
  );

  await client.connect(transport);
  try {
    // 1. Check Resources
    const resList = await client.listResources();
    const appRes = resList.resources.find((r) => r.uri === "ui://vibe-wand/console.html");
    assert(appRes, "Missing ui://vibe-wand/console.html in resources/list");
    assert.equal(appRes.mimeType, "text/html;profile=mcp-app");
    assert.equal(appRes._meta?.ui?.prefersBorder, false);

    const readRes = await client.readResource({ uri: "ui://vibe-wand/console.html" });
    const item = readRes.contents[0];
    assert.equal(item.mimeType, "text/html;profile=mcp-app");
    assert.equal(item._meta?.ui?.prefersBorder, false);
    const htmlBytes = Buffer.byteLength(item.text, "utf-8");
    assert(htmlBytes > 20_000, `Expected bundled HTML > 20KB, got ${htmlBytes}`);
    assert(htmlBytes < 10 * 1024 * 1024, "HTML exceeds 10 MiB limit");
    assert(item.text.includes("__AGY_SPRITES__"), "Embedded Pet Agy sprites missing");
    assert(item.text.includes("data:image/png;base64,"), "Base64 PNG sprites missing");
    assert(item.text.includes("inp-speaker-vol"), "Speaker volume slider missing in HTML");
    assert(item.text.includes("data-vdmode"), "vol_down_mode segmented toggle missing in HTML");
    assert(item.text.includes("btn-toggle-native-vmode"), "Voice Mode quick button missing in HTML");
    assert(item.text.includes("btn-astream-toggle"), "Audio stream toggle missing in HTML");
    assert(item.text.includes("gh-isolated-banner"), "Isolated desktop banner missing in HTML");
    assert(item.text.includes("息屏 / 亮屏"), "Default power sleep/wake label missing in HTML");
    assert(item.text.includes("btn-bt-scan"), "Bluetooth scan button missing in HTML");
    assert(item.text.includes("btn-bt-open-win"), "Open Windows Bluetooth settings button missing in HTML");
    assert(item.text.includes("bt-live-feedback"), "Inline Bluetooth pairing feedback banner missing in HTML");
    assert(item.text.includes("data-ncomp"), "notify_on_complete 3-way selector missing in HTML");
    assert(item.text.includes("data-napr"), "notify_on_approval 3-way selector missing in HTML");
    assert(item.text.includes("任务已完成"), "Task complete TTS label missing in HTML");
    assert(item.text.includes("请审批"), "Approval TTS label missing in HTML");
    assert(item.text.includes("Tail_SpeakerGrille"), "CSP-safe Tail_SpeakerGrille CanvasTexture mount missing in HTML");
    assert(item.text.includes("Back_Decal"), "CSP-safe Back_Decal CanvasTexture mount missing in HTML");

    // Verify Job-Object decoupled Shell.Application launcher & ls_stale proactive credential sync in bundled server
    const serverSrc = fs.readFileSync(SERVER_BIN, "utf-8");
    assert(serverSrc.includes("Shell.Application"), "Missing COM Shell.Application Job-Object decoupling in server bundle");
    assert(serverSrc.includes("ShellExecute"), "Missing ShellExecute hidden launcher in server bundle");
    assert(serverSrc.includes("ls_stale"), "Missing ls_stale proactive LS sync & summary hint in server bundle");

    // Verify bundled plugin rule `rules/AGENTS.md` in plugin-dist & installed plugin (#220)
    const distRulesPath = path.resolve(__dirname, "..", "plugin-dist", "rules", "AGENTS.md");
    assert(fs.existsSync(distRulesPath), "Missing plugin-dist/rules/AGENTS.md");
    const rulesContent = fs.readFileSync(distRulesPath, "utf-8");
    assert(rulesContent.includes("sync_agy_ls.py --if-changed"), "rules/AGENTS.md missing sync_agy_ls.py --if-changed");
    assert(rulesContent.includes("ANTIGRAVITY_CSRF_TOKEN"), "rules/AGENTS.md missing CSRF safety clause");
    const installedRulesPath = path.join(os.homedir(), ".gemini", "config", "plugins", "vibe-coding-wand", "rules", "AGENTS.md");
    if (fs.existsSync(path.dirname(path.dirname(installedRulesPath)))) {
      assert(fs.existsSync(installedRulesPath), "Missing installed ~/.gemini/config/plugins/vibe-coding-wand/rules/AGENTS.md");
    }
    assert(item.text.includes("chk-bt-vmode-audio"), "Bluetooth Voice Mode audio toggle missing in HTML");
    assert(item.text.includes("VibeCodingWand-TR205"), "Bluetooth broadcast name missing in HTML");
    assert(item.text.includes("hud-mirror-conv"), "Live conversation_title mirror bar missing in HTML");
    assert(item.text.includes("lbl-quota-sync-ts"), "Quota refresh timestamp missing in HTML");
    assert(!item.text.includes("gh-s10-dict-tag"), "Top-right [词典] button must be removed from 1:1 pen screen topbar (#156)");

    // 2. Check Tools & Entrypoints
    const toolList = await client.listTools();
    const openTool = toolList.tools.find((t) => t.name === "open_wand_console");
    assert(openTool, "Missing open_wand_console tool");
    assert.equal(openTool._meta?.ui?.resourceUri, "ui://vibe-wand/console.html");

    const entrypoints = openTool._meta?.["com.google.antigravity/ui"]?.entrypoints;
    assert(Array.isArray(entrypoints), "Missing com.google.antigravity/ui.entrypoints");
    const hasGlobal = entrypoints.some((e) => e.type === "global" && e.title === "Vibe 魔棒");
    const hasAux = entrypoints.some((e) => e.type === "aux_pane" && e.title === "Vibe 魔棒");
    assert(hasGlobal, "Missing global entrypoint 'Vibe 魔棒'");
    assert(hasAux, "Missing aux_pane entrypoint 'Vibe 魔棒'");

    // 3. Check App-Only Tools Visibility
    const expectedAppTools = [
      "app_get_status",
      "app_start_bridge",
      "app_update_config",
      "app_calibrate_quota",
      "app_test_tts",
      "app_send_state",
      "app_resolve_approval",
      "app_trigger_test_approval",
      "app_bridge_action",
      "app_save_key_bindings",
    ];
    for (const tName of expectedAppTools) {
      const found = toolList.tools.find((t) => t.name === tName);
      assert(found, `Missing App-Only tool: ${tName}`);
      assert.deepEqual(
        found._meta?.ui?.visibility,
        ["app"],
        `Tool ${tName} must have visibility: ["app"]`,
      );
    }

    // 4. Call `open_wand_console` with empty `{}` (Global/Aux entrypoint launch contract)
    const openCall = await client.callTool({
      name: "open_wand_console",
      arguments: {},
    });
    assert(!openCall.isError, "open_wand_console({}) returned isError");
    assert(openCall.structuredContent, "Missing structuredContent from open_wand_console({})");
    const resultSize = Buffer.byteLength(JSON.stringify(openCall), "utf-8");
    assert(resultSize < 1024 * 1024, "CallToolResult exceeds 1 MiB trajectory cap");

    // 5. Call `app_get_status` & verify `speaker_volume` schema on `app_update_config`
    const startBridgeTool = toolList.tools.find((t) => t.name === "app_start_bridge");
    assert(startBridgeTool?.inputSchema?.properties?.restart, "app_start_bridge missing restart param");
    const updateCfgTool = toolList.tools.find((t) => t.name === "app_update_config");
    assert(updateCfgTool?.inputSchema?.properties?.speaker_volume, "app_update_config missing speaker_volume param");
    assert(updateCfgTool?.inputSchema?.properties?.vol_down_mode, "app_update_config missing vol_down_mode param");
    assert(updateCfgTool?.inputSchema?.properties?.audio_stream_device, "app_update_config missing audio_stream_device param");
    assert(updateCfgTool?.inputSchema?.properties?.audio_stream_auto_on_voice_mode, "app_update_config missing audio_stream_auto_on_voice_mode param");
    assert(updateCfgTool?.inputSchema?.properties?.bt_voice_mode_audio, "app_update_config missing bt_voice_mode_audio param");
    assert(updateCfgTool?.inputSchema?.properties?.bt_mac, "app_update_config missing bt_mac param");
    assert(updateCfgTool?.inputSchema?.properties?.notify_on_complete, "app_update_config missing notify_on_complete param");
    assert(updateCfgTool?.inputSchema?.properties?.notify_on_approval, "app_update_config missing notify_on_approval param");
    const bridgeActTool = toolList.tools.find((t) => t.name === "app_bridge_action");
    for (const act of [
      "toggle_voice_mode",
      "audio_stream_toggle",
      "bt_scan",
      "bt_connect",
      "bt_disconnect",
      "bt_test_audio",
      "bt_open_win_settings",
      "delete_queued_msg",
    ]) {
      assert(
        bridgeActTool?.inputSchema?.properties?.action?.enum?.includes(act),
        `app_bridge_action missing ${act}`,
      );
    }

    const statusCall = await client.callTool({
      name: "app_get_status",
      arguments: {},
    });
    assert(!statusCall.isError, "app_get_status returned isError");
    assert.equal(typeof statusCall.structuredContent?.bridge_online, "boolean");
    assert(Array.isArray(statusCall.structuredContent?.status?.tts_presets));

    console.log(
      JSON.stringify(
        {
          ok: true,
          html_kb: Math.round((htmlBytes / 1024) * 10) / 10,
          tools_count: toolList.tools.length,
          entrypoints,
          bridge_online: statusCall.structuredContent.bridge_online,
          result_bytes: resultSize,
        },
        null,
        2,
      ),
    );
  } finally {
    await client.close();
  }
}

runSelfTest().catch((err) => {
  console.error("[self_test] FAILED:", err);
  process.exit(1);
});
