"""Freyja — a printed document as a PDF, made by the server.

The documents are HTML pages (printing.py) the browser prints. To store and
email them, the server prints them itself with a headless browser: Microsoft
Edge on Windows (always there), Chrome or Chromium elsewhere — exactly the
page a person would print. SM_BROWSER points at another one if needed.

Without any browser the HTML itself is stored, so a document is never lost.
"""
import glob
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

_FOUND = None


def browser():
    global _FOUND
    if _FOUND is not None:
        return _FOUND or None
    cands = [os.environ.get("SM_BROWSER")]
    if sys.platform.startswith("win"):
        for base in (os.environ.get("PROGRAMFILES(X86)"), os.environ.get("PROGRAMFILES"), os.environ.get("LOCALAPPDATA")):
            if base:
                cands += [os.path.join(base, "Microsoft", "Edge", "Application", "msedge.exe"),
                          os.path.join(base, "Google", "Chrome", "Application", "chrome.exe")]
    else:
        cands += [shutil.which(n) for n in ("chromium", "chromium-browser", "google-chrome", "microsoft-edge")]
        cands += sorted(glob.glob("/opt/pw-browsers/chromium-*/chrome-linux/chrome"))
    _FOUND = next((c for c in cands if c and os.path.exists(c)), "")
    return _FOUND or None


def render(html: str):
    """(bytes, extension): the PDF, or the HTML when no browser can print it."""
    exe = browser()
    if not exe:
        return html.encode("utf-8"), "html"
    with tempfile.TemporaryDirectory(prefix="sm-pdf-") as tmp:
        src, out = Path(tmp) / "doc.html", Path(tmp) / "doc.pdf"
        src.write_text(html, encoding="utf-8")
        cmd = [exe, "--headless=new", "--disable-gpu", "--no-pdf-header-footer", "--no-first-run",
               "--disable-background-networking", "--disable-component-update", "--disable-sync",
               f"--user-data-dir={Path(tmp) / 'profile'}", f"--print-to-pdf={out}", src.as_uri()]
        if not sys.platform.startswith("win"):
            cmd.insert(1, "--no-sandbox")
        try:
            subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=90,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.TimeoutExpired) as e:
            print(f"[pdf] {exe} failed: {e}")
        if out.exists() and out.stat().st_size > 0:
            return out.read_bytes(), "pdf"
    return html.encode("utf-8"), "html"
