# -*- coding: utf-8 -*-
"""Audit the open-source repository for leaked user paths, device IDs, secrets, or invalid Skill structure."""

from __future__ import annotations

import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent

FORBIDDEN_LITERALS = [
    "47575",
    "83af5d9b1eaa9d15",
    "D8:C0:A6:00:4D:2A",
    "192.168.31.",
    "AIzaSy",
    "sk-proj-",
    "sk-ant-",
]

SKIP_DIRS = {".git", "node_modules", "target", "backups", "tools", "models", "__pycache__", ".pytest_cache"}
BINARY_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".mp4", ".glb", ".blend", ".onnx", ".exe", ".dll", ".so", ".pyc", ".wav", ".mp3", ".pcm"}


def main() -> int:
    leaks: list[str] = []
    oversize: list[str] = []

    for p in ROOT.rglob("*"):
        if any(part in SKIP_DIRS for part in p.parts) or not p.is_file():
            continue
        if p.name == "audit_oss_clean.py":
            continue
        size = p.stat().st_size
        if size > 15 * 1024 * 1024:
            oversize.append(f"{p.relative_to(ROOT)} ({size / 1024 / 1024:.2f} MB)")
        if p.suffix.lower() in BINARY_EXTS or p.name in ("vibewandd", "penmoused"):
            continue
        try:
            txt = p.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for lit in FORBIDDEN_LITERALS:
            if lit in txt:
                leaks.append(f"{p.relative_to(ROOT)} contains '{lit}'")

    skill_md = ROOT / "skills" / "vibe-coding-wand-setup" / "SKILL.md"
    skill_errors: list[str] = []
    if not skill_md.exists():
        skill_errors.append("Missing skills/vibe-coding-wand-setup/SKILL.md")
    else:
        stxt = skill_md.read_text(encoding="utf-8")
        if not stxt.startswith("---\nname: vibe-coding-wand-setup\n"):
            skill_errors.append("SKILL.md missing valid frontmatter name: vibe-coding-wand-setup")
        if "description:" not in stxt[:600]:
            skill_errors.append("SKILL.md missing description in frontmatter")

    print(f"[audit] Checked repo: {ROOT}")
    print(f"[audit] Leaks: {len(leaks)}, Oversize(>15MB): {len(oversize)}, Skill errors: {len(skill_errors)}")
    for item in leaks + oversize + skill_errors:
        print("  ERROR:", item)

    return 1 if (leaks or oversize or skill_errors) else 0


if __name__ == "__main__":
    raise SystemExit(main())
