#!/usr/bin/env python3
"""Shared cross-platform runtime helpers for oil-slide scripts.

Provides:
  - UTF-8 stdio configuration for piped/redirected streams (fixes Windows GBK UnicodeEncodeError).
  - Unified Chrome/Chromium/Edge discovery across macOS, Linux, and Windows.
  - Playwright cached Chromium/headless-shell discovery (all valid installs, highest numeric revision first).
  - Resilient Playwright Chromium launch with clean fallback order.
"""
from __future__ import annotations

import os
import re
import shutil
import sys
from pathlib import Path
from typing import Any


# Both Chromium consumers must reproduce the offline player's ?slide=N state
# before waiting on fonts, images and animation frames.
ACTIVATE_CANVAS_JS = """
    if (document.body.dataset.player === 'none') {
        const slides = document.querySelectorAll('#deck-stage > section.slide');
        const active = slides[targetIdx - 1];
        if (!active) throw new Error('Missing canvas slide ' + targetIdx);
        document.body.classList.add('capture-mode');
        slides.forEach(el => el.classList.toggle('is-active', el === active));
        document.body.dataset.polarity = active.dataset.polarity || 'light';
        const bg = active.dataset.bg || getComputedStyle(active).background;
        if (bg) {
            document.documentElement.style.background = bg;
            document.body.style.background = bg;
        }
    }
"""


def configure_utf8_stdio() -> None:
    """Reconfigure non-TTY stdout/stderr to UTF-8 so piped JSON/Chinese never fails on Windows GBK."""
    for stream in (sys.stdout, sys.stderr):
        if stream is None:
            continue
        try:
            if not stream.isatty() and hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def _is_windows() -> bool:
    return os.name == "nt" or sys.platform == "win32"


def _is_executable_file(path: Path) -> bool:
    try:
        if not path.is_file():
            return False
        if _is_windows():
            return True
        return os.access(path, os.X_OK)
    except OSError:
        return False


def find_chrome_binary(explicit: str | None = None) -> str | None:
    """Locate a system Chrome/Chromium/Edge executable across macOS, Linux, and Windows."""
    candidates: list[str] = []

    if explicit and explicit.strip():
        candidates.append(explicit.strip())

    for env_key in ("CHROME_BIN", "CHROMIUM_BIN"):
        env_val = (os.environ.get(env_key) or "").strip()
        if env_val:
            candidates.append(env_val)

    for cmd in ("google-chrome", "chromium", "chromium-browser", "chrome", "msedge"):
        found = shutil.which(cmd)
        if found:
            candidates.append(found)

    if _is_windows():
        for root_env in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
            base = (os.environ.get(root_env) or "").strip()
            if base:
                base_p = Path(base)
                candidates.extend(
                    [
                        str(base_p / "Google" / "Chrome" / "Application" / "chrome.exe"),
                        str(base_p / "Microsoft" / "Edge" / "Application" / "msedge.exe"),
                        str(base_p / "Chromium" / "Application" / "chrome.exe"),
                    ]
                )
    elif sys.platform == "darwin":
        candidates.extend(
            [
                "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
                "/Applications/Chromium.app/Contents/MacOS/Chromium",
                "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
            ]
        )
    else:
        candidates.extend(
            [
                "/usr/bin/google-chrome",
                "/usr/bin/chromium",
                "/usr/bin/chromium-browser",
                "/usr/bin/microsoft-edge",
            ]
        )

    seen: set[str] = set()
    for cand in candidates:
        if not cand or cand in seen:
            continue
        seen.add(cand)
        cand_p = Path(cand)
        if _is_executable_file(cand_p):
            return str(cand_p)
    return None


