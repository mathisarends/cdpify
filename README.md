# cdpify

[![PyPI version](https://img.shields.io/pypi/v/cdpify?style=for-the-badge&logo=pypi&logoColor=white&color=3776AB)](https://pypi.org/project/cdpify/)
[![Python versions](https://img.shields.io/pypi/pyversions/cdpify?style=for-the-badge&logo=python&logoColor=white&color=3776AB)](https://pypi.org/project/cdpify/)
[![CI status](https://img.shields.io/github/actions/workflow/status/mathisarends/cdpify/ci.yaml?branch=main&style=for-the-badge&logo=githubactions&logoColor=white&label=CI)](https://github.com/mathisarends/cdpify/actions/workflows/ci.yaml)

A typed, async Python client for the [Chrome DevTools Protocol](https://chromedevtools.github.io/devtools-protocol/).
Open tabs, inspect network traffic and capture screenshots from Python.
cdpify generates methods, result dataclasses and events from the protocol
specification, so your editor can suggest commands and show their parameters
as you type.

Python **3.12+**. The core has no required dependencies. The `websocket` extra
connects to Chrome or Chromium, and `orjson` speeds up JSON encoding and decoding.

## Take a screenshot

Install cdpify with WebSocket support.

```bash
pip install "cdpify[websocket]"
```

Start Chrome with remote debugging enabled and a separate profile. Leave it
running. Use this command on Linux or follow the
[macOS and Windows instructions](https://github.com/mathisarends/cdpify/blob/main/docs/01-first-steps.md#start-a-browser).

```bash
google-chrome --remote-debugging-port=9222 --user-data-dir=/tmp/cdpify-profile
```

Save the script below as `screenshot.py` and run `python screenshot.py` in
another terminal. It opens the Python documentation in a new tab, waits for
the page to load and saves **`desktop.png`** in the current directory.

> **Using 0.6.x from PyPI?** Replace the `CdpConnection` import below with
> `from cdpify import CdpClient as CdpConnection`. The
> [migration guide](https://github.com/mathisarends/cdpify/blob/main/docs/migration.md)
> explains the change.

```python
import asyncio
import base64
import json
from pathlib import Path
from urllib.request import urlopen

from cdpify import CdpConnection
from cdpify.domains.page import LoadEventFiredEvent


async def main() -> None:
    with urlopen("http://127.0.0.1:9222/json/version", timeout=5) as response:
        browser_url = json.load(response)["webSocketDebuggerUrl"]

    async with CdpConnection(browser_url) as browser:
        target = await browser.target.create_target(url="about:blank")
        tab = await browser.attach(target.target_id)

        await tab.page.enable()
        async with tab.listen(LoadEventFiredEvent) as loaded:
            navigation = await tab.page.navigate(url="https://docs.python.org/3/")
            if navigation.error_text:
                raise RuntimeError(navigation.error_text)
            await loaded.next(timeout_seconds=10)

        screenshot = await tab.page.capture_screenshot(format="png")
        Path("desktop.png").write_bytes(base64.b64decode(screenshot.data))


asyncio.run(main())
```

Chrome publishes its WebSocket URL at `/json/version`. `CdpConnection` opens
that socket, and `browser.attach()` returns a `CdpClient` for one tab. You
can switch tabs without changing which page the script captures.

`page.enable()` turns on page events. The script starts listening **before**
it calls `navigate()` because a fast page can finish loading before that call
returns. Chrome sends the screenshot as a Base64 string, so the last line
inside the block decodes `screenshot.data` into PNG bytes.

## Try a mobile viewport

Add this call just before `await tab.page.enable()` at the same indentation
level. Change `desktop.png` to `mobile.png` and run the script again.

```python
await tab.emulation.set_device_metrics_override(
    width=390,
    height=844,
    device_scale_factor=1,
    mobile=True,
)
```

Open the two images side by side. In **`mobile.png`**, the documentation links
stack in a single column. With a device scale factor of 1, each CSS pixel
maps to one image pixel, giving you a **390 × 844** screenshot.

You can translate commands from the CDP reference the same way across all 59
domains. Chrome's `Emulation.setDeviceMetricsOverride` becomes
`tab.emulation.set_device_metrics_override()`, and `deviceScaleFactor` becomes
`device_scale_factor`.

## Explore cdpify

| Task | Guide |
| --- | --- |
| Connect to an existing tab and run JavaScript | [First steps](https://github.com/mathisarends/cdpify/blob/main/docs/01-first-steps.md) |
| Wait for a page load or stream network requests | [Events](https://github.com/mathisarends/cdpify/blob/main/docs/02-events.md) |
| Drive several tabs over one connection | [Multiple targets](https://github.com/mathisarends/cdpify/blob/main/docs/03-sessions.md) |
| Set deadlines and handle failed commands | [Timeouts and errors](https://github.com/mathisarends/cdpify/blob/main/docs/04-timeouts-and-errors.md) |
| Tune buffering or bring your own transport | [Configuration and transports](https://github.com/mathisarends/cdpify/blob/main/docs/05-configuration-and-transports.md) |
| Extract links, capture console output or mock an API | [Cookbook](https://github.com/mathisarends/cdpify/blob/main/docs/cookbook.md) |

Browse the [runnable examples](https://github.com/mathisarends/cdpify/tree/main/examples)
or see the [development guide](https://github.com/mathisarends/cdpify/blob/main/docs/development.md)
to run tests and regenerate the client. Check the
[changelog](https://github.com/mathisarends/cdpify/blob/main/CHANGELOG.md) before upgrading.

cdpify generates its API from the [official CDP specification](https://github.com/ChromeDevTools/devtools-protocol).
The code generator was inspired by [`cdp-use`](https://github.com/browser-use/cdp-use).
