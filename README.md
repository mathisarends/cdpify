# cdpify

[![PyPI version](https://img.shields.io/pypi/v/cdpify?style=for-the-badge&logo=pypi&logoColor=white&color=3776AB)](https://pypi.org/project/cdpify/)
[![Python 3.12 | 3.13 | 3.14 | 3.15](https://img.shields.io/badge/python-3.12%20%7C%203.13%20%7C%203.14%20%7C%203.15-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://github.com/mathisarends/cdpify/blob/main/.github/workflows/ci.yaml)
[![CI status](https://img.shields.io/github/actions/workflow/status/mathisarends/cdpify/ci.yaml?branch=main&style=for-the-badge&logo=githubactions&logoColor=white&label=CI)](https://github.com/mathisarends/cdpify/actions/workflows/ci.yaml)

**A typed, async Python SDK generated from the [Chrome DevTools Protocol specification](https://github.com/ChromeDevTools/devtools-protocol).**

CDP is precise in the spec and verbose on the wire. Commands, replies and
events share one WebSocket. In Python, method names become strings, parameters
become dictionaries and a typo in a response key can go unnoticed until runtime.

cdpify turns each of the **59 CDP domains** into a Python namespace. Type
`tab.dom.` and your editor lists the commands. Pick one and you get its
keyword arguments, documentation and return type straight from the spec.

## From CDP to Python

To find all links in a [connected tab](https://github.com/mathisarends/cdpify/blob/main/docs/01-first-steps.md#your-first-script),
get the document and pass its root node ID to `DOM.querySelectorAll`.

**Raw CDP** via `tab.execute()`

```python
document = await tab.execute("DOM.getDocument")
links = await tab.execute(
    "DOM.querySelectorAll",
    {"nodeId": document["root"]["nodeId"], "selector": "a[href]"},
)
print(links["nodeIds"])
```

**The same commands** via the generated `tab.dom` namespace

```python
document = await tab.dom.get_document()
links = await tab.dom.query_selector_all(
    node_id=document.root.node_id,
    selector="a[href]",
)
print(links.node_ids)
```

The generated method returns a `QuerySelectorAllResult` dataclass. Pyright
infers `list[NodeId]` for `links.node_ids`. Try passing `nodeId=` instead of
`node_id=` or reading `links.node_id`. Pyright catches either mistake before
you run the code.

The same naming rules apply across the [CDP reference](https://chromedevtools.github.io/devtools-protocol/).
For example, `DOM.getOuterHTML` becomes `tab.dom.get_outer_html()` and
`outerHTML` becomes `outer_html`. cdpify handles the wire spelling in both
directions. You can still use `execute()` for commands newer than the bundled spec.

## Typed events

cdpify matches replies by ID and routes events to subscribers by session.
To see the HTTP status of a page reload, subscribe to
`Network.responseReceived` before triggering the reload.

```python
from cdpify.domains.network import ResourceType, ResponseReceivedEvent

await tab.network.enable()
async with tab.listen(ResponseReceivedEvent, timeout_seconds=10) as responses:
    await tab.page.reload(ignore_cache=True)
    async for event in responses:
        if event.type is ResourceType.DOCUMENT:
            print(event.response.status, event.response.url)
            break
```

`listen(ResponseReceivedEvent)` gives the loop a typed event. Your editor
knows `event.type` is a `ResourceType` enum and `event.response.status` is an
`int`. cdpify [decodes each event on first read](https://github.com/mathisarends/cdpify/blob/main/docs/02-events.md#event-models-are-shared-and-read-only)
and shares the result across listeners for that event class.

## Get started

```bash
pip install "cdpify[websocket]"
```

Requires **Python 3.12+**. The core has no required dependencies. The
`websocket` extra adds the Chrome transport, and `orjson` is optional for
faster JSON encoding and decoding.

Follow [First steps](https://github.com/mathisarends/cdpify/blob/main/docs/01-first-steps.md)
to start Chrome and find a page's WebSocket URL. Inside
`async with CdpConnection(page_ws_url) as tab:` you can run the examples above.
For several tabs, `await browser.attach(target_id)` returns a session-bound
`CdpClient` with the same domain namespaces.

Upgrading from 0.6.x? Replace `CdpClient(page_ws_url)` with
`CdpConnection(page_ws_url)`. The [migration guide](https://github.com/mathisarends/cdpify/blob/main/docs/migration.md#06x--070)
shows how to update session handling and raw commands.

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

The code generator was inspired by [`cdp-use`](https://github.com/browser-use/cdp-use).
