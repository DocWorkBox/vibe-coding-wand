# -*- coding: utf-8 -*-
"""
Windows 11 Global Cursor Text Injection Engine (ctypes Win32 SendInput + Lossless Clipboard).

Features:
- Proper 64-bit Windows INPUT union layout (sizeof(INPUT) == 40 bytes on x64).
- Lossless CF_UNICODETEXT clipboard backup & restore around Ctrl+V paste.
- Automatic fallback to KEYEVENTF_UNICODE direct UTF-16 keystrokes if clipboard is locked.
- Optional automatic Enter keystroke after paste.
"""

from __future__ import annotations

import ctypes
import hashlib
import json
import math
import os
import subprocess
import sys
import time
from typing import Any, Dict, Optional, Tuple

IS_WINDOWS = sys.platform == "win32"
IS_MACOS = sys.platform == "darwin"

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1
INPUT_HARDWARE = 2

KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
KEYEVENTF_SCANCODE = 0x0008

VK_RETURN = 0x0D
VK_SHIFT = 0x10
VK_CONTROL = 0x11
VK_MENU = 0x12
VK_V = 0x56

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_VIRTUALDESK = 0x4000
MOUSEEVENTF_ABSOLUTE = 0x8000
WHEEL_DELTA = 120
SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79

CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002


def _win_hidden_subprocess_kwargs(**extra: Any) -> Dict[str, Any]:
    """Return subprocess kwargs that prevent allocating or flashing any console/Terminal window."""
    kw: Dict[str, Any] = {
        "capture_output": True,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "stdin": subprocess.DEVNULL,
    }
    kw.update(extra)
    if IS_WINDOWS:
        if hasattr(subprocess, "CREATE_NO_WINDOW"):
            kw["creationflags"] = int(kw.get("creationflags", 0)) | subprocess.CREATE_NO_WINDOW
        try:
            si = subprocess.STARTUPINFO()
            si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            si.wShowWindow = 0  # SW_HIDE
            kw.setdefault("startupinfo", si)
        except Exception:
            pass
    return kw


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", ctypes.c_long),
        ("dy", ctypes.c_long),
        ("mouseData", ctypes.c_ulong),
        ("dwFlags", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", ctypes.c_ushort),
        ("wScan", ctypes.c_ushort),
        ("dwFlags", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", ctypes.c_ulong),
        ("wParamL", ctypes.c_ushort),
        ("wParamH", ctypes.c_ushort),
    ]


class INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("mi", MOUSEINPUT),
        ("ki", KEYBDINPUT),
        ("hi", HARDWAREINPUT),
    ]


class INPUT(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_ulong),
        ("union", INPUT_UNION),
    ]


class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


if IS_WINDOWS:
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    # Enable Per-Monitor DPI Awareness v2 so SetCursorPos/GetCursorPos/GetWindowRect use exact
    # 1:1 physical pixels matching Windows UIAutomationClient BoundingRectangle on HiDPI displays.
    try:
        user32.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        user32.SetProcessDpiAwarenessContext.restype = ctypes.c_int
        if not user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
            raise OSError("SetProcessDpiAwarenessContext returned 0")
    except Exception:
        try:
            shcore = ctypes.WinDLL("shcore", use_last_error=True)
            shcore.SetProcessDpiAwareness(2)
        except Exception:
            try:
                user32.SetProcessDPIAware()
            except Exception:
                pass

    user32.GetCursorPos.argtypes = [ctypes.POINTER(POINT)]
    user32.GetCursorPos.restype = ctypes.c_int
    user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
    user32.SetCursorPos.restype = ctypes.c_int
    user32.GetWindowRect.argtypes = [ctypes.c_void_p, ctypes.POINTER(RECT)]
    user32.GetWindowRect.restype = ctypes.c_int
    user32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint)]
    user32.GetWindowThreadProcessId.restype = ctypes.c_uint

    user32.OpenClipboard.argtypes = [ctypes.c_void_p]
    user32.OpenClipboard.restype = ctypes.c_int
    user32.CloseClipboard.argtypes = []
    user32.CloseClipboard.restype = ctypes.c_int
    user32.EmptyClipboard.argtypes = []
    user32.EmptyClipboard.restype = ctypes.c_int
    user32.IsClipboardFormatAvailable.argtypes = [ctypes.c_uint]
    user32.IsClipboardFormatAvailable.restype = ctypes.c_int
    user32.GetClipboardData.argtypes = [ctypes.c_uint]
    user32.GetClipboardData.restype = ctypes.c_void_p
    user32.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
    user32.SetClipboardData.restype = ctypes.c_void_p
    user32.SendInput.argtypes = [ctypes.c_uint, ctypes.POINTER(INPUT), ctypes.c_int]
    user32.SendInput.restype = ctypes.c_uint
    user32.GetSystemMetrics.argtypes = [ctypes.c_int]
    user32.GetSystemMetrics.restype = ctypes.c_int
    user32.GetForegroundWindow.argtypes = []
    user32.GetForegroundWindow.restype = ctypes.c_void_p
    user32.GetWindowTextW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.GetWindowTextLengthW.argtypes = [ctypes.c_void_p]
    user32.GetWindowTextLengthW.restype = ctypes.c_int
    user32.IsWindow.argtypes = [ctypes.c_void_p]
    user32.IsWindow.restype = ctypes.c_int
    user32.IsWindowVisible.argtypes = [ctypes.c_void_p]
    user32.IsWindowVisible.restype = ctypes.c_int
    user32.IsIconic.argtypes = [ctypes.c_void_p]
    user32.IsIconic.restype = ctypes.c_int
    user32.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
    user32.ShowWindow.restype = ctypes.c_int
    user32.SetForegroundWindow.argtypes = [ctypes.c_void_p]
    user32.SetForegroundWindow.restype = ctypes.c_int
    user32.BringWindowToTop.argtypes = [ctypes.c_void_p]
    user32.BringWindowToTop.restype = ctypes.c_int
    user32.GetThreadDesktop.argtypes = [ctypes.c_uint]
    user32.GetThreadDesktop.restype = ctypes.c_void_p
    user32.GetUserObjectInformationW.argtypes = [
        ctypes.c_void_p,
        ctypes.c_int,
        ctypes.c_void_p,
        ctypes.c_uint,
        ctypes.POINTER(ctypes.c_uint),
    ]
    user32.GetUserObjectInformationW.restype = ctypes.c_int

    _WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)
    user32.EnumWindows.argtypes = [_WNDENUMPROC, ctypes.c_void_p]
    user32.EnumWindows.restype = ctypes.c_int

    kernel32.GetCurrentThreadId.argtypes = []
    kernel32.GetCurrentThreadId.restype = ctypes.c_uint
    kernel32.OpenProcess.argtypes = [ctypes.c_uint, ctypes.c_int, ctypes.c_uint]
    kernel32.OpenProcess.restype = ctypes.c_void_p
    kernel32.QueryFullProcessImageNameW.argtypes = [
        ctypes.c_void_p,
        ctypes.c_uint,
        ctypes.c_wchar_p,
        ctypes.POINTER(ctypes.c_uint),
    ]
    kernel32.QueryFullProcessImageNameW.restype = ctypes.c_int
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel32.CloseHandle.restype = ctypes.c_int
    kernel32.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = ctypes.c_void_p
    kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalUnlock.restype = ctypes.c_int
    kernel32.GlobalFree.argtypes = [ctypes.c_void_p]
    kernel32.GlobalFree.restype = ctypes.c_void_p
    kernel32.GlobalSize.argtypes = [ctypes.c_void_p]
    kernel32.GlobalSize.restype = ctypes.c_size_t


def _open_clipboard_retry(retries: int = 8, delay_s: float = 0.015) -> bool:
    if not IS_WINDOWS:
        return False
    for _ in range(retries):
        if user32.OpenClipboard(None):
            return True
        time.sleep(delay_s)
    return False


def get_clipboard_unicode() -> Optional[str]:
    """Read current Unicode text from Windows or macOS clipboard, or None if unavailable."""
    if IS_MACOS:
        try:
            proc = subprocess.run(
                ["pbpaste"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=1.5,
            )
            return proc.stdout if proc.returncode == 0 else None
        except Exception:
            return None
    if not IS_WINDOWS:
        return None
    if not user32.IsClipboardFormatAvailable(CF_UNICODETEXT):
        return None
    if not _open_clipboard_retry():
        return None
    try:
        handle = user32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return None
        ptr = kernel32.GlobalLock(handle)
        if not ptr:
            return None
        try:
            return ctypes.wstring_at(ptr)
        finally:
            kernel32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()


def set_clipboard_unicode(text: Optional[str]) -> bool:
    """Write Unicode text to Windows or macOS clipboard (or clear if text is None)."""
    if IS_MACOS:
        try:
            proc = subprocess.run(
                ["pbcopy"],
                input="" if text is None else text,
                text=True,
                encoding="utf-8",
                timeout=1.5,
            )
            return proc.returncode == 0
        except Exception:
            return False
    if not IS_WINDOWS:
        return False
    if not _open_clipboard_retry():
        return False
    try:
        user32.EmptyClipboard()
        if text is None:
            return True
        encoded = text.encode("utf-16-le") + b"\x00\x00"
        h_mem = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(encoded))
        if not h_mem:
            return False
        ptr = kernel32.GlobalLock(h_mem)
        if not ptr:
            kernel32.GlobalFree(h_mem)
            return False
        try:
            ctypes.memmove(ptr, encoded, len(encoded))
        finally:
            kernel32.GlobalUnlock(h_mem)
        if not user32.SetClipboardData(CF_UNICODETEXT, h_mem):
            kernel32.GlobalFree(h_mem)
            return False
        return True
    finally:
        user32.CloseClipboard()


def _make_vk_input(vk: int, key_up: bool = False) -> INPUT:
    inp = INPUT()
    inp.type = INPUT_KEYBOARD
    inp.union.ki.wVk = vk
    inp.union.ki.wScan = 0
    inp.union.ki.dwFlags = KEYEVENTF_KEYUP if key_up else 0
    inp.union.ki.time = 0
    inp.union.ki.dwExtraInfo = 0
    return inp


def _make_unicode_input(code_unit: int, key_up: bool = False) -> INPUT:
    inp = INPUT()
    inp.type = INPUT_KEYBOARD
    inp.union.ki.wVk = 0
    inp.union.ki.wScan = code_unit
    inp.union.ki.dwFlags = KEYEVENTF_UNICODE | (KEYEVENTF_KEYUP if key_up else 0)
    inp.union.ki.time = 0
    inp.union.ki.dwExtraInfo = 0
    return inp


def _send_inputs(inputs: list[INPUT]) -> int:
    if not IS_WINDOWS or not inputs:
        return 0
    arr = (INPUT * len(inputs))(*inputs)
    return int(user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT)))


UOI_NAME = 2
SW_RESTORE = 9


def _run_osascript(script: str, timeout_s: float = 2.0) -> Tuple[bool, str]:
    """Execute an AppleScript snippet via macOS `osascript`."""
    if not IS_MACOS:
        return (False, "")
    try:
        proc = subprocess.run(
            ["osascript", "-e", script],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
        )
        return (proc.returncode == 0, (proc.stdout or "").strip())
    except Exception as exc:
        return (False, str(exc))


_MAC_CG_LIB = None
_MAC_CF_LIB = None


class _CGPoint(ctypes.Structure):
    _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double)]


def _get_macos_cg_libs():
    global _MAC_CG_LIB, _MAC_CF_LIB
    if not IS_MACOS:
        return (None, None)
    if _MAC_CG_LIB is not None and _MAC_CF_LIB is not None:
        return (_MAC_CG_LIB, _MAC_CF_LIB)
    try:
        cg = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
        cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        cg.CGEventCreate.argtypes = [ctypes.c_void_p]
        cg.CGEventCreate.restype = ctypes.c_void_p
        cg.CGEventGetLocation.argtypes = [ctypes.c_void_p]
        cg.CGEventGetLocation.restype = _CGPoint
        cg.CGEventCreateMouseEvent.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint32,
            _CGPoint,
            ctypes.c_uint32,
        ]
        cg.CGEventCreateMouseEvent.restype = ctypes.c_void_p
        cg.CGEventCreateScrollWheelEvent.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.c_uint32,
            ctypes.c_int32,
        ]
        cg.CGEventCreateScrollWheelEvent.restype = ctypes.c_void_p
        cg.CGEventPost.argtypes = [ctypes.c_uint32, ctypes.c_void_p]
        cg.CGEventPost.restype = None
        cf.CFRelease.argtypes = [ctypes.c_void_p]
        cf.CFRelease.restype = None
        _MAC_CG_LIB, _MAC_CF_LIB = cg, cf
        return (cg, cf)
    except Exception:
        return (None, None)


def get_desktop_info() -> Dict[str, Any]:
    """
    Detect which Desktop the current thread is attached to.
    - Windows: 'Default' (WinSta0\\Default) vs sandbox isolated desktop ('exebox-*').
    - macOS: 'macos-aqua' (requires Accessibility permission for keystroke injection).
    """
    if IS_MACOS:
        return {"desktop": "macos-aqua", "interactive_desktop": True, "platform": "darwin"}
    if not IS_WINDOWS:
        return {"desktop": "non-windows", "interactive_desktop": False, "platform": sys.platform}
    try:
        tid = kernel32.GetCurrentThreadId()
        h_desk = user32.GetThreadDesktop(tid)
        if not h_desk:
            return {"desktop": "unknown", "interactive_desktop": False}
        buf = ctypes.create_unicode_buffer(256)
        needed = ctypes.c_uint(0)
        ok = user32.GetUserObjectInformationW(
            h_desk, UOI_NAME, buf, ctypes.sizeof(buf), ctypes.byref(needed)
        )
        name = buf.value.strip() if ok else "unknown"
        return {
            "desktop": name or "unknown",
            "interactive_desktop": (name or "").lower() == "default",
        }
    except Exception:
        return {"desktop": "unknown", "interactive_desktop": False}


def get_window_process_basename(hwnd: int) -> str:
    """Return executable basename (e.g. 'Antigravity.exe') for a Win32 HWND via OpenProcess(0x1000)."""
    if not IS_WINDOWS or not hwnd:
        return ""
    pid = ctypes.c_uint(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if not pid.value:
        return ""
    h_proc = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, 0, pid.value)
    if not h_proc:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(512)
        size = ctypes.c_uint(len(buf))
        if kernel32.QueryFullProcessImageNameW(h_proc, 0, buf, ctypes.byref(size)):
            return os.path.basename(buf.value)
        return ""
    finally:
        kernel32.CloseHandle(h_proc)


def _get_window_title(hwnd: int) -> str:
    if not IS_WINDOWS or not hwnd:
        return ""
    length = user32.GetWindowTextLengthW(hwnd)
    if length <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buf, length + 1)
    return buf.value


def get_foreground_window_title() -> str:
    if IS_MACOS:
        ok, out = _run_osascript(
            'tell application "System Events"\n'
            '  set frontApp to first application process whose frontmost is true\n'
            '  set appName to name of frontApp\n'
            '  set winTitle to ""\n'
            '  try\n'
            '    set winTitle to name of front window of frontApp\n'
            '  end try\n'
            '  if winTitle is not "" then\n'
            '    return winTitle & " - " & appName\n'
            '  end if\n'
            '  return appName\n'
            'end tell'
        )
        return out if ok else ""
    if not IS_WINDOWS:
        return ""
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return ""
    return _get_window_title(hwnd)


_CACHED_AGY_HWND: int = 0


def extract_conversation_title_from_window_text(window_text: str) -> str:
    """
    Extract active Antigravity conversation title from the main window text.
    Example: '搜狗糖猫词典笔识别状态 - Outside of project - Antigravity' -> '搜狗糖猫词典笔识别状态'.
    """
    raw = (window_text or "").strip()
    if not raw:
        return ""
    parts = [p.strip() for p in raw.split(" - ") if p.strip()]
    if not parts:
        return ""
    first = parts[0]
    if len(parts) == 1 and first.lower() == "antigravity":
        return ""
    return first


