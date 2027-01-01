import json
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen

_DEBUG_PORT = 9222
_DEBUG_PORT_POLL_SECONDS = 0.2
_PROFILE_DIR = Path(tempfile.gettempdir()) / "cdpify-chrome-profile"


_CHROME_CANDIDATES = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    "google-chrome",
    "chromium",
]


# smelt: ignore[complexity/unused-definition] -- The example scripts import it from chrome.
def get_ws_url(start_url: str = "about:blank") -> str:
    _ensure_chrome_running(start_url=start_url)

    with urlopen(f"http://127.0.0.1:{_DEBUG_PORT}/json") as response:
        pages = json.load(response)

    if not pages:
        raise SystemExit("No pages found even though Chrome is running.")

    return pages[0]["webSocketDebuggerUrl"]


def _ensure_chrome_running(
    timeout_seconds: float = 10.0, start_url: str = "about:blank"
) -> None:
    if _is_debug_port_open():
        return

    _PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    chrome = _find_chrome()

    subprocess.Popen(
        [
            chrome,
            f"--remote-debugging-port={_DEBUG_PORT}",
            f"--user-data-dir={_PROFILE_DIR}",
            "--no-first-run",
            "--no-default-browser-check",
            start_url,
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        if _is_debug_port_open():
            return
        time.sleep(_DEBUG_PORT_POLL_SECONDS)

    raise SystemExit(f"Chrome did not open the debug port within {timeout_seconds}s")


def _find_chrome() -> str:
    for candidate in _CHROME_CANDIDATES:
        if Path(candidate).exists() or shutil.which(candidate):
            return candidate
    raise SystemExit(
        "Chrome executable not found. Set _CHROME_CANDIDATES in chrome.py."
    )


def _is_debug_port_open() -> bool:
    try:
        with urlopen(f"http://127.0.0.1:{_DEBUG_PORT}/json/version", timeout=1):
            return True
    except URLError:
        return False