def iter_playwright_cached_chromiums() -> list[str]:
    """Return all valid cached Playwright Chromium / headless-shell binaries, newest revision first."""
    pw_roots: list[Path] = []
    pw_env = (os.environ.get("PLAYWRIGHT_BROWSERS_PATH") or "").strip()
    if pw_env and pw_env != "0":
        pw_roots.append(Path(pw_env))

    try:
        home_dir: Path | None = Path.home()
    except RuntimeError:
        home_dir = None

    if _is_windows():
        local_app = (os.environ.get("LOCALAPPDATA") or "").strip()
        if local_app:
            pw_roots.append(Path(local_app) / "ms-playwright")
        elif home_dir is not None:
            pw_roots.append(home_dir / "AppData" / "Local" / "ms-playwright")
    elif sys.platform == "darwin":
        pw_roots.append(Path("/ms-playwright"))
        if home_dir is not None:
            pw_roots.extend(
                [
                    home_dir / "Library" / "Caches" / "ms-playwright",
                    home_dir / ".cache" / "ms-playwright",
                ]
            )
    else:
        xdg_cache = (os.environ.get("XDG_CACHE_HOME") or "").strip()
        if xdg_cache:
            pw_roots.append(Path(xdg_cache) / "ms-playwright")
        if home_dir is not None:
            pw_roots.append(home_dir / ".cache" / "ms-playwright")
        pw_roots.append(Path("/ms-playwright"))
        if home_dir is not None:
            pw_roots.append(home_dir / "Library" / "Caches" / "ms-playwright")

    if _is_windows():
        full_rel_bins = (
            "chrome-win64/chrome.exe",
            "chrome-win/chrome.exe",
        )
        shell_rel_bins = (
            "chrome-headless-shell-win64/chrome-headless-shell.exe",
            "chrome-headless-shell-win32/chrome-headless-shell.exe",
            "chrome-win64/headless_shell.exe",
            "chrome-win/headless_shell.exe",
        )
    elif sys.platform == "darwin":
        full_rel_bins = (
            "chrome-mac-arm64/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing",
            "chrome-mac-x64/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing",
            "chrome-mac-arm64/Chromium.app/Contents/MacOS/Chromium",
            "chrome-mac-x64/Chromium.app/Contents/MacOS/Chromium",
            "chrome-mac/Chromium.app/Contents/MacOS/Chromium",
        )
        shell_rel_bins = (
            "chrome-headless-shell-mac-arm64/chrome-headless-shell",
            "chrome-headless-shell-mac-x64/chrome-headless-shell",
            "chrome-mac-arm64/headless_shell",
            "chrome-mac-x64/headless_shell",
            "chrome-mac/headless_shell",
        )
    else:
        full_rel_bins = (
            "chrome-linux64/chrome",
            "chrome-linux-arm64/chrome",
            "chrome-linux/chrome",
        )
        shell_rel_bins = (
            "chrome-headless-shell-linux64/chrome-headless-shell",
            "chrome-headless-shell-linux-arm64/chrome-headless-shell",
            "chrome-linux64/headless_shell",
            "chrome-linux/headless_shell",
        )

    rev_re = re.compile(r"^(chromium|chromium_headless_shell)-(\d+)$")

    def _rev_sort_key(p: Path) -> tuple[int, int, str]:
        m = rev_re.match(p.name)
        if not m:
            return (-1, -1, p.name)
        kind_rank = 1 if m.group(1) == "chromium" else 0
        return (int(m.group(2)), kind_rank, p.name)

    results: list[str] = []
    seen_bins: set[str] = set()
    seen_roots: set[str] = set()
    for pw_root in pw_roots:
        root_key = str(pw_root)
        if root_key in seen_roots:
            continue
        seen_roots.add(root_key)
        try:
            if not pw_root.is_dir():
                continue
            rev_dirs = sorted(
                (p for p in pw_root.iterdir() if p.is_dir() and rev_re.match(p.name)),
                key=_rev_sort_key,
                reverse=True,
            )
        except OSError:
            continue

        for rev_dir in rev_dirs:
            rel_bins = full_rel_bins if rev_dir.name.startswith("chromium-") else shell_rel_bins
            for rel_bin in rel_bins:
                cand_p = rev_dir / rel_bin
                if _is_executable_file(cand_p):
                    cand_str = str(cand_p)
                    if cand_str not in seen_bins:
                        seen_bins.add(cand_str)
                        results.append(cand_str)
    return results


def find_playwright_cached_chromium() -> str | None:
    """Locate the highest-revision cached Playwright Chromium or headless shell binary."""
    cached = iter_playwright_cached_chromiums()
    return cached[0] if cached else None