def get_active_antigravity_conversation_title() -> Optional[str]:
    """
    Ultra-fast (<0.05ms) pure Win32 GetWindowTextW lookup for the active Antigravity conversation name.
    Prefers foreground Antigravity.exe window, falls back to cached large window HWND, and re-enumerates
    only if the cached HWND becomes invalid. Returns None if no Antigravity window exists.
    """
    global _CACHED_AGY_HWND
    if IS_MACOS:
        ok, out = _run_osascript(
            'tell application "System Events"\n'
            '  if exists (application process "Antigravity") then\n'
            '    tell application process "Antigravity"\n'
            '      if (count of windows) > 0 then\n'
            '        return name of front window\n'
            '      end if\n'
            '    end tell\n'
            '  end if\n'
            'end tell'
        )
        if not ok or not out:
            return None
        return extract_conversation_title_from_window_text(out)
    if not IS_WINDOWS:
        return None

    # 1. Foreground window fast-path
    fg_hwnd = user32.GetForegroundWindow()
    if fg_hwnd:
        fg_proc = get_window_process_basename(fg_hwnd).lower()
        if "antigravity" in fg_proc:
            _CACHED_AGY_HWND = int(fg_hwnd)
            return extract_conversation_title_from_window_text(_get_window_title(fg_hwnd))

    # 2. Cached Antigravity HWND fast-path (<0.05ms, no EnumWindows)
    if _CACHED_AGY_HWND:
        try:
            if (
                user32.IsWindow(_CACHED_AGY_HWND)
                and user32.IsWindowVisible(_CACHED_AGY_HWND)
                and "antigravity" in get_window_process_basename(_CACHED_AGY_HWND).lower()
            ):
                return extract_conversation_title_from_window_text(
                    _get_window_title(_CACHED_AGY_HWND)
                )
        except Exception:
            pass
        _CACHED_AGY_HWND = 0

    # 3. Re-enumerate visible large Antigravity.exe windows when cache is empty/stale
    proc_matches: list[tuple[int, str]] = []
    title_matches: list[tuple[int, str]] = []

    def _cb(hwnd: int, _lparam: int) -> int:
        if not user32.IsWindowVisible(hwnd):
            return 1
        rect = RECT()
        if user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            if (rect.right - rect.left) <= 300 or (rect.bottom - rect.top) <= 300:
                return 1
        title = _get_window_title(hwnd)
        proc_name = get_window_process_basename(hwnd).lower()
        if "antigravity" in proc_name:
            proc_matches.append((int(hwnd), title))
            return 0
        if title and "antigravity" in title.lower():
            title_matches.append((int(hwnd), title))
        return 1

    try:
        user32.EnumWindows(_WNDENUMPROC(_cb), 0)
    except Exception:
        return None

    chosen = proc_matches[0] if proc_matches else (title_matches[0] if title_matches else None)
    if not chosen:
        return None

    _CACHED_AGY_HWND = chosen[0]
    return extract_conversation_title_from_window_text(chosen[1])


def focus_antigravity_window() -> Optional[str]:
    """
    Focus the Antigravity desktop window by executable basename ('antigravity' in Antigravity.exe),
    falling back to window title match only if no process match is found.
    If the current foreground window is already Antigravity.exe, keeps focus untouched.
    """
    if IS_MACOS:
        ok, _ = _run_osascript('tell application "Antigravity" to activate')
        if ok:
            time.sleep(0.08)
            return "Antigravity"
        return None
    if not IS_WINDOWS:
        return None
    fg_hwnd = user32.GetForegroundWindow()
    if fg_hwnd:
        fg_proc = get_window_process_basename(fg_hwnd).lower()
        fg_title = _get_window_title(fg_hwnd)
        if "antigravity" in fg_proc or "antigravity" in fg_title.lower():
            return fg_title or fg_proc

    proc_matches: list[tuple[int, str]] = []
    title_matches: list[tuple[int, str]] = []

    def _cb(hwnd: int, _lparam: int) -> int:
        if not user32.IsWindowVisible(hwnd):
            return 1
        rect = RECT()
        if user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            if (rect.right - rect.left) <= 300 or (rect.bottom - rect.top) <= 300:
                return 1
        title = _get_window_title(hwnd)
        proc_name = get_window_process_basename(hwnd).lower()
        if "antigravity" in proc_name:
            proc_matches.append((hwnd, title or proc_name))
            return 0  # first large visible Antigravity.exe window wins
        if title and "antigravity" in title.lower():
            title_matches.append((hwnd, title))
        return 1

    try:
        user32.EnumWindows(_WNDENUMPROC(_cb), 0)
    except Exception:
        return None

    chosen = proc_matches[0] if proc_matches else (title_matches[0] if title_matches else None)
    if not chosen:
        return None

    target_hwnd, target_title = chosen
    try:
        if user32.IsIconic(target_hwnd):
            user32.ShowWindow(target_hwnd, SW_RESTORE)
        user32.BringWindowToTop(target_hwnd)
        user32.SetForegroundWindow(target_hwnd)
        time.sleep(0.06)
        return target_title
    except Exception:
        return None


def type_text_at_cursor(
    text: str,
    auto_enter: bool = False,
    dry_run: bool = False,
    restore_delay_s: float = 0.18,
) -> Dict[str, Any]:
    """
    Inject UTF-8 text into the currently focused window using lossless Clipboard + Ctrl+V,
    falling back to SendInput(KEYEVENTF_UNICODE) if clipboard access fails.
    """
    cleaned = (text or "").strip()
    struct_size = ctypes.sizeof(INPUT)
    desk = get_desktop_info()
    fg_title = get_foreground_window_title()
    base_meta = {
        "input_struct_bytes": struct_size,
        "foreground_window": fg_title,
        "desktop": desk["desktop"],
        "interactive_desktop": desk["interactive_desktop"],
    }
    if not cleaned:
        return {
            "ok": False,
            "method": "none",
            "reason": "empty_text",
            **base_meta,
        }

    if dry_run or (not IS_WINDOWS and not IS_MACOS):
        return {
            "ok": True,
            "method": "dry_run",
            "chars": len(cleaned),
            "auto_enter": auto_enter,
            "auto_enter_suppressed": False,
            **base_meta,
        }

    if IS_MACOS:
        backup_text = get_clipboard_unicode()
        if set_clipboard_unicode(cleaned):
            paste_ok, _ = _run_osascript(
                'tell application "System Events" to keystroke "v" using {command down}'
            )
            if paste_ok and auto_enter:
                time.sleep(0.05)
                _run_osascript('tell application "System Events" to key code 36')
            time.sleep(restore_delay_s)
            set_clipboard_unicode(backup_text)
            if paste_ok:
                return {
                    "ok": True,
                    "method": "macos_pbcopy_cmd_v",
                    "chars": len(cleaned),
                    "auto_enter": bool(auto_enter),
                    "auto_enter_suppressed": False,
                    "clipboard_restored": True,
                    **base_meta,
                }
        return {
            "ok": False,
            "method": "macos_accessibility_failed",
            "reason": "accessibility_permission_required_or_pbcopy_failed",
            "chars": len(cleaned),
            "auto_enter": bool(auto_enter),
            **base_meta,
        }

    # Guard against misfiring VK_RETURN on non-editable Antigravity elements (e.g. image thumbnails / buttons)
    effective_auto_enter = bool(auto_enter)
    auto_enter_suppressed = False
    focus_guard: Optional[Dict[str, Any]] = None
    fg_hwnd = user32.GetForegroundWindow()
    fg_proc = get_window_process_basename(fg_hwnd).lower() if fg_hwnd else ""
    if "antigravity" in fg_proc:
        focus_guard = ensure_antigravity_chat_input_focused(force=False)
        if not focus_guard.get("ok") and focus_guard.get("focused_non_editable", True) and effective_auto_enter:
            effective_auto_enter = False
            auto_enter_suppressed = True

    had_previous_text = bool(user32.IsClipboardFormatAvailable(CF_UNICODETEXT))
    backup_text = get_clipboard_unicode() if had_previous_text else None

    if set_clipboard_unicode(cleaned):
        # Synthesize Ctrl+V
        seq = [
            _make_vk_input(VK_CONTROL, key_up=False),
            _make_vk_input(VK_V, key_up=False),
            _make_vk_input(VK_V, key_up=True),
            _make_vk_input(VK_CONTROL, key_up=True),
        ]
        sent = _send_inputs(seq)
        if effective_auto_enter and sent == len(seq):
            time.sleep(0.045)
            _send_inputs(
                [
                    _make_vk_input(VK_RETURN, key_up=False),
                    _make_vk_input(VK_RETURN, key_up=True),
                ]
            )
        # Wait briefly so Electron/IDE/Terminal finishes WM_PASTE before restoring clipboard
        time.sleep(restore_delay_s)
        if had_previous_text and backup_text is not None:
            set_clipboard_unicode(backup_text)
        elif not had_previous_text:
            set_clipboard_unicode(None)

        if sent == len(seq):
            out = {
                "ok": True,
                "method": "clipboard_ctrl_v",
                "chars": len(cleaned),
                "auto_enter": effective_auto_enter,
                "auto_enter_suppressed": auto_enter_suppressed,
                "clipboard_restored": True,
                **base_meta,
            }
            if focus_guard is not None:
                out["focus_guard"] = focus_guard
            return out

    # Fallback: direct Unicode events (UTF-16 code units, handles BMP + surrogate pairs)
    utf16_bytes = cleaned.encode("utf-16-le")
    code_units = [
        int.from_bytes(utf16_bytes[i : i + 2], "little")
        for i in range(0, len(utf16_bytes), 2)
    ]
    events: list[INPUT] = []
    for cu in code_units:
        events.append(_make_unicode_input(cu, key_up=False))
        events.append(_make_unicode_input(cu, key_up=True))
    if effective_auto_enter:
        events.append(_make_vk_input(VK_RETURN, key_up=False))
        events.append(_make_vk_input(VK_RETURN, key_up=True))
    sent = _send_inputs(events)
    out = {
        "ok": sent > 0,
        "method": "sendinput_unicode",
        "sent_events": sent,
        "chars": len(cleaned),
        "auto_enter": effective_auto_enter,
        "auto_enter_suppressed": auto_enter_suppressed,
        **base_meta,
    }
    if focus_guard is not None:
        out["focus_guard"] = focus_guard
    return out


def _make_mouse_input(dx: int = 0, dy: int = 0, flags: int = 0, mouse_data: int = 0) -> INPUT:
    inp = INPUT()
    inp.type = INPUT_MOUSE
    inp.union.mi.dx = int(dx)
    inp.union.mi.dy = int(dy)
    inp.union.mi.mouseData = ctypes.c_ulong(mouse_data & 0xFFFFFFFF).value
    inp.union.mi.dwFlags = int(flags)
    inp.union.mi.time = 0
    inp.union.mi.dwExtraInfo = 0
    return inp


def _make_linear_mouse_move_input(dx: int, dy: int) -> INPUT:
    """
    Inject exact 1:1 physical-pixel delta via MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK,
    bypassing Windows Enhance Pointer Precision & SPI_GETMOUSESPEED (20/20 = 3.5x) amplification!
    Falls back cleanly to relative MOUSEEVENTF_MOVE if Win32 metrics are unavailable.
    """
    if IS_WINDOWS:
        pt = POINT()
        if user32.GetCursorPos(ctypes.byref(pt)):
            vx = int(user32.GetSystemMetrics(SM_XVIRTUALSCREEN))
            vy = int(user32.GetSystemMetrics(SM_YVIRTUALSCREEN))
            vw = int(user32.GetSystemMetrics(SM_CXVIRTUALSCREEN))
            vh = int(user32.GetSystemMetrics(SM_CYVIRTUALSCREEN))
            if vw > 1 and vh > 1:
                tx = max(vx, min(vx + vw - 1, int(pt.x) + int(dx)))
                ty = max(vy, min(vy + vh - 1, int(pt.y) + int(dy)))
                abs_x = max(0, min(65535, int(((tx - vx) + 0.5) * 65536.0 / vw)))
                abs_y = max(0, min(65535, int(((ty - vy) + 0.5) * 65536.0 / vh)))
                return _make_mouse_input(
                    dx=abs_x,
                    dy=abs_y,
                    flags=MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK,
                )
    return _make_mouse_input(dx=dx, dy=dy, flags=MOUSEEVENTF_MOVE)


class PenMouseSmoother:
    """
    Flagship One-Euro adaptive velocity filter + spike suppressor + sub-pixel accumulator
    for 120fps optical pen mouse deltas.

    - Low speed: strong smoothing removes micro-jitter & 1px staircase steps.
    - High speed: adaptive cutoff approaches pass-through (zero perceptible lag).
    - Spike protection: suppresses single-frame optical glitches (|dx|,|dy| > max_step).
    - Sub-pixel remainder: never drops fractional pixels; resets cleanly on lift or >120ms gap.
    """

    def __init__(
        self,
        min_cutoff: float = 30.0,
        beta: float = 0.22,
        max_step: float = 20.0,
        glitch_drop_threshold: float = 34.0,
        reset_gap_s: float = 0.12,
    ) -> None:
        self.min_cutoff = float(min_cutoff)
        self.beta = float(beta)
        self.max_step = float(max_step)
        self.glitch_drop_threshold = float(glitch_drop_threshold)
        self.reset_gap_s = float(reset_gap_s)
        self.reset()

    def reset(self) -> None:
        self._last_ts: float = 0.0
        self._filt_x: float = 0.0
        self._filt_y: float = 0.0
        self._rem_x: float = 0.0
        self._rem_y: float = 0.0
        self._prev_mag: float = 0.0
        self._initialized: bool = False

    def process(
        self,
        dx: float,
        dy: float,
        active: bool = True,
        now: Optional[float] = None,
    ) -> Tuple[int, int]:
        ts = time.perf_counter() if now is None else float(now)

        if not active:
            self.reset()
            return (0, 0)

        if self._initialized and (ts - self._last_ts) > self.reset_gap_s:
            self.reset()

        dt = (ts - self._last_ts) if self._initialized else (1.0 / 120.0)
        dt = max(0.004, min(self.reset_gap_s, dt))
        self._last_ts = ts

        fx = float(dx)
        fy = float(dy)
        if abs(fx) < 1e-4 and abs(fy) < 1e-4:
            self._filt_x = 0.0
            self._filt_y = 0.0
            self._rem_x = 0.0
            self._rem_y = 0.0
            self._prev_mag = 0.0
            return (0, 0)

        mag = math.hypot(fx, fy)

        # Extreme optical jump right out of near-zero movement -> drop single-frame glitch
        if mag > self.glitch_drop_threshold and self._prev_mag < 12.0:
            self._prev_mag = 0.0
            return (0, 0)

        # Clamp abnormal single-packet spikes so cursor never teleports
        if abs(fx) > self.max_step or abs(fy) > self.max_step:
            scale = self.max_step / max(abs(fx), abs(fy))
            fx *= scale
            fy *= scale
            mag = math.hypot(fx, fy)

        # Prevent sudden single-packet outlier from whipping cursor out of steady glide
        if self._prev_mag > 0.0:
            slew_limit = max(14.0, self._prev_mag * 2.5 + 5.0)
            if mag > slew_limit:
                s = slew_limit / mag
                fx *= s
                fy *= s
                mag = slew_limit

        self._prev_mag = mag

        if not self._initialized:
            self._filt_x = fx
            self._filt_y = fy
            self._initialized = True
        else:
            # One-Euro adaptive cutoff frequency based on instantaneous speed (px/s)
            speed = mag / dt
            cutoff = self.min_cutoff + self.beta * speed
            tau = 1.0 / (2.0 * math.pi * cutoff)
            alpha = 1.0 / (1.0 + tau / dt)
            self._filt_x = alpha * fx + (1.0 - alpha) * self._filt_x
            self._filt_y = alpha * fy + (1.0 - alpha) * self._filt_y

        total_x = self._filt_x + self._rem_x
        total_y = self._filt_y + self._rem_y
        out_dx = int(round(total_x))
        out_dy = int(round(total_y))
        self._rem_x = total_x - out_dx
        self._rem_y = total_y - out_dy
        return (out_dx, out_dy)


