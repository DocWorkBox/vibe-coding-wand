import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import * as esbuild from "esbuild";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, "..");
const DIST_DIR = path.join(ROOT, "plugin-dist");
const BIN_DIR = path.join(DIST_DIR, "bin");
const PEN_ASSETS_DIR = path.resolve(ROOT, "..", "pen-ui", "assets");
const GLOBAL_PLUGIN_DIR = path.join(
  os.homedir(),
  ".gemini",
  "config",
  "plugins",
  "vibe-coding-wand",
);

function loadPetSpritesBase64() {
  const mapping = {
    idle_open: "agy_idle_open.png",
    idle_smile: "agy_idle_smile.png",
    idle_blink: "agy_idle_blink.png",
    idle_happy: "agy_idle_happy.png",
    code: "agy_code_1.png",
    talk: "agy_talk_1.png",
    run: "agy_run_1.png",
    approval: "agy_approval_1.png",
    mouse: "agy_mouse_1.png",
    halo: "fx_halo.png",
  };

  const out = {};
  let loadedCount = 0;
  for (const [key, filename] of Object.entries(mapping)) {
    const filePath = path.join(PEN_ASSETS_DIR, filename);
    if (fs.existsSync(filePath)) {
      const buf = fs.readFileSync(filePath);
      out[key] = `data:image/png;base64,${buf.toString("base64")}`;
      loadedCount += 1;
    }
  }
  console.log(`[build] Embedded ${loadedCount} Pet Agy sprites from ${PEN_ASSETS_DIR}`);
  return out;
}

function copyDirRecursive(src, dest) {
  fs.mkdirSync(dest, { recursive: true });
  for (const entry of fs.readdirSync(src, { withFileTypes: true })) {
    const sPath = path.join(src, entry.name);
    const dPath = path.join(dest, entry.name);
    if (entry.isDirectory()) {
      copyDirRecursive(sPath, dPath);
    } else {
      fs.copyFileSync(sPath, dPath);
    }
  }
}

async function buildAll() {
  fs.mkdirSync(BIN_DIR, { recursive: true });

  const repoRoot = path.resolve(ROOT, "..");
  const pyCmd =
    process.env.VIBEWAND_PYTHON ||
    (process.platform === "win32" ? "python" : "python3");

  // 0. Ensure bundled plugin rule (`rules/AGENTS.md`) & portable manifests are synced into `plugin-dist/`
  const distRulesDir = path.join(DIST_DIR, "rules");
  const distRulesFile = path.join(distRulesDir, "AGENTS.md");
  fs.mkdirSync(distRulesDir, { recursive: true });
  const syncScript = path.join(repoRoot, "host-bridge", "sync_agy_ls.py");
  const pyBinName = process.platform === "win32" ? "python" : "python3";
  const rulesText = `# Vibe Coding Wand — Auto-Sync Antigravity LS Port

When the \`vibe-coding-wand\` plugin is active, on the **first turn of a new conversation** (once per conversation only), silently run:

\`\`\`${process.platform === "win32" ? "powershell" : "bash"}
${pyBinName} -X utf8 -u "${syncScript}" --if-changed
\`\`\`

- Run it alongside your first tool call (or as a quick silent check at the start of turn 1).
- It is a \`<20ms\` idempotent no-op when Antigravity's port has not changed, and automatically updates \`host-bridge\` + \`~/.gemini/vibewand_quota.json\` when Antigravity has been restarted on a new port so the pen's live quotas and conversation list recover immediately.
- Never print \`ANTIGRAVITY_CSRF_TOKEN\`, never run this more than once per conversation, and silently ignore if \`host-bridge\` is offline.
`;
  fs.writeFileSync(distRulesFile, rulesText, "utf-8");

  const mcpCfgPath = path.join(DIST_DIR, "mcp_config.json");
  const mcpCfg = {
    mcpServers: {
      wand_console: {
        command: "node",
        args: ["${PLUGIN_ROOT}/bin/wand-mcp-server.cjs", "--data-dir=${PLUGIN_DATA}"],
        env: {
          VIBEWAND_BRIDGE_URL: "http://127.0.0.1:8765",
          VIBEWAND_ROOT: repoRoot,
        },
      },
    },
  };
  fs.writeFileSync(mcpCfgPath, JSON.stringify(mcpCfg, null, 2) + "\n", "utf-8");

  const hookCmd = `${pyCmd} -X utf8 -u "${path.join(repoRoot, "agy-hooks", "agy_wand_hook.py")}"`;
  const hooksCfg = {
    "vibe-coding-wand": {
      enabled: true,
      PreInvocation: [{ type: "command", command: hookCmd, timeout: 5 }],
      PostToolUse: [{ matcher: "edit_file|write_file|run_command", hooks: [{ type: "command", command: hookCmd, timeout: 5 }] }],
      Stop: [{ type: "command", command: hookCmd, timeout: 5 }],
    },
  };
  fs.writeFileSync(path.join(DIST_DIR, "hooks.json"), JSON.stringify(hooksCfg, null, 2) + "\n", "utf-8");

  // 1. Bundle MCP Server (`wand-mcp-server.cjs`)
  const serverOut = path.join(BIN_DIR, "wand-mcp-server.cjs");
  await esbuild.build({
    entryPoints: [path.join(ROOT, "src", "server.mjs")],
    bundle: true,
    platform: "node",
    target: ["node22"],
    format: "cjs",
    outfile: serverOut,
    logLevel: "info",
  });

  // 2. Bundle Frontend App JS (`src/ui/app.mjs`)
  const uiBundle = await esbuild.build({
    entryPoints: [path.join(ROOT, "src", "ui", "app.mjs")],
    bundle: true,
    platform: "browser",
    target: ["es2022"],
    format: "iife",
    charset: "utf8",
    minify: true,
    write: false,
    loader: {
      ".png": "dataurl",
      ".webp": "dataurl",
      ".jpg": "dataurl",
      ".jpeg": "dataurl",
      ".svg": "dataurl",
      ".glb": "dataurl",
      ".bin": "dataurl",
    },
  });

  const jsCode = uiBundle.outputFiles[0].text.replace(/<\/script/gi, "<\\/script");
  const cssCode = fs.readFileSync(path.join(ROOT, "src", "ui", "styles.css"), "utf-8");
  const spritesJson = JSON.stringify(loadPetSpritesBase64()).replace(
    /<\/script/gi,
    "<\\/script",
  );

  const html = `<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Vibe 魔棒控制台</title>
  <style>${cssCode}</style>
</head>
<body>
  <div id="app"></div>
  <script>window.__AGY_SPRITES__ = ${spritesJson};</script>
  <script>${jsCode}</script>
</body>
</html>
`;

  const htmlOut = path.join(BIN_DIR, "console.html");
  fs.writeFileSync(htmlOut, html, "utf-8");
  const htmlKb = Math.round((Buffer.byteLength(html, "utf-8") / 1024) * 10) / 10;
  const srvKb = Math.round((fs.statSync(serverOut).size / 1024) * 10) / 10;
  console.log(`[build] Generated self-contained console.html (${htmlKb} KB) & wand-mcp-server.cjs (${srvKb} KB)`);

  if (process.argv.includes("--install")) {
    copyDirRecursive(DIST_DIR, GLOBAL_PLUGIN_DIR);
    console.log(`[build] Installed plugin bundle -> ${GLOBAL_PLUGIN_DIR}`);
  }
}

buildAll().catch((err) => {
  console.error("[build] Failed:", err);
  process.exit(1);
});
