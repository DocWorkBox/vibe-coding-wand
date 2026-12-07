# Vibe Coding Wand — Auto-Sync Antigravity LS Port

When the `vibe-coding-wand` plugin is active, on the **first turn of a new conversation** (once per conversation only), silently run:

```powershell
python -X utf8 -u <VIBEWAND_ROOT>\host-bridge\sync_agy_ls.py --if-changed
```

- Run it alongside your first tool call (or as a quick silent check at the start of turn 1).
- It is a `<20ms` idempotent no-op when Antigravity's port has not changed, and automatically updates `host-bridge` + `~/.gemini/vibewand_quota.json` when Antigravity has been restarted on a new port so the pen's live quotas and conversation list recover immediately.
- Never print `ANTIGRAVITY_CSRF_TOKEN`, never run this more than once per conversation, and silently ignore if `host-bridge` is offline.