def inject_pen_mouse_packet(
    pkt: Dict[str, Any],
    sensitivity: float = 1.0,
    dry_run: bool = False,
    swap_xy: bool = False,
    flip_x: bool = False,
    flip_y: bool = False,
    smoother: Optional[PenMouseSmoother] = None,
) -> Dict[str, Any]:
    """
    Execute ultra-low-latency Win32 mouse movement, button press/release, click, and wheel scroll
    from @pen-mouse packet:
      {"t":"m","active":true,"dx":int,"dy":int,"lb":0|1|-1,"rb":0|1|-1,"click":"left|right|","wheel":int}
    """
    active = bool(pkt.get("active", True))
    raw_dx = float(pkt.get("dx", 0) or 0)
    raw_dy = float(pkt.get("dy", 0) or 0)

    if swap_xy:
        raw_dx, raw_dy = raw_dy, raw_dx
    if flip_x:
        raw_dx = -raw_dx
    if flip_y:
        raw_dy = -raw_dy

    scaled_dx = raw_dx * sensitivity
    scaled_dy = raw_dy * sensitivity

    if smoother is not None:
        dx, dy = smoother.process(scaled_dx, scaled_dy, active=active)
    else:
        if not active:
            dx, dy = 0, 0
        else:
            dx = int(round(max(-20.0, min(20.0, scaled_dx))))
            dy = int(round(max(-20.0, min(20.0, scaled_dy))))

    lb = int(pkt.get("lb", 0) or 0)
    rb = int(pkt.get("rb", 0) or 0)
    click = str(pkt.get("click", "") or "").strip().lower()
    wheel = int(pkt.get("wheel", 0) or 0)

    events: list[INPUT] = []

    if dx != 0 or dy != 0:
        if IS_WINDOWS and not dry_run:
            events.append(_make_linear_mouse_move_input(dx, dy))
        else:
            events.append(_make_mouse_input(dx=dx, dy=dy, flags=MOUSEEVENTF_MOVE))

    if lb == 1:
        events.append(_make_mouse_input(flags=MOUSEEVENTF_LEFTDOWN))
    elif lb == -1:
        events.append(_make_mouse_input(flags=MOUSEEVENTF_LEFTUP))

    if rb == 1:
        events.append(_make_mouse_input(flags=MOUSEEVENTF_RIGHTDOWN))
    elif rb == -1:
        events.append(_make_mouse_input(flags=MOUSEEVENTF_RIGHTUP))

    if click == "left":
        events.append(_make_mouse_input(flags=MOUSEEVENTF_LEFTDOWN))
        events.append(_make_mouse_input(flags=MOUSEEVENTF_LEFTUP))
    elif click == "double":
        events.append(_make_mouse_input(flags=MOUSEEVENTF_LEFTDOWN))
        events.append(_make_mouse_input(flags=MOUSEEVENTF_LEFTUP))
        events.append(_make_mouse_input(flags=MOUSEEVENTF_LEFTDOWN))
        events.append(_make_mouse_input(flags=MOUSEEVENTF_LEFTUP))
    elif click == "right":
        events.append(_make_mouse_input(flags=MOUSEEVENTF_RIGHTDOWN))
        events.append(_make_mouse_input(flags=MOUSEEVENTF_RIGHTUP))

    if wheel != 0:
        # Scale small notch counts (-5..5) by WHEEL_DELTA (120), pass raw pixel/delta values directly
        delta = wheel * WHEEL_DELTA if abs(wheel) <= 15 else wheel
        events.append(_make_mouse_input(flags=MOUSEEVENTF_WHEEL, mouse_data=delta))

    if dry_run or (not IS_WINDOWS and not IS_MACOS):
        return {
            "ok": True,
            "dry_run": True,
            "planned_events": len(events),
            "dx": dx,
            "dy": dy,
            "lb": lb,
            "rb": rb,
            "click": click,
            "wheel": wheel,
            "input_struct_bytes": ctypes.sizeof(INPUT),
        }

    if IS_MACOS:
        cg, cf = _get_macos_cg_libs()
        if cg is None or cf is None:
            return {"ok": False, "reason": "coregraphics_unavailable", "dx": dx, "dy": dy}
        probe_ev = cg.CGEventCreate(None)
        if not probe_ev:
            return {"ok": False, "reason": "cgevent_create_failed", "dx": dx, "dy": dy}
        cur_pt = cg.CGEventGetLocation(probe_ev)
        cf.CFRelease(probe_ev)
        # Scale physical-style micro steps smoothly to macOS Retina logical points
        nx = max(0.0, float(cur_pt.x) + dx * 0.75)
        ny = max(0.0, float(cur_pt.y) + dy * 0.75)
        pt = _CGPoint(nx, ny)
        posted = 0

        def _post_mouse(ev_type: int, btn: int = 0) -> None:
            nonlocal posted
            ev = cg.CGEventCreateMouseEvent(None, ev_type, pt, btn)
            if ev:
                cg.CGEventPost(0, ev)
                cf.CFRelease(ev)
                posted += 1

        if dx != 0 or dy != 0:
            _post_mouse(5, 0)  # kCGEventMouseMoved
        if lb == 1:
            _post_mouse(1, 0)  # kCGEventLeftMouseDown
        elif lb == -1:
            _post_mouse(2, 0)  # kCGEventLeftMouseUp
        if rb == 1:
            _post_mouse(3, 1)  # kCGEventRightMouseDown
        elif rb == -1:
            _post_mouse(4, 1)  # kCGEventRightMouseUp
        if click == "left":
            _post_mouse(1, 0)
            _post_mouse(2, 0)
        elif click == "double":
            _post_mouse(1, 0)
            _post_mouse(2, 0)
            _post_mouse(1, 0)
            _post_mouse(2, 0)
        elif click == "right":
            _post_mouse(3, 1)
            _post_mouse(4, 1)
        if wheel != 0:
            wev = cg.CGEventCreateScrollWheelEvent(None, 0, 1, int(wheel))
            if wev:
                cg.CGEventPost(0, wev)
                cf.CFRelease(wev)
                posted += 1
        return {
            "ok": posted > 0 or (dx == 0 and dy == 0 and not click and not lb and not rb and not wheel),
            "sent_events": posted,
            "method": "macos_coregraphics",
            "dx": dx,
            "dy": dy,
            "lb": lb,
            "rb": rb,
            "click": click,
            "wheel": wheel,
        }

    sent = _send_inputs(events) if events else 0
    return {
        "ok": True,
        "sent_events": sent,
        "dx": dx,
        "dy": dy,
        "lb": lb,
        "rb": rb,
        "click": click,
        "wheel": wheel,
    }


_VK_MAP: Dict[str, int] = {
    # Modifiers
    "ctrl": 0x11,
    "control": 0x11,
    "shift": 0x10,
    "alt": 0x12,
    "menu": 0x12,
    "win": 0x5B,
    "meta": 0x5B,
    "super": 0x5B,
    # Common editing & navigation keys
    "enter": 0x0D,
    "return": 0x0D,
    "esc": 0x1B,
    "escape": 0x1B,
    "tab": 0x09,
    "space": 0x20,
    "backspace": 0x08,
    "bs": 0x08,
    "delete": 0x2E,
    "del": 0x2E,
    "insert": 0x2D,
    "up": 0x26,
    "down": 0x28,
    "left": 0x25,
    "right": 0x27,
    "home": 0x24,
    "end": 0x23,
    "pageup": 0x21,
    "pgup": 0x21,
    "pagedown": 0x22,
    "pgdn": 0x22,
    # Punctuation / OEM keys (US layout)
    "/": 0xBF,
    "slash": 0xBF,
    "`": 0xC0,
    "backtick": 0xC0,
    "tilde": 0xC0,
    "-": 0xBD,
    "minus": 0xBD,
    "=": 0xBB,
    "plus": 0xBB,
    "[": 0xDB,
    "]": 0xDD,
    "\\": 0xDC,
    ";": 0xBA,
    "'": 0xDE,
    ",": 0xBC,
    ".": 0xBE,
}
for _ch in "abcdefghijklmnopqrstuvwxyz":
    _VK_MAP[_ch] = ord(_ch.upper())
for _d in "0123456789":
    _VK_MAP[_d] = ord(_d)
for _fn in range(1, 13):
    _VK_MAP[f"f{_fn}"] = 0x6F + _fn

_HOTKEY_ALIASES: Dict[str, str] = {
    "save": "ctrl+s",
    "undo": "ctrl+z",
    "redo": "ctrl+y",
    "copy": "ctrl+c",
    "paste": "ctrl+v",
    "cut": "ctrl+x",
    "select_all": "ctrl+a",
    "find": "ctrl+f",
    "comment": "ctrl+/",
    "terminal": "ctrl+`",
    "confirm": "enter",
    "cancel": "esc",
    "ctrl_s": "ctrl+s",
    "ctrl_z": "ctrl+z",
    "ctrl_y": "ctrl+y",
    "ctrl_c": "ctrl+c",
    "ctrl_v": "ctrl+v",
    "ctrl_x": "ctrl+x",
    "ctrl_a": "ctrl+a",
    "ctrl_f": "ctrl+f",
    "ctrl_shift_p": "ctrl+shift+p",
}


def parse_hotkey_vks(combo: str) -> list[int]:
    """Parse hotkey string (e.g. 'hotkey:Ctrl+S', 'ctrl+shift+z', 'enter', 'save') into VK codes."""
    raw = (combo or "").strip().lower()
    if raw.startswith("hotkey:"):
        raw = raw[len("hotkey:") :].strip()
    if raw in _HOTKEY_ALIASES:
        raw = _HOTKEY_ALIASES[raw]
    # Support '+' or whitespace-around-'+'
    parts = [p.strip() for p in raw.replace(" ", "").split("+") if p.strip()]
    vks: list[int] = []
    for p in parts:
        vk = _VK_MAP.get(p)
        if vk is None:
            return []
        vks.append(vk)
    return vks


def send_hotkey(combo: str, dry_run: bool = False) -> Dict[str, Any]:
    """
    Send a keyboard hotkey combination (e.g. 'Ctrl+S', 'Ctrl+Z', 'Ctrl+C', 'Ctrl+V', 'Enter')
    to the currently focused Windows window via user32.SendInput.
    """
    vks = parse_hotkey_vks(combo)
    struct_size = ctypes.sizeof(INPUT)
    fg_title = get_foreground_window_title()
    if not vks:
        return {
            "ok": False,
            "combo": combo,
            "reason": "unknown_hotkey",
            "input_struct_bytes": struct_size,
        }

    events: list[INPUT] = []
    # Press all keys down in order (modifiers first, then trigger key)
    for vk in vks:
        events.append(_make_vk_input(vk, key_up=False))
    # Release in reverse order
    for vk in reversed(vks):
        events.append(_make_vk_input(vk, key_up=True))

    if dry_run or (not IS_WINDOWS and not IS_MACOS):
        return {
            "ok": True,
            "dry_run": True,
            "combo": combo,
            "vks": vks,
            "planned_events": len(events),
            "input_struct_bytes": struct_size,
            "foreground_window": fg_title,
        }

    if IS_MACOS:
        raw = (combo or "").strip().lower()
        if raw.startswith("hotkey:"):
            raw = raw[len("hotkey:") :].strip()
        if raw in _HOTKEY_ALIASES:
            raw = _HOTKEY_ALIASES[raw]
        parts = [p.strip() for p in raw.replace(" ", "").split("+") if p.strip()]
        mods: list[str] = []
        key_tok = ""
        for p in parts:
            if p in ("ctrl", "control", "win", "meta", "super", "cmd", "command"):
                if "command down" not in mods:
                    mods.append("command down")
            elif p == "shift":
                if "shift down" not in mods:
                    mods.append("shift down")
            elif p in ("alt", "menu", "option"):
                if "option down" not in mods:
                    mods.append("option down")
            else:
                key_tok = p
        using_clause = f" using {{{', '.join(mods)}}}" if mods else ""
        if key_tok in ("enter", "return"):
            ok, _ = _run_osascript(f'tell application "System Events" to key code 36{using_clause}')
        elif key_tok in ("esc", "escape"):
            ok, _ = _run_osascript(f'tell application "System Events" to key code 53{using_clause}')
        elif len(key_tok) == 1:
            escaped = key_tok.replace('"', '\\"')
            ok, _ = _run_osascript(
                f'tell application "System Events" to keystroke "{escaped}"{using_clause}'
            )
        else:
            ok = False
        return {
            "ok": ok,
            "method": "macos_osascript_hotkey",
            "combo": combo,
            "vks": vks,
            "input_struct_bytes": struct_size,
            "foreground_window": fg_title,
        }

    sent = _send_inputs(events)
    return {
        "ok": sent == len(events),
        "combo": combo,
        "vks": vks,
        "sent_events": sent,
        "input_struct_bytes": struct_size,
        "foreground_window": fg_title,
    }


