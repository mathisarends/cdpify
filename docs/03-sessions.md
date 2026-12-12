# Level 3: Multiple targets

A browser WebSocket can control several targets, including tabs, iframes and
workers. `CdpConnection` owns that WebSocket. Each `CdpClient` sends commands
and receives events on one session.

A **target ID** identifies the tab or other target. A **session ID** identifies
an attachment to it. Two attachments to the same tab have different session IDs.

## Connect to the browser

Use the browser-level URL from `http://localhost:9222/json/version`:

```python
import json
from urllib.request import urlopen

with urlopen("http://localhost:9222/json/version", timeout=5) as response:
    browser_ws_url = json.load(response)["webSocketDebuggerUrl"]
```

## Attach to a target

`await connection.attach(target_id)` sends `Target.attachToTarget` with
`flatten=True`. The returned client has a read-only `session_id` of type `str`.

```python
from cdpify import CdpConnection

async with CdpConnection(browser_ws_url) as connection:
    created = await connection.target.create_target(url="about:blank")
    tab = await connection.attach(created.target_id)
    await tab.page.enable()
    await tab.page.navigate(url="https://example.com")
```

Both objects expose the generated domains, `execute()`, `listen()` and
`listen_raw()`. Chrome determines which commands a given target supports.

## Switching tabs

Keep a client for each tab you want to use. Bringing a tab to the front
changes what Chrome displays. Commands on the other client still reach the
other tab, even while it is in the background.

```python
async with CdpConnection(browser_ws_url) as connection:
    a = await connection.target.create_target(url="about:blank")
    b = await connection.target.create_target(url="about:blank")
    first = await connection.attach(a.target_id)
    second = await connection.attach(b.target_id)

    await first.runtime.evaluate(expression="document.title = 'First'")
    await second.page.bring_to_front()
    title = await first.runtime.evaluate(expression="document.title")
    print(title.result.value)  # First
    await first.page.bring_to_front()
    await second.detach()  # The second tab stays open.
    await connection.target.close_target(target_id=b.target_id)
```

## Bind an existing session

When Chrome reports an existing flat session, for example in a
`Target.attachedToTarget` event, bind it locally with `for_session()`.
This sends no command and leaves the foreground tab unchanged.

```python
tab = connection.for_session(session_id)
await tab.page.enable()
await tab.execute("Runtime.evaluate", {"expression": "1 + 1"})
```

## Concurrency

Clients keep their routes when shared between tasks. Given two open sessions:

```python
import asyncio

title_a, title_b = await asyncio.gather(
    first.runtime.evaluate(expression="document.title"),
    second.runtime.evaluate(expression="document.title"),
)
```

## Session events

`tab.listen(Event)` yields only that session's events.
`connection.listen(Event)` yields root events. `connection.listen_all(Event)`
yields events from every scope together with their session IDs. See
[Events](02-events.md#scopes-root-session-all).

## When a session ends

`await tab.detach()` releases the session. Chrome also reports detachment
when a target closes. In either case, all clients bound to that session
share its lifetime, including clients obtained through `for_session()`.

- Existing subscriptions drain their buffered events and then end.
- New commands and subscriptions raise `CDPSessionClosedError` locally.
- Other sessions on the same target remain usable after a single detach.

After reconnecting, attach again or bind a session on the new connection.
Previously cached domain objects still belong to the old connection.

## Routing vs. `sessionId` parameters

Choose the route for both generated and raw commands through the receiver.
Protocol parameters called `sessionId` remain regular typed parameters.
`client.detach()` sends `Target.detachFromTarget` on the root connection.
If a parent session attached a child, send the command on that parent with
`await parent.target.detach_from_target(session_id=child_id)`.

## Timeouts

Sessions inherit the connection's `default_timeout_seconds`. See
[Timeouts and errors](04-timeouts-and-errors.md#timeouts).

## Next

**Level 4: [Timeouts and errors](04-timeouts-and-errors.md).** Put deadlines
on calls and handle everything that can go wrong. A complete multi-tab crawler
is in the [cookbook](cookbook.md#level-3-multiple-targets).