def find_browser(explicit: str | None = None) -> str | None:
    """Locate Chrome/Chromium/Edge (explicit, CHROME_BIN/BROWSER_BIN, system install, or Playwright cache)."""
    if explicit and explicit.strip():
        cand = Path(explicit.strip())
        if _is_executable_file(cand):
            return str(cand)
    for env_key in ("CHROME_BIN", "BROWSER_BIN", "CHROMIUM_BIN"):
        env_val = (os.environ.get(env_key) or "").strip()
        if env_val:
            cand = Path(env_val)
            if _is_executable_file(cand):
                return str(cand)
    found = find_chrome_binary()
    if found:
        return found
    return find_playwright_cached_chromium()


_LAUNCH_FALLBACK_TOKENS = (
    "executable doesn't exist",
    "executable does not exist",
    "failed to launch",
    "could not find browser",
    "chromium distribution",
    "chrome distribution",
    "msedge distribution",
    "distribution is not found",
    "is not installed",
    "no such file or directory",
    "cannot find the file",
    "enoent",
    "eacces",
    "playwright install",
    "spawn ",
    "host system is missing dependencies",
    "missing dependencies to run browsers",
    "target page, context or browser has been closed",
    "browser logs:",
)


def _is_transient_launch_error(exc: BaseException) -> bool:
    """Return True only for browser-missing / binary-spawn errors that merit fallback."""
    if isinstance(exc, (TypeError, ValueError, KeyError, AttributeError)):
        return False
    if isinstance(exc, (FileNotFoundError, PermissionError, OSError)):
        return True
    msg = str(exc).lower()
    return any(tok in msg for tok in _LAUNCH_FALLBACK_TOKENS)


def launch_chromium(
    playwright_obj: Any,
    *,
    headless: bool = True,
    args: list[str] | None = None,
    executable_path: str | None = None,
    chromium_sandbox: bool | None = None,
    discover_system: bool = True,
) -> Any:
    """Launch Playwright Chromium with resilient cross-platform fallback order.

    Order:
      1. Explicit caller/env `executable_path` (when provided).
      2. Default Playwright bundled Chromium (no `executable_path` or `channel`).
      3. All discovered cached Playwright Chromium / headless-shell binaries (newest revision first).
      4. Auto-discovered system Chrome/Edge (`find_chrome_binary()`, when `discover_system=True`).
      5. `channel="chrome"`, then `channel="msedge"`.
    """
    base_kw: dict[str, Any] = {"headless": headless}
    if args is not None:
        base_kw["args"] = list(args)
    if chromium_sandbox is not None:
        base_kw["chromium_sandbox"] = chromium_sandbox

    attempts: list[dict[str, Any]] = []
    seen_sigs: set[tuple[str | None, str | None]] = set()

    def _add_attempt(exec_path: str | None = None, channel: str | None = None) -> None:
        sig = (exec_path, channel)
        if sig in seen_sigs:
            return
        seen_sigs.add(sig)
        kw = dict(base_kw)
        if exec_path:
            kw["executable_path"] = exec_path
        if channel:
            kw["channel"] = channel
        attempts.append(kw)

    resolved_exec = executable_path.strip() if isinstance(executable_path, str) and executable_path.strip() else None
    if not resolved_exec:
        for env_key in ("CHROME_BIN", "CHROMIUM_BIN", "OIL_CHROME_BIN"):
            env_val = (os.environ.get(env_key) or "").strip()
            if env_val and _is_executable_file(Path(env_val)):
                resolved_exec = str(Path(env_val))
                break
    if resolved_exec:
        _add_attempt(exec_path=resolved_exec)

    # Default Playwright bundled Chromium
    _add_attempt()
    # All discovered cached Playwright Chromium / headless-shell binaries (newest revision first)
    for cached_exec in iter_playwright_cached_chromiums():
        _add_attempt(exec_path=cached_exec)
    # Auto-discovered system Chrome/Edge binary (after Playwright's own cache)
    if discover_system:
        sys_chrome = find_chrome_binary()
        if sys_chrome:
            _add_attempt(exec_path=sys_chrome)
    # System channels via Playwright
    _add_attempt(channel="chrome")
    _add_attempt(channel="msedge")

    last_exc: Exception | None = None
    for kw in attempts:
        try:
            return playwright_obj.chromium.launch(**kw)
        except Exception as exc:
            if not _is_transient_launch_error(exc):
                raise
            last_exc = exc

    assert last_exc is not None
    raise last_exc