_UIA_FIND_ANTIGRAVITY_WIN_PS = r"""
$ErrorActionPreference = 'SilentlyContinue'
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes

$agyPids = @(Get-Process -Name 'Antigravity' -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Id)
$root = [System.Windows.Automation.AutomationElement]::RootElement
$children = $root.FindAll([System.Windows.Automation.TreeScope]::Children, [System.Windows.Automation.Condition]::TrueCondition)

# Prefer the currently focused/foreground Antigravity window if any
$fgPid = 0
try {
    $focused = [System.Windows.Automation.AutomationElement]::FocusedElement
    if ($null -ne $focused) { $fgPid = [int]$focused.Current.ProcessId }
} catch {}

$targetWin = $null
$fallbackTitleWin = $null
foreach ($w in $children) {
    $r = $w.Current.BoundingRectangle
    if ([double]::IsInfinity($r.Width) -or $r.Width -le 300 -or $r.Height -le 300) { continue }
    $wpid = [int]$w.Current.ProcessId
    if ($agyPids.Count -gt 0 -and ($agyPids -contains $wpid)) {
        if ($fgPid -eq $wpid) {
            $targetWin = $w
            break
        }
        if ($null -eq $targetWin) { $targetWin = $w }
    } elseif ($null -eq $fallbackTitleWin -and ([string]$w.Current.Name) -match '(?i)antigravity') {
        $fallbackTitleWin = $w
    }
}
if ($null -eq $targetWin) { $targetWin = $fallbackTitleWin }
if ($null -eq $targetWin) {
    Write-Output '{"ok":false,"reason":"antigravity_window_not_found","candidates":[]}'
    exit 0
}
$winRect = $targetWin.Current.BoundingRectangle
$btnCond = New-Object System.Windows.Automation.PropertyCondition(
    [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
    [System.Windows.Automation.ControlType]::Button
)
$allBtns = $targetWin.FindAll([System.Windows.Automation.TreeScope]::Descendants, $btnCond)
# Electron/Chromium may lazily initialize its accessibility tree on the first UIA query
if ($null -eq $allBtns -or $allBtns.Count -eq 0) {
    Start-Sleep -Milliseconds 180
    $allBtns = $targetWin.FindAll([System.Windows.Automation.TreeScope]::Descendants, $btnCond)
}

# Locate Chat Composer Edit/Document anchor ($composerRect) — immune to bottom music player bars
$editCond = New-Object System.Windows.Automation.PropertyCondition(
    [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
    [System.Windows.Automation.ControlType]::Edit
)
$docCond = New-Object System.Windows.Automation.PropertyCondition(
    [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
    [System.Windows.Automation.ControlType]::Document
)
$composerCond = New-Object System.Windows.Automation.OrCondition($editCond, $docCond)
$editNodes = $targetWin.FindAll([System.Windows.Automation.TreeScope]::Descendants, $composerCond)

$composerEdit = $null
$composerBestScore = -1.0
foreach ($ed in $editNodes) {
    $er = $ed.Current.BoundingRectangle
    if ([double]::IsInfinity($er.Left) -or $er.Width -lt 260 -or $er.Height -lt 20 -or $er.Height -gt 320) { continue }
    $en = ([string]$ed.Current.Name).Trim()
    $eh = ([string]$ed.Current.HelpText).Trim()
    $ecomb = "$en $eh"
    $isNamedMatch = $ecomb -match '(?i)(ask\s*anything|mention|actions|message|prompt|chat|输入|提问|对话)'
    $inLowerHalf = $er.Top -ge ($winRect.Top + $winRect.Height * 0.45)
    if (-not $isNamedMatch -and -not $inLowerHalf) { continue }
    $score = $er.Top
    if ($isNamedMatch) { $score += 100000.0 }
    if ($ed.Current.ControlType -eq [System.Windows.Automation.ControlType]::Edit) { $score += 10000.0 }
    if ($score -gt $composerBestScore) {
        $composerBestScore = $score
        $composerEdit = $ed
    }
}

$composerRect = $null
$composerRectArr = @()
if ($null -ne $composerEdit) {
    $composerRect = $composerEdit.Current.BoundingRectangle
    $composerRectArr = @(
        [int][Math]::Round($composerRect.Left),
        [int][Math]::Round($composerRect.Top),
        [int][Math]::Round($composerRect.Width),
        [int][Math]::Round($composerRect.Height)
    )
}

# Fallback anchor: Chromium contenteditable may expose Group/Custom instead of Edit;
# anchor directly to the chat composer toolbar row (Orchestrator/Gemini/Claude/Auto/Attach/Mic/Voice buttons)
$musicRe = '(?i)\b(play|pause|shuffle|repeat|like|dislike|next\s*track|previous\s*track)\b'
if ($null -eq $composerRect) {
    $anchorBtn = $null
    $anchorBestY = -1.0
    foreach ($b in $allBtns) {
        $r = $b.Current.BoundingRectangle
        if ([double]::IsInfinity($r.Left) -or $r.Width -lt 12 -or $r.Height -lt 12 -or $r.Width -gt 280 -or $r.Height -gt 96) { continue }
        if ($r.Top -lt ($winRect.Top + $winRect.Height * 0.45)) { continue }
        $bn = ([string]$b.Current.Name).Trim()
        $bh = ([string]$b.Current.HelpText).Trim()
        $comb = "$bn $bh".Trim()
        if ($comb -match $musicRe) { continue }
        if ($comb -match '(?i)(orchestrator|gemini|claude|auto|add|attach|dictat|microphone|voice|语音|模型)') {
            if ($r.Top -gt $anchorBestY) {
                $anchorBestY = $r.Top
                $anchorBtn = $b
            }
        }
    }
    if ($null -ne $anchorBtn) {
        $ar = $anchorBtn.Current.BoundingRectangle
        $cLeft = $winRect.Left
        $cTop = $ar.Top - 80.0
        $cWidth = $winRect.Width
        $cHeight = 140.0
        $composerRect = New-Object System.Windows.Rect($cLeft, $cTop, $cWidth, $cHeight)
        $composerRectArr = @(
            [int][Math]::Round($cLeft),
            [int][Math]::Round($cTop),
            [int][Math]::Round($cWidth),
            [int][Math]::Round($cHeight)
        )
    }
}

# Always collect up to 25 visible non-music buttons in y = 55%..96% (width<=260, height<=96) for reliable inspection
$lowerBandCandidates = @()
$yMin55 = $winRect.Top + $winRect.Height * 0.55
$yMax96 = $winRect.Top + $winRect.Height * 0.96
foreach ($b in $allBtns) {
    $r = $b.Current.BoundingRectangle
    if ([double]::IsInfinity($r.Left) -or $r.Width -lt 8 -or $r.Height -lt 8 -or $r.Width -gt 260 -or $r.Height -gt 96) { continue }
    if ($r.Top -lt $yMin55 -or $r.Top -gt $yMax96) { continue }
    $bn = ([string]$b.Current.Name).Trim()
    $bh = ([string]$b.Current.HelpText).Trim()
    if ("$bn $bh" -match $musicRe) { continue }
    $lowerBandCandidates += @{
        name = $bn
        help = $bh
        rect = @([int][Math]::Round($r.Left), [int][Math]::Round($r.Top), [int][Math]::Round($r.Width), [int][Math]::Round($r.Height))
    }
}
$lowerBandCandidates = @($lowerBandCandidates | Select-Object -First 25)
"""

_UIA_SEND_QUEUED_PS = _UIA_FIND_ANTIGRAVITY_WIN_PS + r"""
$foundBtn = $null
$strategy = ''
$queuedCandidates = @()

# Collect compact buttons anchored ABOVE composerRect (Top >= composer.Top - 280, Bottom <= composer.Top + 24)
$aboveBtns = @()
foreach ($b in $allBtns) {
    $r = $b.Current.BoundingRectangle
    if ([double]::IsInfinity($r.Left) -or $r.Width -lt 12 -or $r.Height -lt 12 -or $r.Width -gt 72 -or $r.Height -gt 72) { continue }
    $bn = ([string]$b.Current.Name).Trim()
    if ($bn.Length -gt 36) { continue }
    if ($null -ne $composerRect) {
        if ($r.Bottom -le ($composerRect.Top + 24) -and $r.Top -ge ($composerRect.Top - 280) -and $r.Left -ge ($composerRect.Left - 80) -and $r.Right -le ($composerRect.Right + 120)) {
            $aboveBtns += $b
            $queuedCandidates += @{
                name = $bn
                help = ([string]$b.Current.HelpText).Trim()
                rect = @([int][Math]::Round($r.Left), [int][Math]::Round($r.Top), [int][Math]::Round($r.Width), [int][Math]::Round($r.Height))
            }
        }
    }
}
$queuedCandidates = @($queuedCandidates | Select-Object -First 12)
$queuedReportCands = if ($queuedCandidates.Count -gt 0) { $queuedCandidates } else { $lowerBandCandidates }

# Strategy 1: Direct compact Send Now button in the region above composer
foreach ($b in $aboveBtns) {
    $bn = ([string]$b.Current.Name).Trim()
    $bh = ([string]$b.Current.HelpText).Trim()
    $comb = "$bn $bh"
    if ($comb -match '(?i)(send\s*(now|immediately|queued)|立即发送|插队发送|steer\s*now|interrupt\s*and\s*send)') {
        $foundBtn = $b
        $strategy = 'composer_above_direct_name'
        break
    }
}

# Strategy 2: Inside aboveBtns, find Edit/Delete button and pick compact button immediately to its left on same row
if ($null -eq $foundBtn -and $aboveBtns.Count -ge 2) {
    $sorted = $aboveBtns | Sort-Object { $_.Current.BoundingRectangle.Left }
    for ($i = 0; $i -lt $sorted.Count; $i++) {
        $cbn = "$($sorted[$i].Current.Name) $($sorted[$i].Current.HelpText)"
        if ($cbn -match '(?i)(edit|delete|remove|cancel|编辑|删除)' -and $i -gt 0) {
            $rCur = $sorted[$i].Current.BoundingRectangle
            $rPrev = $sorted[$i - 1].Current.BoundingRectangle
            if ([Math]::Abs(($rCur.Top + $rCur.Height / 2.0) - ($rPrev.Top + $rPrev.Height / 2.0)) -le 24) {
                $foundBtn = $sorted[$i - 1]
                $strategy = 'composer_above_left_of_edit'
                break
            }
        }
    }
}

# Strategy 3: Fallback scan for explicit Queued Messages container if composer wasn't found
if ($null -eq $foundBtn) {
    foreach ($b in $allBtns) {
        $r = $b.Current.BoundingRectangle
        if ([double]::IsInfinity($r.Left) -or $r.Width -lt 12 -or $r.Height -lt 12 -or $r.Width -gt 72 -or $r.Height -gt 72) { continue }
        $bn = ([string]$b.Current.Name).Trim()
        if ($bn.Length -gt 36) { continue }
        $bh = ([string]$b.Current.HelpText).Trim()
        if ("$bn $bh" -match '(?i)(send\s*(now|immediately|queued)|立即发送|插队发送|steer\s*now)') {
            $foundBtn = $b
            $strategy = 'global_compact_send_now'
            break
        }
    }
}

if ($null -eq $foundBtn) {
    $fail = @{
        ok = $false
        reason = 'send_queued_button_not_found'
        window = ([string]$targetWin.Current.Name).Trim()
        composer_rect = $composerRectArr
        candidates = $queuedReportCands
    } | ConvertTo-Json -Compress -Depth 5
    Write-Output $fail
    exit 0
}

$btnName = ([string]$foundBtn.Current.Name).Trim()
if (-not $btnName) { $btnName = ([string]$foundBtn.Current.HelpText).Trim() }
$rect = $foundBtn.Current.BoundingRectangle
$cx = [int][Math]::Round($rect.Left + $rect.Width / 2.0)
$cy = [int][Math]::Round($rect.Top + $rect.Height / 2.0)

$invoked = $false
if (-not $inspectOnly) {
    try {
        $pat = $null
        if ($foundBtn.TryGetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern, [ref]$pat)) {
            $pat.Invoke()
            $invoked = $true
        }
    } catch {
        $invoked = $false
    }
}

$out = @{
    ok = $true
    invoked = $invoked
    inspect_only = $inspectOnly
    strategy = $strategy
    button = $btnName
    cx = $cx
    cy = $cy
    composer_rect = $composerRectArr
    candidates = $queuedReportCands
} | ConvertTo-Json -Compress -Depth 5
Write-Output $out
"""


def click_antigravity_send_queued_now(
    dry_run: bool = False, inspect_only: bool = False
) -> Dict[str, Any]:
    """
    Trigger Antigravity's 'Queued Messages -> Send now (→)' button via Windows UI Automation,
    anchored strictly above the chat composer Edit control.
    """
    desk = get_desktop_info()
    if dry_run or not IS_WINDOWS:
        return {
            "ok": True,
            "dry_run": True,
            "inspect_only": inspect_only,
            "method": "dry_run",
            "button": "Send now",
            "composer_rect": [],
            "candidates": [],
            "desktop": desk["desktop"],
            "interactive_desktop": desk["interactive_desktop"],
        }

    if not inspect_only:
        focus_antigravity_window()
    ps_prefix = "$inspectOnly = $true\n" if inspect_only else "$inspectOnly = $false\n"
    kwargs = _win_hidden_subprocess_kwargs(timeout=3.5)

    try:
        proc = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", ps_prefix + _UIA_SEND_QUEUED_PS],
            **kwargs,
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "reason": "uia_timeout", "candidates": [], "desktop": desk["desktop"]}
    except OSError as exc:
        return {"ok": False, "reason": f"uia_exec_error: {exc}", "candidates": [], "desktop": desk["desktop"]}

    raw_out = (proc.stdout or "").strip().splitlines()
    if not raw_out:
        return {"ok": False, "reason": "uia_empty_output", "candidates": [], "desktop": desk["desktop"]}
    try:
        info = json.loads(raw_out[-1])
    except Exception:
        return {"ok": False, "reason": f"uia_parse_error: {raw_out[-1][:80]}", "candidates": [], "desktop": desk["desktop"]}

    cands = info.get("candidates")
    if isinstance(cands, dict):
        cands = [cands]
    elif not isinstance(cands, list):
        cands = []
    comp_rect = info.get("composer_rect") if isinstance(info.get("composer_rect"), list) else []

    if not info.get("ok"):
        return {
            "ok": False,
            "reason": str(info.get("reason") or "button_not_found"),
            "composer_rect": comp_rect,
            "candidates": cands,
            "desktop": desk["desktop"],
        }

    btn_name = str(info.get("button") or "Send now")
    cx = int(info.get("cx", 0))
    cy = int(info.get("cy", 0))
    if inspect_only:
        return {
            "ok": True,
            "inspect_only": True,
            "method": "uia_inspect",
            "button": btn_name,
            "strategy": info.get("strategy", ""),
            "coords": [cx, cy],
            "composer_rect": comp_rect,
            "candidates": cands,
            "desktop": desk["desktop"],
        }

    if info.get("invoked"):
        return {
            "ok": True,
            "method": "uia_invoke",
            "button": btn_name,
            "strategy": info.get("strategy", ""),
            "coords": [cx, cy],
            "composer_rect": comp_rect,
            "candidates": cands,
            "desktop": desk["desktop"],
        }

    if cx <= 0 and cy <= 0:
        return {"ok": False, "reason": "invalid_button_rect", "button": btn_name, "candidates": cands}

    orig = POINT()
    had_orig = bool(user32.GetCursorPos(ctypes.byref(orig)))
    user32.SetCursorPos(cx, cy)
    time.sleep(0.02)
    sent = _send_inputs(
        [
            _make_mouse_input(flags=MOUSEEVENTF_LEFTDOWN),
            _make_mouse_input(flags=MOUSEEVENTF_LEFTUP),
        ]
    )
    time.sleep(0.02)
    if had_orig:
        user32.SetCursorPos(orig.x, orig.y)

    return {
        "ok": sent == 2,
        "method": "uia_click",
        "button": btn_name,
        "strategy": info.get("strategy", ""),
        "coords": [cx, cy],
        "composer_rect": comp_rect,
        "candidates": cands,
        "desktop": desk["desktop"],
    }


_UIA_TOGGLE_VOICE_MODE_PS = _UIA_FIND_ANTIGRAVITY_WIN_PS + r"""
$foundBtn = $null
$strategy = ''
$micBtn = $null
$composerToolbarBtns = @()
$composerAllBtnsInfo = @()

foreach ($b in $allBtns) {
    $r = $b.Current.BoundingRectangle
    if ([double]::IsInfinity($r.Left) -or $r.Width -lt 16 -or $r.Height -lt 16 -or $r.Width -gt 96 -or $r.Height -gt 96) { continue }
    $bn = ([string]$b.Current.Name).Trim()
    if ($bn.Length -gt 36) { continue }
    $bh = ([string]$b.Current.HelpText).Trim()

    if ($null -ne $composerRect) {
        $inComposerBandY = ($r.Top -ge ($composerRect.Top - 20)) -and ($r.Bottom -le ($composerRect.Bottom + 130))
        $inComposerBandX = ($r.Left -ge ($composerRect.Left - 24)) -and ($r.Right -le ($composerRect.Right + 100))
        if ($inComposerBandY -and $inComposerBandX) {
            $composerAllBtnsInfo += @{
                name = $bn
                help = $bh
                rect = @([int][Math]::Round($r.Left), [int][Math]::Round($r.Top), [int][Math]::Round($r.Width), [int][Math]::Round($r.Height))
            }
            if ($r.Left -ge ($composerRect.Left + $composerRect.Width * 0.45)) {
                $composerToolbarBtns += $b
            }
        }
    }
}

$composerAllBtnsInfo = @($composerAllBtnsInfo | Select-Object -First 25)
$reportCandidates = if ($composerAllBtnsInfo.Count -gt 0) { $composerAllBtnsInfo } else { $lowerBandCandidates }

# Search inside composer right-half compact icon buttons first
foreach ($b in $composerToolbarBtns) {
    $bn = ([string]$b.Current.Name).Trim()
    $bh = ([string]$b.Current.HelpText).Trim()
    $comb = "$bn $bh".Trim()
    # Priority 1: Explicit Voice Mode / Exit active Voice Mode (strictly exclude 'Record voice memo' / dictation / mic)
    if ($null -eq $foundBtn -and $comb -match '(?i)(voice\s*mode|live\s*voice|end\s*voice|stop\s*voice|leave\s*voice|exit\s*voice|语音模式|结束语音|退出语音)' -and $comb -notmatch '(?i)(voice\s*memo|dictat|microphone)') {
        $foundBtn = $b
        $strategy = 'composer_voice_mode_name'
    }
    if ($null -eq $micBtn -and $comb -match '(?i)(record\s*voice\s*memo|dictat|microphone|听写|麦克风)') {
        $micBtn = $b
    }
}

# Priority 2: Circular Voice Mode button immediately to the right of 'Record voice memo' / microphone icon
# (In Antigravity, when the input box is empty, this circular Voice Mode button has aria-label "Send message"!)
if ($null -eq $foundBtn -and $null -ne $micBtn) {
    $mr = $micBtn.Current.BoundingRectangle
    $mcy = $mr.Top + $mr.Height / 2.0
    $best = $null
    $bestDx = 9999.0
    foreach ($b in $composerToolbarBtns) {
        if ($b -eq $micBtn) { continue }
        $r = $b.Current.BoundingRectangle
        $bcy = $r.Top + $r.Height / 2.0
        $dx = $r.Left - $mr.Right
        if ([Math]::Abs($bcy - $mcy) -le 20 -and $dx -ge -4 -and $dx -le 60) {
            if ($dx -lt $bestDx) {
                $bestDx = $dx
                $best = $b
            }
        }
    }
    if ($null -ne $best) {
        $foundBtn = $best
        $strategy = 'right_of_record_voice_memo'
    }
}

# Priority 3: Rightmost compact icon button in the chat composer bar (excluding 'Record voice memo' / mic,
# music/player widgets, and anything beyond ~1350px to the right of the "Add context" button)
if ($null -eq $foundBtn -and $composerToolbarBtns.Count -gt 0) {
    $excludeRe = '(?i)(full\s*screen|adjust\s*volume|open\s*player|\bplay\b|\bpause\b|shuffle|repeat|\blike\b|dislike|more\s*options|settings|invite)'
    $addCtxBtn = $null
    foreach ($b in $allBtns) {
        $bn0 = ([string]$b.Current.Name).Trim()
        if ($bn0 -match '(?i)^add\s*context$') {
            $ar0 = $b.Current.BoundingRectangle
            if (-not [double]::IsInfinity($ar0.Left) -and $ar0.Top -ge ($winRect.Top + $winRect.Height * 0.45)) {
                if ($null -eq $addCtxBtn -or $ar0.Top -gt $addCtxBtn.Current.BoundingRectangle.Top) { $addCtxBtn = $b }
            }
        }
    }
    $nonMic = @()
    foreach ($b in $composerToolbarBtns) {
        $comb = "$($b.Current.Name) $($b.Current.HelpText)"
        if ($comb -match '(?i)(record\s*voice\s*memo|dictat|microphone|听写|麦克风)') { continue }
        if ($comb -match $excludeRe) { continue }
        $br = $b.Current.BoundingRectangle
        if ($null -ne $addCtxBtn) {
            $acr = $addCtxBtn.Current.BoundingRectangle
            if ($br.Left -lt $acr.Left -or $br.Left -gt ($acr.Left + 1350) -or $br.Width -lt 34 -or $br.Height -lt 34) { continue }
        }
        $nonMic += $b
    }
    if ($nonMic.Count -gt 0) {
        $foundBtn = ($nonMic | Sort-Object { $_.Current.BoundingRectangle.Left } -Descending)[0]
        $strategy = 'composer_rightmost_icon'
    }
}

if ($null -eq $foundBtn) {
    $fail = @{
        ok = $false
        reason = 'voice_mode_button_not_found'
        window = ([string]$targetWin.Current.Name).Trim()
        composer_rect = $composerRectArr
        candidates = $reportCandidates
    } | ConvertTo-Json -Compress -Depth 5
    Write-Output $fail
    exit 0
}

$btnName = ([string]$foundBtn.Current.Name).Trim()
if (-not $btnName) { $btnName = ([string]$foundBtn.Current.HelpText).Trim() }
$rect = $foundBtn.Current.BoundingRectangle
$cx = [int][Math]::Round($rect.Left + $rect.Width / 2.0)
$cy = [int][Math]::Round($rect.Top + $rect.Height / 2.0)

$invoked = $false
if (-not $inspectOnly) {
    try {
        $pat = $null
        if ($foundBtn.TryGetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern, [ref]$pat)) {
            $pat.Invoke()
            $invoked = $true
        }
    } catch {
        $invoked = $false
    }
}

$out = @{
    ok = $true
    invoked = $invoked
    inspect_only = $inspectOnly
    strategy = $strategy
    button_name = $btnName
    cx = $cx
    cy = $cy
    composer_rect = $composerRectArr
    candidates = $reportCandidates
} | ConvertTo-Json -Compress -Depth 5
Write-Output $out
"""


def toggle_antigravity_voice_mode(
    dry_run: bool = False, inspect_only: bool = False
) -> Dict[str, Any]:
    """
    Toggle Antigravity's native Composer right-toolbar Voice Mode circular button via Windows UI Automation,
    anchored strictly to the Chat Composer Edit control (immune to long chat rows & bottom music bars).
    """
    desk = get_desktop_info()
    if dry_run or not IS_WINDOWS:
        return {
            "ok": True,
            "dry_run": True,
            "inspect_only": inspect_only,
            "method": "dry_run",
            "button_name": "Voice Mode",
            "composer_rect": [],
            "candidates": [],
            "desktop": desk["desktop"],
            "interactive_desktop": desk["interactive_desktop"],
        }

    if not inspect_only:
        focus_antigravity_window()
    ps_prefix = "$inspectOnly = $true\n" if inspect_only else "$inspectOnly = $false\n"
    kwargs = _win_hidden_subprocess_kwargs(timeout=3.5)

    try:
        proc = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", ps_prefix + _UIA_TOGGLE_VOICE_MODE_PS],
            **kwargs,
        )
    except subprocess.TimeoutExpired:
        return {
            "ok": False,
            "method": "uia_timeout",
            "button_name": "",
            "composer_rect": [],
            "candidates": [],
            "reason": "uia_timeout",
            "desktop": desk["desktop"],
        }
    except OSError as exc:
        return {
            "ok": False,
            "method": "uia_error",
            "button_name": "",
            "composer_rect": [],
            "candidates": [],
            "reason": f"uia_exec_error: {exc}",
            "desktop": desk["desktop"],
        }

    raw_out = (proc.stdout or "").strip().splitlines()
    if not raw_out:
        return {
            "ok": False,
            "method": "uia_empty",
            "button_name": "",
            "composer_rect": [],
            "candidates": [],
            "reason": "uia_empty_output",
            "desktop": desk["desktop"],
        }
    try:
        info = json.loads(raw_out[-1])
    except Exception:
        return {
            "ok": False,
            "method": "uia_parse_error",
            "button_name": "",
            "composer_rect": [],
            "candidates": [],
            "reason": f"uia_parse_error: {raw_out[-1][:80]}",
            "desktop": desk["desktop"],
        }

    cands = info.get("candidates")
    if isinstance(cands, dict):
        cands = [cands]
    elif not isinstance(cands, list):
        cands = []
    comp_rect = info.get("composer_rect") if isinstance(info.get("composer_rect"), list) else []

    if not info.get("ok"):
        return {
            "ok": False,
            "method": "uia_not_found",
            "button_name": "",
            "composer_rect": comp_rect,
            "candidates": cands,
            "reason": str(info.get("reason") or "voice_mode_button_not_found"),
            "desktop": desk["desktop"],
        }

    btn_name = str(info.get("button_name") or "Voice Mode")
    cx = int(info.get("cx", 0))
    cy = int(info.get("cy", 0))
    if inspect_only:
        return {
            "ok": True,
            "inspect_only": True,
            "method": "uia_inspect",
            "button_name": btn_name,
            "strategy": info.get("strategy", ""),
            "coords": [cx, cy],
            "composer_rect": comp_rect,
            "candidates": cands,
            "desktop": desk["desktop"],
        }

    if info.get("invoked"):
        return {
            "ok": True,
            "method": "uia_invoke",
            "button_name": btn_name,
            "strategy": info.get("strategy", ""),
            "coords": [cx, cy],
            "composer_rect": comp_rect,
            "candidates": cands,
            "desktop": desk["desktop"],
        }

    if cx <= 0 and cy <= 0:
        return {
            "ok": False,
            "method": "uia_invalid_rect",
            "button_name": btn_name,
            "composer_rect": comp_rect,
            "candidates": cands,
            "reason": "invalid_button_rect",
        }

    orig = POINT()
    had_orig = bool(user32.GetCursorPos(ctypes.byref(orig)))
    user32.SetCursorPos(cx, cy)
    time.sleep(0.02)
    sent = _send_inputs(
        [
            _make_mouse_input(flags=MOUSEEVENTF_LEFTDOWN),
            _make_mouse_input(flags=MOUSEEVENTF_LEFTUP),
        ]
    )
    time.sleep(0.02)
    if had_orig:
        user32.SetCursorPos(orig.x, orig.y)

    return {
        "ok": sent == 2,
        "method": "uia_click",
        "button_name": btn_name,
        "strategy": info.get("strategy", ""),
        "coords": [cx, cy],
        "composer_rect": comp_rect,
        "candidates": cands,
        "desktop": desk["desktop"],
    }


_UIA_DELETE_QUEUED_PS = _UIA_FIND_ANTIGRAVITY_WIN_PS + r"""
$foundBtn = $null
$strategy = ''
$queuedCandidates = @()

# Collect compact buttons anchored ABOVE composerRect (Top >= composer.Top - 280, Bottom <= composer.Top + 24)
$aboveBtns = @()
foreach ($b in $allBtns) {
    $r = $b.Current.BoundingRectangle
    if ([double]::IsInfinity($r.Left) -or $r.Width -lt 12 -or $r.Height -lt 12 -or $r.Width -gt 72 -or $r.Height -gt 72) { continue }
    $bn = ([string]$b.Current.Name).Trim()
    if ($bn.Length -gt 36) { continue }
    if ($null -ne $composerRect) {
        if ($r.Bottom -le ($composerRect.Top + 24) -and $r.Top -ge ($composerRect.Top - 280) -and $r.Left -ge ($composerRect.Left - 80) -and $r.Right -le ($composerRect.Right + 120)) {
            $aboveBtns += $b
            $queuedCandidates += @{
                name = $bn
                help = ([string]$b.Current.HelpText).Trim()
                rect = @([int][Math]::Round($r.Left), [int][Math]::Round($r.Top), [int][Math]::Round($r.Width), [int][Math]::Round($r.Height))
            }
        }
    }
}
$queuedCandidates = @($queuedCandidates | Select-Object -First 12)
$queuedReportCands = if ($queuedCandidates.Count -gt 0) { $queuedCandidates } else { $lowerBandCandidates }

# Strategy 1: Explicit Delete / Remove / Discard / Cancel button above composer
foreach ($b in $aboveBtns) {
    $bn = ([string]$b.Current.Name).Trim()
    $bh = ([string]$b.Current.HelpText).Trim()
    $comb = "$bn $bh"
    if ($comb -match '(?i)(delete|remove|discard|clear|cancel|trash|删除|移除|清空)') {
        $foundBtn = $b
        $strategy = 'composer_above_delete_name'
        break
    }
}

# Strategy 2: Rightmost compact button on the same row as a Send now / Edit button in aboveBtns (trash icon)
if ($null -eq $foundBtn -and $aboveBtns.Count -ge 2) {
    $sorted = $aboveBtns | Sort-Object { $_.Current.BoundingRectangle.Left }
    foreach ($b in $sorted) {
        $cbn = "$($b.Current.Name) $($b.Current.HelpText)"
        if ($cbn -match '(?i)(send\s*(now|immediately|queued)|edit|立即发送|编辑)') {
            $rRef = $b.Current.BoundingRectangle
            $refCy = $rRef.Top + $rRef.Height / 2.0
            $sameRow = @()
            foreach ($cand in $sorted) {
                $rc = $cand.Current.BoundingRectangle
                $candCy = $rc.Top + $rc.Height / 2.0
                if ([Math]::Abs($candCy - $refCy) -le 24) {
                    $sameRow += $cand
                }
            }
            if ($sameRow.Count -ge 2) {
                $rightmost = ($sameRow | Sort-Object { $_.Current.BoundingRectangle.Left } -Descending)[0]
                if ($rightmost -ne $b) {
                    $foundBtn = $rightmost
                    $strategy = 'composer_above_rightmost_on_queued_row'
                    break
                }
            }
        }
    }
}

# Strategy 3: Fallback scan for explicit queued delete button if composer wasn't found
if ($null -eq $foundBtn) {
    foreach ($b in $allBtns) {
        $r = $b.Current.BoundingRectangle
        if ([double]::IsInfinity($r.Left) -or $r.Width -lt 12 -or $r.Height -lt 12 -or $r.Width -gt 72 -or $r.Height -gt 72) { continue }
        $bn = ([string]$b.Current.Name).Trim()
        if ($bn.Length -gt 36) { continue }
        $bh = ([string]$b.Current.HelpText).Trim()
        if ("$bn $bh" -match '(?i)(delete\s*queued|remove\s*queued|discard\s*queued|删除排队)') {
            $foundBtn = $b
            $strategy = 'global_compact_delete_queued'
            break
        }
    }
}

if ($null -eq $foundBtn) {
    $fail = @{
        ok = $false
        reason = 'delete_queued_button_not_found'
        window = ([string]$targetWin.Current.Name).Trim()
        composer_rect = $composerRectArr
        candidates = $queuedReportCands
    } | ConvertTo-Json -Compress -Depth 5
    Write-Output $fail
    exit 0
}

$btnName = ([string]$foundBtn.Current.Name).Trim()
if (-not $btnName) { $btnName = ([string]$foundBtn.Current.HelpText).Trim() }
$rect = $foundBtn.Current.BoundingRectangle
$cx = [int][Math]::Round($rect.Left + $rect.Width / 2.0)
$cy = [int][Math]::Round($rect.Top + $rect.Height / 2.0)

$invoked = $false
if (-not $inspectOnly) {
    try {
        $pat = $null
        if ($foundBtn.TryGetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern, [ref]$pat)) {
            $pat.Invoke()
            $invoked = $true
        }
    } catch {
        $invoked = $false
    }
}

$out = @{
    ok = $true
    invoked = $invoked
    inspect_only = $inspectOnly
    strategy = $strategy
    button = $btnName
    cx = $cx
    cy = $cy
    composer_rect = $composerRectArr
    candidates = $queuedReportCands
} | ConvertTo-Json -Compress -Depth 5
Write-Output $out
"""


def click_antigravity_delete_queued_msg(
    dry_run: bool = False, inspect_only: bool = False
) -> Dict[str, Any]:
    """
    Trigger Antigravity's 'Queued Messages -> Delete (trash)' button via Windows UI Automation,
    anchored strictly above the chat composer control.
    """
    desk = get_desktop_info()
    if dry_run or not IS_WINDOWS:
        return {
            "ok": True,
            "dry_run": True,
            "inspect_only": inspect_only,
            "method": "dry_run",
            "button": "Delete",
            "composer_rect": [],
            "candidates": [],
            "desktop": desk["desktop"],
            "interactive_desktop": desk["interactive_desktop"],
        }

    if not inspect_only:
        focus_antigravity_window()
    ps_prefix = "$inspectOnly = $true\n" if inspect_only else "$inspectOnly = $false\n"
    kwargs = _win_hidden_subprocess_kwargs(timeout=3.5)

    try:
        proc = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", ps_prefix + _UIA_DELETE_QUEUED_PS],
            **kwargs,
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "reason": "uia_timeout", "candidates": [], "desktop": desk["desktop"]}
    except OSError as exc:
        return {"ok": False, "reason": f"uia_exec_error: {exc}", "candidates": [], "desktop": desk["desktop"]}

    raw_out = (proc.stdout or "").strip().splitlines()
    if not raw_out:
        return {"ok": False, "reason": "uia_empty_output", "candidates": [], "desktop": desk["desktop"]}
    try:
        info = json.loads(raw_out[-1])
    except Exception:
        return {"ok": False, "reason": f"uia_parse_error: {raw_out[-1][:80]}", "candidates": [], "desktop": desk["desktop"]}

    cands = info.get("candidates")
    if isinstance(cands, dict):
        cands = [cands]
    elif not isinstance(cands, list):
        cands = []
    comp_rect = info.get("composer_rect") if isinstance(info.get("composer_rect"), list) else []

    if not info.get("ok"):
        return {
            "ok": False,
            "reason": str(info.get("reason") or "delete_queued_button_not_found"),
            "composer_rect": comp_rect,
            "candidates": cands,
            "desktop": desk["desktop"],
        }

    btn_name = str(info.get("button") or "Delete")
    cx = int(info.get("cx", 0))
    cy = int(info.get("cy", 0))
    if inspect_only:
        return {
            "ok": True,
            "inspect_only": True,
            "method": "uia_inspect",
            "button": btn_name,
            "strategy": info.get("strategy", ""),
            "coords": [cx, cy],
            "composer_rect": comp_rect,
            "candidates": cands,
            "desktop": desk["desktop"],
        }

    if info.get("invoked"):
        return {
            "ok": True,
            "method": "uia_invoke",
            "button": btn_name,
            "strategy": info.get("strategy", ""),
            "coords": [cx, cy],
            "composer_rect": comp_rect,
            "candidates": cands,
            "desktop": desk["desktop"],
        }

    if cx <= 0 and cy <= 0:
        return {"ok": False, "reason": "invalid_button_rect", "button": btn_name, "candidates": cands}

    orig = POINT()
    had_orig = bool(user32.GetCursorPos(ctypes.byref(orig)))
    user32.SetCursorPos(cx, cy)
    time.sleep(0.02)
    sent = _send_inputs(
        [
            _make_mouse_input(flags=MOUSEEVENTF_LEFTDOWN),
            _make_mouse_input(flags=MOUSEEVENTF_LEFTUP),
        ]
    )
    time.sleep(0.02)
    if had_orig:
        user32.SetCursorPos(orig.x, orig.y)

    return {
        "ok": sent == 2,
        "method": "uia_click",
        "button": btn_name,
        "strategy": info.get("strategy", ""),
        "coords": [cx, cy],
        "composer_rect": comp_rect,
        "candidates": cands,
        "desktop": desk["desktop"],
    }


_UIA_QUEUED_INFO_PS = _UIA_FIND_ANTIGRAVITY_WIN_PS + r"""
if ($null -eq $composerRect) {
    Write-Output '{"ok":false,"reason":"composer_not_found"}'
    exit 0
}
$hasQueued = $false
$queuedText = ''
$sendBtnY = -1.0

# 1. Scan compact buttons in the 280px band above composerRect for 'Send now: <text>' / Edit / Delete
foreach ($b in $allBtns) {
    $r = $b.Current.BoundingRectangle
    if ([double]::IsInfinity($r.Left) -or $r.Width -lt 12 -or $r.Height -lt 12 -or $r.Width -gt 72 -or $r.Height -gt 72) { continue }
    if ($r.Bottom -le ($composerRect.Top + 24) -and $r.Top -ge ($composerRect.Top - 280) -and $r.Left -ge ($composerRect.Left - 80) -and $r.Right -le ($composerRect.Right + 120)) {
        $bn = ([string]$b.Current.Name).Trim()
        $bh = ([string]$b.Current.HelpText).Trim()
        $comb = "$bn $bh".Trim()
        if ($comb -match '(?i)(send\s*(now|immediately|queued)|立即发送|插队发送|steer\s*now)') {
            $hasQueued = $true
            $sendBtnY = $r.Top + $r.Height / 2.0
            $src = if ($bn) { $bn } else { $bh }
            $stripped = ($src -replace '(?i)^(send\s*(now|immediately|queued)|立即发送|插队发送|steer\s*now)\s*[:：\-]?\s*', '').Trim()
            if ($stripped) {
                $queuedText = $stripped
            }
            break
        }
        if ($comb -match '(?i)(edit|delete|remove|discard|编辑|删除)') {
            $hasQueued = $true
            if ($sendBtnY -lt 0) { $sendBtnY = $r.Top + $r.Height / 2.0 }
        }
    }
}

# 2. Check static Text nodes above composer to confirm queued panel or extract visible row text
if (-not $hasQueued -or -not $queuedText) {
    $txtCond = New-Object System.Windows.Automation.PropertyCondition(
        [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
        [System.Windows.Automation.ControlType]::Text
    )
    $txtNodes = $targetWin.FindAll([System.Windows.Automation.TreeScope]::Descendants, $txtCond)
    $rowFallbackText = ''
    foreach ($t in $txtNodes) {
        $tr = $t.Current.BoundingRectangle
        if ([double]::IsInfinity($tr.Left)) { continue }
        if ($tr.Bottom -le ($composerRect.Top + 24) -and $tr.Top -ge ($composerRect.Top - 300) -and $tr.Left -ge ($composerRect.Left - 80) -and $tr.Right -le ($composerRect.Right + 120)) {
            $tn = ([string]$t.Current.Name).Trim()
            if (-not $tn) { continue }
            if ($tn -match '(?i)(queued\s*messages?|排队消息|等待发送)') {
                $hasQueued = $true
                continue
            }
            if ($hasQueued -and -not $queuedText -and $tn.Length -ge 2 -and $tn -notmatch '(?i)^(send\s*now|edit|delete|remove|\d+\s*queued)$') {
                $tcy = $tr.Top + $tr.Height / 2.0
                if ($sendBtnY -ge 0 -and [Math]::Abs($tcy - $sendBtnY) -le 28) {
                    $queuedText = $tn
                    break
                } elseif (-not $rowFallbackText) {
                    $rowFallbackText = $tn
                }
            }
        }
    }
    if ($hasQueued -and -not $queuedText -and $rowFallbackText) {
        $queuedText = $rowFallbackText
    }
}

$out = @{
    ok = $true
    exists = $hasQueued
    text = $queuedText
} | ConvertTo-Json -Compress
Write-Output $out
"""


def extract_queued_text_from_button_name(button_name: str) -> str:
    """Strip Antigravity UIA 'Send now: <text>' prefix to recover the raw queued prompt text."""
    import re

    raw = (button_name or "").strip()
    if not raw:
        return ""
    return re.sub(
        r"(?i)^(send\s*(?:now|immediately|queued)|立即发送|插队发送|steer\s*now)\s*[:：\-]?\s*",
        "",
        raw,
    ).strip()


def get_antigravity_queued_message_info() -> Dict[str, Any]:
    """
    Lightweight UIA probe above Antigravity's chat composer returning:
    - {"known": True, "exists": True, "text": "<extracted queued text>"} when Queued Messages exists
    - {"known": True, "exists": False, "text": ""} when Antigravity composer is found and NO queued panel exists
    - {"known": False, "exists": False, "text": ""} on any error/timeout/window-not-found (never falsely clears!)
    """
    if not IS_WINDOWS:
        return {"known": False, "exists": False, "text": ""}
    kwargs = _win_hidden_subprocess_kwargs(timeout=2.0)
    try:
        proc = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", _UIA_QUEUED_INFO_PS],
            **kwargs,
        )
    except Exception:
        return {"known": False, "exists": False, "text": ""}
    raw_out = (proc.stdout or "").strip().splitlines()
    if not raw_out:
        return {"known": False, "exists": False, "text": ""}
    try:
        info = json.loads(raw_out[-1])
    except Exception:
        return {"known": False, "exists": False, "text": ""}
    if not info.get("ok"):
        return {"known": False, "exists": False, "text": ""}
    exists = bool(info.get("exists", False))
    text = extract_queued_text_from_button_name(str(info.get("text") or "")) if exists else ""
    if exists and not text:
        text = "电脑端排队消息"
    return {"known": True, "exists": exists, "text": text}


def has_antigravity_queued_messages() -> Optional[bool]:
    """Backward-compatible wrapper returning True / False / None."""
    res = get_antigravity_queued_message_info()
    if not res.get("known"):
        return None
    return bool(res.get("exists", False))


_UIA_SWITCH_CONVERSATION_PS = _UIA_FIND_ANTIGRAVITY_WIN_PS + r"""
$targetTitle = ([string]$env:AGY_TARGET_CONV_TITLE).Trim()
if (-not $targetTitle) {
    Write-Output '{"ok":false,"reason":"empty_target_title","candidates":[]}'
    exit 0
}
$targetLow = $targetTitle.ToLowerInvariant()
$prefixLow = if ($targetLow.Length -gt 14) { $targetLow.Substring(0, 14) } else { $targetLow }

$conds = @(
    (New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::ControlTypeProperty, [System.Windows.Automation.ControlType]::ListItem)),
    (New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::ControlTypeProperty, [System.Windows.Automation.ControlType]::TreeItem)),
    (New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::ControlTypeProperty, [System.Windows.Automation.ControlType]::Button)),
    (New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::ControlTypeProperty, [System.Windows.Automation.ControlType]::TabItem)),
    (New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::ControlTypeProperty, [System.Windows.Automation.ControlType]::Hyperlink)),
    (New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::ControlTypeProperty, [System.Windows.Automation.ControlType]::Text))
)
$orCond = New-Object System.Windows.Automation.OrCondition($conds)
$nodes = $targetWin.FindAll([System.Windows.Automation.TreeScope]::Descendants, $orCond)

$bestNode = $null
$bestScore = -1
$strategy = ''
$cands = @()
$leftMaxX = $winRect.Left + $winRect.Width * 0.45

foreach ($n in $nodes) {
    $r = $n.Current.BoundingRectangle
    if ([double]::IsInfinity($r.Left) -or $r.Width -lt 24 -or $r.Height -lt 12 -or $r.Height -gt 96) { continue }
    $nm = ([string]$n.Current.Name).Trim()
    if (-not $nm -or $nm.Length -gt 160) { continue }
    $nmLow = $nm.ToLowerInvariant()
    $inLeft = ($r.Left -lt $leftMaxX)
    $score = -1
    if ($nmLow -eq $targetLow) {
        $score = if ($inLeft) { 100 } else { 70 }
    } elseif ($nmLow.Contains($targetLow)) {
        $score = if ($inLeft) { 85 } else { 55 }
    } elseif ($prefixLow.Length -ge 4 -and $nmLow.Contains($prefixLow)) {
        $score = if ($inLeft) { 65 } else { 40 }
    } elseif ($inLeft -and $targetLow.Contains($nmLow) -and $nmLow.Length -ge 4) {
        $score = 60
    }
    if ($score -gt 0) {
        # Prefer interactive containers over plain Text nodes
        $ct = $n.Current.ControlType
        if ($ct -eq [System.Windows.Automation.ControlType]::ListItem -or $ct -eq [System.Windows.Automation.ControlType]::TreeItem) {
            $score += 12
        } elseif ($ct -eq [System.Windows.Automation.ControlType]::Button -or $ct -eq [System.Windows.Automation.ControlType]::TabItem) {
            $score += 8
        }
        $cands += @{
            name = $nm
            score = $score
            in_left = $inLeft
            rect = @([int][Math]::Round($r.Left), [int][Math]::Round($r.Top), [int][Math]::Round($r.Width), [int][Math]::Round($r.Height))
        }
        if ($score -gt $bestScore) {
            $bestScore = $score
            $bestNode = $n
            $strategy = if ($inLeft) { 'sidebar_match' } else { 'window_match' }
        }
    }
}

$cands = @($cands | Select-Object -First 12)
if ($null -eq $bestNode) {
    $fail = @{
        ok = $false
        reason = 'conversation_item_not_found'
        target = $targetTitle
        candidates = $cands
    } | ConvertTo-Json -Compress -Depth 5
    Write-Output $fail
    exit 0
}

$matchedName = ([string]$bestNode.Current.Name).Trim()
$rect = $bestNode.Current.BoundingRectangle
$cx = [int][Math]::Round($rect.Left + $rect.Width / 2.0)
$cy = [int][Math]::Round($rect.Top + $rect.Height / 2.0)

$invoked = $false
$invokeMethod = ''
if (-not $inspectOnly) {
    try {
        $selPat = $null
        if ($bestNode.TryGetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern, [ref]$selPat)) {
            $selPat.Select()
            $invoked = $true
            $invokeMethod = 'uia_select'
        }
    } catch {}
    if (-not $invoked) {
        try {
            $invPat = $null
            if ($bestNode.TryGetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern, [ref]$invPat)) {
                $invPat.Invoke()
                $invoked = $true
                $invokeMethod = 'uia_invoke'
            }
        } catch {}
    }
}

$out = @{
    ok = $true
    invoked = $invoked
    invoke_method = $invokeMethod
    inspect_only = $inspectOnly
    strategy = $strategy
    matched = $matchedName
    cx = $cx
    cy = $cy
    candidates = $cands
} | ConvertTo-Json -Compress -Depth 5
Write-Output $out
"""


def switch_antigravity_conversation(
    title: str, dry_run: bool = False, inspect_only: bool = False
) -> Dict[str, Any]:
    """
    Switch the active Antigravity conversation by finding and clicking the matching
    conversation entry in Antigravity's left sidebar via Windows UI Automation.
    """
    cleaned = (title or "").strip()
    desk = get_desktop_info()
    if not cleaned:
        return {"ok": False, "reason": "empty_title", "desktop": desk["desktop"]}

    if dry_run or not IS_WINDOWS:
        return {
            "ok": True,
            "dry_run": True,
            "inspect_only": inspect_only,
            "method": "dry_run",
            "title": cleaned,
            "matched": cleaned,
            "desktop": desk["desktop"],
            "interactive_desktop": desk["interactive_desktop"],
        }

    if not inspect_only:
        focus_antigravity_window()
    ps_prefix = "$inspectOnly = $true\n" if inspect_only else "$inspectOnly = $false\n"
    env = os.environ.copy()
    env["AGY_TARGET_CONV_TITLE"] = cleaned
    kwargs = _win_hidden_subprocess_kwargs(timeout=3.5, env=env)

    try:
        proc = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", ps_prefix + _UIA_SWITCH_CONVERSATION_PS],
            **kwargs,
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "reason": "uia_timeout", "title": cleaned, "desktop": desk["desktop"]}
    except OSError as exc:
        return {"ok": False, "reason": f"uia_exec_error: {exc}", "title": cleaned, "desktop": desk["desktop"]}

    raw_out = (proc.stdout or "").strip().splitlines()
    if not raw_out:
        return {"ok": False, "reason": "uia_empty_output", "title": cleaned, "desktop": desk["desktop"]}
    try:
        info = json.loads(raw_out[-1])
    except Exception:
        return {"ok": False, "reason": f"uia_parse_error: {raw_out[-1][:80]}", "title": cleaned, "desktop": desk["desktop"]}

    cands = info.get("candidates")
    if isinstance(cands, dict):
        cands = [cands]
    elif not isinstance(cands, list):
        cands = []

    if not info.get("ok"):
        return {
            "ok": False,
            "reason": str(info.get("reason") or "conversation_item_not_found"),
            "title": cleaned,
            "candidates": cands,
            "desktop": desk["desktop"],
        }

    matched = str(info.get("matched") or cleaned)
    cx = int(info.get("cx", 0))
    cy = int(info.get("cy", 0))
    if inspect_only:
        return {
            "ok": True,
            "inspect_only": True,
            "method": "uia_inspect",
            "title": cleaned,
            "matched": matched,
            "strategy": info.get("strategy", ""),
            "coords": [cx, cy],
            "candidates": cands,
            "desktop": desk["desktop"],
        }

    if info.get("invoked"):
        return {
            "ok": True,
            "method": str(info.get("invoke_method") or "uia_invoke"),
            "title": cleaned,
            "matched": matched,
            "strategy": info.get("strategy", ""),
            "coords": [cx, cy],
            "candidates": cands,
            "desktop": desk["desktop"],
        }

    if cx <= 0 and cy <= 0:
        return {"ok": False, "reason": "invalid_item_rect", "title": cleaned, "matched": matched}

    orig = POINT()
    had_orig = bool(user32.GetCursorPos(ctypes.byref(orig)))
    user32.SetCursorPos(cx, cy)
    time.sleep(0.02)
    sent = _send_inputs(
        [
            _make_mouse_input(flags=MOUSEEVENTF_LEFTDOWN),
            _make_mouse_input(flags=MOUSEEVENTF_LEFTUP),
        ]
    )
    time.sleep(0.02)
    if had_orig:
        user32.SetCursorPos(orig.x, orig.y)

    return {
        "ok": sent == 2,
        "method": "uia_click",
        "title": cleaned,
        "matched": matched,
        "strategy": info.get("strategy", ""),
        "coords": [cx, cy],
        "candidates": cands,
        "desktop": desk["desktop"],
    }


_UIA_ENSURE_CHAT_INPUT_FOCUSED_PS = r"""
$ErrorActionPreference = 'SilentlyContinue'
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes

$agyPids = @(Get-Process -Name 'Antigravity' -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Id)
$root = [System.Windows.Automation.AutomationElement]::RootElement
$children = $root.FindAll([System.Windows.Automation.TreeScope]::Children, [System.Windows.Automation.Condition]::TrueCondition)

$focused = $null
$fgPid = 0
try {
    $focused = [System.Windows.Automation.AutomationElement]::FocusedElement
    if ($null -ne $focused) { $fgPid = [int]$focused.Current.ProcessId }
} catch {}

$targetWin = $null
$fallbackTitleWin = $null
foreach ($w in $children) {
    $r = $w.Current.BoundingRectangle
    if ([double]::IsInfinity($r.Width) -or $r.Width -le 300 -or $r.Height -le 300) { continue }
    $wpid = [int]$w.Current.ProcessId
    if ($agyPids.Count -gt 0 -and ($agyPids -contains $wpid)) {
        if ($fgPid -eq $wpid) {
            $targetWin = $w
            break
        }
        if ($null -eq $targetWin) { $targetWin = $w }
    } elseif ($null -eq $fallbackTitleWin -and ([string]$w.Current.Name) -match '(?i)antigravity') {
        $fallbackTitleWin = $w
    }
}
if ($null -eq $targetWin) { $targetWin = $fallbackTitleWin }
if ($null -eq $targetWin) {
    Write-Output '{"ok":false,"reason":"antigravity_window_not_found","focused_non_editable":false}'
    exit 0
}
$winRect = $targetWin.Current.BoundingRectangle
$targetPid = [int]$targetWin.Current.ProcessId

# Collect all visible buttons in Antigravity window to anchor the composer toolbar row
$btnCond = New-Object System.Windows.Automation.PropertyCondition(
    [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
    [System.Windows.Automation.ControlType]::Button
)
$allBtns = $targetWin.FindAll([System.Windows.Automation.TreeScope]::Descendants, $btnCond)
if ($null -eq $allBtns -or $allBtns.Count -eq 0) {
    Start-Sleep -Milliseconds 180
    $allBtns = $targetWin.FindAll([System.Windows.Automation.TreeScope]::Descendants, $btnCond)
}

$musicRe = '(?i)\b(play|pause|shuffle|repeat|like|dislike|next\s*track|previous\s*track)\b'
$lowerFloor45 = $winRect.Top + $winRect.Height * 0.45
$leftBtn = $null
$leftFallbackBtn = $null
foreach ($b in $allBtns) {
    $r = $b.Current.BoundingRectangle
    if ([double]::IsInfinity($r.Left) -or $r.Width -lt 10 -or $r.Height -lt 10 -or $r.Width -gt 280 -or $r.Height -gt 96) { continue }
    if ($r.Top -lt $lowerFloor45) { continue }
    $bn = ([string]$b.Current.Name).Trim()
    $bh = ([string]$b.Current.HelpText).Trim()
    $comb = "$bn $bh".Trim()
    if ($comb -match $musicRe) { continue }
    if ($bn -match '(?i)^add\s*context$') {
        if ($null -eq $leftBtn -or $r.Top -gt $leftBtn.Current.BoundingRectangle.Top) { $leftBtn = $b }
    } elseif ($comb -match '(?i)(orchestrator|gemini|claude|auto|turbo|attach|模型)') {
        if ($null -eq $leftFallbackBtn -or $r.Top -gt $leftFallbackBtn.Current.BoundingRectangle.Top) { $leftFallbackBtn = $b }
    }
}
if ($null -eq $leftBtn) { $leftBtn = $leftFallbackBtn }

$rightBtn = $null
foreach ($b in $allBtns) {
    $r = $b.Current.BoundingRectangle
    if ([double]::IsInfinity($r.Left) -or $r.Width -lt 10 -or $r.Height -lt 10 -or $r.Width -gt 140 -or $r.Height -gt 96) { continue }
    if ($r.Top -lt $lowerFloor45) { continue }
    $bn = ([string]$b.Current.Name).Trim()
    $bh = ([string]$b.Current.HelpText).Trim()
    $comb = "$bn $bh".Trim()
    if ($comb -match $musicRe) { continue }
    if ($comb -match '(?i)(record\s*voice\s*memo|dictat|microphone|voice\s*mode|send\s*message|语音|听写)') {
        if ($null -ne $leftBtn) {
            $lr = $leftBtn.Current.BoundingRectangle
            $rowTol = [Math]::Max(24.0, [Math]::Round($lr.Height * 1.15))
            if ([Math]::Abs($r.Top - $lr.Top) -le $rowTol -and $r.Left -gt $lr.Left) {
                $rightBtn = $b
                if ($comb -match '(?i)(record\s*voice\s*memo|dictat|microphone)') { break }
            }
        } elseif ($null -eq $rightBtn -or $r.Top -gt $rightBtn.Current.BoundingRectangle.Top) {
            $rightBtn = $b
        }
    }
}

$hasCompZone = $false
$zoneLeft = 0.0
$zoneRight = 0.0
$zoneTop = 0.0
$zoneBottom = 0.0
$anchorCx = 0
$anchorCy = 0
if ($null -ne $leftBtn -or $null -ne $rightBtn) {
    $hasCompZone = $true
    $lr = if ($null -ne $leftBtn) { $leftBtn.Current.BoundingRectangle } else { $null }
    $rr = if ($null -ne $rightBtn) { $rightBtn.Current.BoundingRectangle } else { $null }
    $refBtnH = if ($null -ne $lr -and $lr.Height -gt 0) { $lr.Height } elseif ($null -ne $rr -and $rr.Height -gt 0) { $rr.Height } else { 30.0 }
    $uiScale = [Math]::Max(0.75, [Math]::Min(2.5, $refBtnH / 30.0))
    if ($null -ne $lr -and $null -ne $rr) {
        $toolbarTop = [Math]::Min($lr.Top, $rr.Top)
        $zoneLeft = $lr.Left - [Math]::Round(16.0 * $uiScale)
        $zoneRight = $rr.Right + [Math]::Round(24.0 * $uiScale)
        if ($rr.Left -gt ($lr.Left + [Math]::Round(80.0 * $uiScale))) {
            $anchorCx = [int][Math]::Round(($lr.Left + $rr.Left) / 2.0)
        } else {
            $anchorCx = [int][Math]::Round($lr.Left + [Math]::Round(140.0 * $uiScale))
        }
    } elseif ($null -ne $lr) {
        $toolbarTop = $lr.Top
        $zoneLeft = $lr.Left - [Math]::Round(16.0 * $uiScale)
        $zoneRight = $lr.Left + [Math]::Round(520.0 * $uiScale)
        $anchorCx = [int][Math]::Round($lr.Left + [Math]::Round(140.0 * $uiScale))
    } else {
        $toolbarTop = $rr.Top
        $zoneLeft = $rr.Left - [Math]::Round(420.0 * $uiScale)
        $zoneRight = $rr.Right + [Math]::Round(24.0 * $uiScale)
        $anchorCx = [int][Math]::Round($rr.Left - [Math]::Round(180.0 * $uiScale))
    }
    $zoneTop = $toolbarTop - [Math]::Round(160.0 * $uiScale)
    $zoneBottom = $toolbarTop + [Math]::Round(8.0 * $uiScale)
    $rawCy = [int][Math]::Round($toolbarTop - [Math]::Round(26.0 * $uiScale))
    $minX = [int][Math]::Round($winRect.Left + [Math]::Round(24.0 * $uiScale))
    $maxX = [int][Math]::Round($winRect.Right - [Math]::Round(40.0 * $uiScale))
    $minY = [int][Math]::Round($winRect.Top + [Math]::Round(40.0 * $uiScale))
    $maxY = [int][Math]::Round($winRect.Bottom - [Math]::Round(20.0 * $uiScale))
    $anchorCx = [Math]::Max($minX, [Math]::Min($maxX, $anchorCx))
    $anchorCy = [Math]::Max($minY, [Math]::Min($maxY, $rawCy))
}

# Step 1: When not forced, preserve focus if Antigravity already focuses an editable Edit/Document or contenteditable composer
$focusedNonEditable = $false
if (-not $forceFocus -and $null -ne $focused) {
    $fpid = [int]$focused.Current.ProcessId
    $belongsAgy = ($fpid -eq $targetPid) -or ($agyPids.Count -gt 0 -and ($agyPids -contains $fpid))
    if ($belongsAgy) {
        $fct = $focused.Current.ControlType
        $isNonEditableType = (
            $fct -eq [System.Windows.Automation.ControlType]::Button -or
            $fct -eq [System.Windows.Automation.ControlType]::Image -or
            $fct -eq [System.Windows.Automation.ControlType]::Hyperlink -or
            $fct -eq [System.Windows.Automation.ControlType]::MenuItem -or
            $fct -eq [System.Windows.Automation.ControlType]::TabItem -or
            $fct -eq [System.Windows.Automation.ControlType]::ListItem -or
            $fct -eq [System.Windows.Automation.ControlType]::TreeItem -or
            $fct -eq [System.Windows.Automation.ControlType]::CheckBox -or
            $fct -eq [System.Windows.Automation.ControlType]::RadioButton
        )
        $isEdit = ($fct -eq [System.Windows.Automation.ControlType]::Edit)
        $isDoc = ($fct -eq [System.Windows.Automation.ControlType]::Document)
        $isContentType = (
            $fct -eq [System.Windows.Automation.ControlType]::Group -or
            $fct -eq [System.Windows.Automation.ControlType]::Custom -or
            $fct -eq [System.Windows.Automation.ControlType]::Text -or
            $fct -eq [System.Windows.Automation.ControlType]::Pane
        )
        $isFocusable = [bool]$focused.Current.IsKeyboardFocusable
        $isEnabled = [bool]$focused.Current.IsEnabled
        $isReadOnly = $false
        try {
            $vp = $null
            if ($focused.TryGetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern, [ref]$vp)) {
                $isReadOnly = [bool]$vp.Current.IsReadOnly
            }
        } catch {}

        $fr = $focused.Current.BoundingRectangle
        $fnameCheck = "$($focused.Current.Name) $($focused.Current.HelpText)"
        $looksInput = $fnameCheck -match '(?i)(ask\s*anything|mention|actions|chat|input|message|prompt|editor|terminal|search|消息|输入|提问|对话)'
        $inCompZone = $false
        if ($hasCompZone -and (-not [double]::IsInfinity($fr.Left)) -and $fr.Width -gt 0 -and $fr.Height -gt 0 -and $fr.Height -le 340) {
            $fcx = $fr.Left + $fr.Width * 0.5
            $fcy = $fr.Top + $fr.Height * 0.5
            if ($fcx -ge $zoneLeft -and $fcx -le $zoneRight -and $fcy -ge $zoneTop -and $fcy -le $zoneBottom) {
                $inCompZone = $true
            }
        }

        $isFullPageCanvasDoc = $false
        if ($isDoc) {
            if (-not $looksInput -and -not $inCompZone -and -not [double]::IsInfinity($fr.Width) -and $fr.Height -gt ($winRect.Height * 0.80) -and $fr.Width -gt ($winRect.Width * 0.75)) {
                $isFullPageCanvasDoc = $true
            }
        }

        if ($isNonEditableType -or $isFullPageCanvasDoc) {
            $focusedNonEditable = $true
        } elseif ((($isEdit -and $isFocusable) -or ($isDoc -and -not $isFullPageCanvasDoc -and $isFocusable) -or ($isContentType -and ($looksInput -or $inCompZone))) -and $isEnabled -and (-not $isReadOnly)) {
            $fn = ([string]$focused.Current.Name).Trim()
            $outAlready = @{
                ok = $true
                already_focused = $true
                method = 'uia_already_edit'
                name = $fn
            } | ConvertTo-Json -Compress
            Write-Output $outAlready
            exit 0
        }
    }
}

# Step 2 Priority A: Explicit Edit/Document composer search in lower band
$editCond = New-Object System.Windows.Automation.PropertyCondition(
    [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
    [System.Windows.Automation.ControlType]::Edit
)
$docCond = New-Object System.Windows.Automation.PropertyCondition(
    [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
    [System.Windows.Automation.ControlType]::Document
)
$composerCond = New-Object System.Windows.Automation.OrCondition($editCond, $docCond)
$nodes = $targetWin.FindAll([System.Windows.Automation.TreeScope]::Descendants, $composerCond)

$bestTarget = $null
$bestScore = -1.0
$yFloor60 = $winRect.Top + $winRect.Height * 0.60
$yFloor52 = $winRect.Top + $winRect.Height * 0.52

foreach ($ed in $nodes) {
    $er = $ed.Current.BoundingRectangle
    if ([double]::IsInfinity($er.Left) -or $er.Width -lt 140 -or $er.Height -lt 18 -or $er.Height -gt 340) { continue }
    if ($ed.Current.IsOffscreen -or (-not $ed.Current.IsKeyboardFocusable) -or (-not $ed.Current.IsEnabled)) { continue }
    $isRO = $false
    try {
        $vp2 = $null
        if ($ed.TryGetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern, [ref]$vp2)) {
            $isRO = [bool]$vp2.Current.IsReadOnly
        }
    } catch {}
    if ($isRO) { continue }

    $en = ([string]$ed.Current.Name).Trim()
    $eh = ([string]$ed.Current.HelpText).Trim()
    $ecomb = "$en $eh"
    $isNamed = $ecomb -match '(?i)(ask\s*anything|mention|actions|chat|input|message|prompt|消息|输入|提问|对话)'
    $inLower60 = $er.Top -ge $yFloor60
    $inLower52 = $er.Top -ge $yFloor52
    if (-not $inLower60 -and -not ($isNamed -and $inLower52)) { continue }

    $score = ($er.Top * 10.0) + $er.Width
    if ($isNamed) { $score += 100000.0 }
    if ($inLower60) { $score += 20000.0 }
    if ($ed.Current.ControlType -eq [System.Windows.Automation.ControlType]::Edit) { $score += 10000.0 }
    if ($score -gt $bestScore) {
        $bestScore = $score
        $bestTarget = $ed
    }
}

# Step 2 Priority B: Chromium contenteditable Group/Custom/Text matching 'Ask anything'
if ($null -eq $bestTarget) {
    $grpCond = New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::ControlTypeProperty, [System.Windows.Automation.ControlType]::Group)
    $cusCond = New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::ControlTypeProperty, [System.Windows.Automation.ControlType]::Custom)
    $txtCond = New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::ControlTypeProperty, [System.Windows.Automation.ControlType]::Text)
    $ceCond = New-Object System.Windows.Automation.OrCondition($grpCond, (New-Object System.Windows.Automation.OrCondition($cusCond, $txtCond)))
    $ceNodes = $targetWin.FindAll([System.Windows.Automation.TreeScope]::Descendants, $ceCond)
    $bestCeScore = -1.0
    foreach ($cn in $ceNodes) {
        $cr = $cn.Current.BoundingRectangle
        if ([double]::IsInfinity($cr.Left) -or $cr.Width -lt 100 -or $cr.Height -lt 16 -or $cr.Height -gt 260) { continue }
        if ($cn.Current.IsOffscreen -or (-not $cn.Current.IsEnabled)) { continue }
        if ($cr.Top -lt $yFloor52) { continue }
        $cname = "$($cn.Current.Name) $($cn.Current.HelpText)".Trim()
        if ($cname -match '(?i)(ask\s*anything|@\s*to\s*mention|/\s*for\s*actions)') {
            $cscore = ($cr.Top * 10.0) + $cr.Width
            if ($cscore -gt $bestCeScore) {
                $bestCeScore = $cscore
                $bestTarget = $cn
            }
        }
    }
}

if ($null -ne $bestTarget) {
    try { $bestTarget.SetFocus() } catch {}
    $tr = $bestTarget.Current.BoundingRectangle
    $hasRect = (-not [double]::IsInfinity($tr.Left)) -and ($tr.Width -gt 20) -and ($tr.Height -gt 12)
    $cx = 0
    $cy = 0
    if ($hasRect) {
        $cx = [int][Math]::Round($tr.Left + [Math]::Min(60.0, $tr.Width * 0.30))
        $cy = [int][Math]::Round(($tr.Top + $tr.Bottom) / 2.0)
    }
    $tname = ([string]$bestTarget.Current.Name).Trim()
    if (-not $tname) { $tname = ([string]$bestTarget.Current.HelpText).Trim() }

    $outFocus = @{
        ok = $true
        focused_composer = $true
        method = 'uia_focus_composer'
        name = $tname
        has_rect = $hasRect
        cx = $cx
        cy = $cy
    } | ConvertTo-Json -Compress
    Write-Output $outFocus
    exit 0
}

# Step 2 Priority C: Proven toolbar-row anchor click (supports multi-monitor negative X/Y coordinates)
if ($hasCompZone -and ($anchorCx -ne 0 -or $anchorCy -ne 0)) {
    $outAnchor = @{
        ok = $true
        focused_composer = $true
        method = 'uia_toolbar_anchor_click'
        name = 'composer_above_toolbar'
        has_rect = $true
        cx = $anchorCx
        cy = $anchorCy
    } | ConvertTo-Json -Compress
    Write-Output $outAnchor
    exit 0
}

$outFail = @{
    ok = $false
    reason = 'composer_not_found'
    focused_non_editable = $focusedNonEditable
} | ConvertTo-Json -Compress
Write-Output $outFail
"""


def ensure_antigravity_chat_input_focused(force: bool = False) -> Dict[str, Any]:
    """
    Ensure Antigravity's keyboard focus is inside an editable input control before pasting/sending Enter.
    - When force=False and Antigravity already focuses an editable Edit/Document/contenteditable composer,
      returns immediately without moving focus.
    - Otherwise locates the bottom chat composer in Antigravity's UIA tree (or via toolbar-row anchor),
      calls SetFocus() if available, and performs a safe click inside the composer (restoring cursor position).
    - Returns {"ok": False, "reason": "composer_not_found", "focused_non_editable": ...} if obstructed.
    """
    if not IS_WINDOWS:
        return {"ok": False, "reason": "non_windows", "focused_non_editable": False}

    ps_prefix = "$forceFocus = $true\n" if force else "$forceFocus = $false\n"
    kwargs = _win_hidden_subprocess_kwargs(timeout=3.5)

    try:
        proc = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", ps_prefix + _UIA_ENSURE_CHAT_INPUT_FOCUSED_PS],
            **kwargs,
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "reason": "uia_timeout", "focused_non_editable": False}
    except OSError as exc:
        return {"ok": False, "reason": f"uia_exec_error: {exc}", "focused_non_editable": False}

    raw_out = (proc.stdout or "").strip().splitlines()
    if not raw_out:
        return {"ok": False, "reason": "uia_empty_output", "focused_non_editable": False}
    try:
        info = json.loads(raw_out[-1])
    except Exception:
        return {"ok": False, "reason": f"uia_parse_error: {raw_out[-1][:80]}", "focused_non_editable": False}

    if not info.get("ok"):
        return {
            "ok": False,
            "reason": str(info.get("reason") or "composer_not_found"),
            "focused_non_editable": bool(info.get("focused_non_editable", False)),
        }

    if info.get("already_focused"):
        return {
            "ok": True,
            "already_focused": True,
            "method": "uia_already_edit",
            "name": str(info.get("name") or ""),
        }

    cx = int(info.get("cx", 0) or 0)
    cy = int(info.get("cy", 0) or 0)
    has_valid_coords = bool(info.get("has_rect")) and (cx != 0 or cy != 0)
    click_skipped_oob = False
    if has_valid_coords:
        in_bounds = True
        fg_hwnd = user32.GetForegroundWindow()
        if fg_hwnd:
            wr = RECT()
            if user32.GetWindowRect(fg_hwnd, ctypes.byref(wr)):
                if not (wr.left + 6 <= cx <= wr.right - 6 and wr.top + 6 <= cy <= wr.bottom - 6):
                    in_bounds = False
        if in_bounds:
            orig = POINT()
            had_orig = bool(user32.GetCursorPos(ctypes.byref(orig)))
            user32.SetCursorPos(cx, cy)
            time.sleep(0.02)
            _send_inputs(
                [
                    _make_mouse_input(flags=MOUSEEVENTF_LEFTDOWN),
                    _make_mouse_input(flags=MOUSEEVENTF_LEFTUP),
                ]
            )
            time.sleep(0.055)
            if had_orig:
                user32.SetCursorPos(orig.x, orig.y)
        else:
            click_skipped_oob = True

    out: Dict[str, Any] = {
        "ok": True,
        "focused_composer": True,
        "method": str(info.get("method") or "uia_focus_composer"),
        "name": str(info.get("name") or ""),
        "coords": [cx, cy] if has_valid_coords else [],
    }
    if click_skipped_oob:
        out["click_skipped_out_of_bounds"] = True
    return out


_UIA_FIND_PC_APPROVAL_PAIR_BODY_PS = _UIA_FIND_ANTIGRAVITY_WIN_PS + r"""
$allowRegex = '^(allow(\s+once|\s+always|\s+for\s+this\s+conversation)?|approve|accept(\s+all|\s+changes)?|run(\s+command)?|proceed|confirm|always\s+allow|允许(一次|本次|始终)?|批准|同意|接受|运行(命令)?|确认执行)$'
$denyRegex = '^(reject|deny|decline|cancel(\s+command)?|don''?t\s+allow|拒绝|不允许|取消(执行)?)$'
$ignoreBtnRegex = '(?i)^(review|send\s*now|delete|edit|voice\s*mode|record\s*voice\s*memo|add\s*context)$'

$topFloor = $winRect.Top + $winRect.Height * 0.12
$bottomCeil = if ($null -ne $composerRect) { $composerRect.Top + 16.0 } else { $winRect.Bottom - 50.0 }

$allowCands = @()
$denyCands = @()
foreach ($b in $allBtns) {
    $r = $b.Current.BoundingRectangle
    if ([double]::IsInfinity($r.Left) -or $r.Width -lt 28 -or $r.Width -gt 260 -or $r.Height -lt 18 -or $r.Height -gt 64) { continue }
    if ($r.Top -lt $topFloor -or $r.Bottom -gt $bottomCeil) { continue }
    if ($b.Current.IsOffscreen -or (-not $b.Current.IsEnabled)) { continue }
    $bn = ([string]$b.Current.Name).Trim()
    if (-not $bn) { continue }
    if ($bn -match $ignoreBtnRegex) { continue }
    if ($bn -match "(?i)$allowRegex") {
        $allowCands += @{ elem = $b; name = $bn; rect = $r; cx = $r.Left + $r.Width * 0.5; cy = $r.Top + $r.Height * 0.5 }
    } elseif ($bn -match "(?i)$denyRegex") {
        $denyCands += @{ elem = $b; name = $bn; rect = $r; cx = $r.Left + $r.Width * 0.5; cy = $r.Top + $r.Height * 0.5 }
    }
}

$bestPair = $null
$bestScore = -1.0
foreach ($a in $allowCands) {
    foreach ($d in $denyCands) {
        if ([Math]::Abs($a.cy - $d.cy) -gt 28.0) { continue }
        $horizDist = [Math]::Abs($a.cx - $d.cx)
        if ($horizDist -gt 420.0) { continue }
        $avgY = ($a.cy + $d.cy) * 0.5
        if ($avgY -gt $bestScore) {
            $bestScore = $avgY
            $bestPair = @{ allow = $a; deny = $d }
        }
    }
}
"""

_UIA_INSPECT_PC_APPROVAL_PS = _UIA_FIND_PC_APPROVAL_PAIR_BODY_PS + r"""
if ($null -eq $bestPair) {
    Write-Output '{"known":true,"exists":false}'
    exit 0
}

$a = $bestPair.allow
$d = $bestPair.deny
$ar = $a.rect
$dr = $d.rect
$rowTop = [Math]::Min($ar.Top, $dr.Top)
$minLeft = [Math]::Min($ar.Left, $dr.Left)
$maxRight = [Math]::Max($ar.Right, $dr.Right)

$summaryText = ''
try {
    $txtCond = New-Object System.Windows.Automation.PropertyCondition(
        [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
        [System.Windows.Automation.ControlType]::Text
    )
    $txtNodes = $targetWin.FindAll([System.Windows.Automation.TreeScope]::Descendants, $txtCond)
    $snippets = @()
    foreach ($tn in $txtNodes) {
        if ($tn.Current.IsOffscreen) { continue }
        $tr = $tn.Current.BoundingRectangle
        if ([double]::IsInfinity($tr.Left) -or $tr.Width -le 0 -or $tr.Height -le 0) { continue }
        if ($tr.Bottom -lt ($rowTop - 160.0) -or $tr.Top -gt ($rowTop + 10.0)) { continue }
        if ($tr.Right -lt ($minLeft - 80.0) -or $tr.Left -gt ($maxRight + 240.0)) { continue }
        $tv = ([string]$tn.Current.Name).Trim()
        if ($tv -and ($tv -notmatch $ignoreBtnRegex) -and $tv -ne $a.name -and $tv -ne $d.name) {
            if ($snippets -notcontains $tv) { $snippets += $tv }
        }
        if ($snippets.Count -ge 4) { break }
    }
    if ($snippets.Count -gt 0) {
        $summaryText = ($snippets -join ' ').Trim()
        if ($summaryText.Length -gt 120) { $summaryText = $summaryText.Substring(0, 120) }
    }
} catch {}

if (-not $summaryText) {
    $summaryText = "Antigravity: $($a.name) / $($d.name)"
}

$res = @{
    known = $true
    exists = $true
    allow_name = $a.name
    deny_name = $d.name
    allow_rect = @([int][Math]::Round($ar.Left), [int][Math]::Round($ar.Top), [int][Math]::Round($ar.Width), [int][Math]::Round($ar.Height))
    deny_rect = @([int][Math]::Round($dr.Left), [int][Math]::Round($dr.Top), [int][Math]::Round($dr.Width), [int][Math]::Round($dr.Height))
    summary = $summaryText
    command = $summaryText
} | ConvertTo-Json -Compress
Write-Output $res
"""

_UIA_CLICK_PC_APPROVAL_PS = _UIA_FIND_PC_APPROVAL_PAIR_BODY_PS + r"""
if ($null -eq $bestPair) {
    Write-Output '{"ok":false,"reason":"pc_approval_not_found"}'
    exit 0
}

$pick = if ($approvalDecision -eq 'deny') { $bestPair.deny } else { $bestPair.allow }
$targetBtn = $pick.elem
$r = $pick.rect
$cx = [int][Math]::Round($r.Left + $r.Width * 0.5)
$cy = [int][Math]::Round($r.Top + $r.Height * 0.5)

$invoked = $false
if (-not $dryRunMode) {
    try {
        $ip = $null
        if ($targetBtn.TryGetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern, [ref]$ip)) {
            $ip.Invoke()
            $invoked = $true
        }
    } catch {
        $invoked = $false
    }
}

$res = @{
    ok = $true
    decision = $approvalDecision
    button = $pick.name
    invoked = $invoked
    cx = $cx
    cy = $cy
} | ConvertTo-Json -Compress
Write-Output $res
"""


def inspect_antigravity_pc_approval() -> Dict[str, Any]:
    """
    Inspect the live Antigravity window for an active paired approval card
    (positive Allow/Run/Accept/Approve + negative Reject/Deny/Cancel on the same row).
    Returns {"known": True, "exists": True/False, ...} or {"known": False, ...}.
    """
    if not IS_WINDOWS:
        return {"known": False, "exists": False, "reason": "non_windows"}

    kwargs = _win_hidden_subprocess_kwargs(timeout=3.0)

    try:
        proc = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", _UIA_INSPECT_PC_APPROVAL_PS],
            **kwargs,
        )
    except subprocess.TimeoutExpired:
        return {"known": False, "exists": False, "reason": "uia_timeout"}
    except OSError as exc:
        return {"known": False, "exists": False, "reason": f"uia_exec_error: {exc}"}

    raw_out = (proc.stdout or "").strip().splitlines()
    if not raw_out:
        return {"known": False, "exists": False, "reason": "uia_empty_output"}
    try:
        info = json.loads(raw_out[-1])
    except Exception:
        return {"known": False, "exists": False, "reason": "uia_parse_error"}

    if not info.get("known"):
        return {
            "known": False,
            "exists": False,
            "reason": str(info.get("reason") or "antigravity_window_not_found"),
        }

    if not info.get("exists"):
        return {"known": True, "exists": False}

    allow_name = str(info.get("allow_name") or "Allow")
    deny_name = str(info.get("deny_name") or "Reject")
    summary = str(info.get("summary") or f"Antigravity: {allow_name} / {deny_name}").strip()
    command = str(info.get("command") or summary).strip()
    fp_src = f"{allow_name}|{deny_name}|{summary[:60]}".encode("utf-8")
    fingerprint = hashlib.sha1(fp_src).hexdigest()[:12]

    return {
        "known": True,
        "exists": True,
        "fingerprint": fingerprint,
        "allow_name": allow_name,
        "deny_name": deny_name,
        "allow_rect": info.get("allow_rect") or [],
        "deny_rect": info.get("deny_rect") or [],
        "summary": summary,
        "command": command,
    }


def click_antigravity_pc_approval(decision: str, dry_run: bool = False) -> Dict[str, Any]:
    """
    Click the live Antigravity approval button corresponding to `decision` ('allow' or 'deny').
    Uses UIA InvokePattern first (background-safe, zero cursor jump), falling back to DPI-v2 click.
    """
    dec = "deny" if str(decision or "").strip().lower() in ("deny", "reject", "rejected", "block", "cancel") else "allow"
    if not IS_WINDOWS:
        return {"ok": False, "decision": dec, "reason": "non_windows"}

    prefix = f"$approvalDecision = '{dec}'\n$dryRunMode = {'$true' if dry_run else '$false'}\n"
    kwargs = _win_hidden_subprocess_kwargs(timeout=3.5)

    try:
        proc = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", prefix + _UIA_CLICK_PC_APPROVAL_PS],
            **kwargs,
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "decision": dec, "reason": "uia_timeout"}
    except OSError as exc:
        return {"ok": False, "decision": dec, "reason": f"uia_exec_error: {exc}"}

    raw_out = (proc.stdout or "").strip().splitlines()
    if not raw_out:
        return {"ok": False, "decision": dec, "reason": "uia_empty_output"}
    try:
        info = json.loads(raw_out[-1])
    except Exception:
        return {"ok": False, "decision": dec, "reason": "uia_parse_error"}

    if not info.get("ok"):
        return {
            "ok": False,
            "decision": dec,
            "reason": str(info.get("reason") or "pc_approval_not_found"),
        }

    cx = int(info.get("cx", 0) or 0)
    cy = int(info.get("cy", 0) or 0)
    btn_name = str(info.get("button") or "")
    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "decision": dec,
            "button": btn_name,
            "coords": [cx, cy],
        }

    if info.get("invoked"):
        return {
            "ok": True,
            "method": "uia_invoke",
            "decision": dec,
            "button": btn_name,
            "coords": [cx, cy],
        }

    if cx == 0 and cy == 0:
        return {"ok": False, "decision": dec, "button": btn_name, "reason": "invalid_button_rect"}

    fg_hwnd = user32.GetForegroundWindow()
    fg_proc = get_window_process_basename(fg_hwnd).lower() if fg_hwnd else ""
    if "antigravity" not in fg_proc:
        focus_antigravity_window()
        fg_hwnd = user32.GetForegroundWindow()

    if fg_hwnd:
        wr = RECT()
        if user32.GetWindowRect(fg_hwnd, ctypes.byref(wr)):
            if not (wr.left + 4 <= cx <= wr.right - 4 and wr.top + 4 <= cy <= wr.bottom - 4):
                return {
                    "ok": False,
                    "decision": dec,
                    "button": btn_name,
                    "coords": [cx, cy],
                    "reason": "click_out_of_window_bounds",
                }

    orig = POINT()
    had_orig = bool(user32.GetCursorPos(ctypes.byref(orig)))
    user32.SetCursorPos(cx, cy)
    time.sleep(0.02)
    sent = _send_inputs(
        [
            _make_mouse_input(flags=MOUSEEVENTF_LEFTDOWN),
            _make_mouse_input(flags=MOUSEEVENTF_LEFTUP),
        ]
    )
    time.sleep(0.02)
    if had_orig:
        user32.SetCursorPos(orig.x, orig.y)

    return {
        "ok": sent == 2,
        "method": "uia_click",
        "decision": dec,
        "button": btn_name,
        "coords": [cx, cy],
    }


