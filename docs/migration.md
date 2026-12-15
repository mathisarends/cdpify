# Migration guide

This page lists the changes you have to make in your code when upgrading. For
everything else that changed, see the [changelog](../CHANGELOG.md).

## 0.8.0 → 0.9.0

| Area | What to change |
| --- | --- |
| Raw event parameters | `event.params` of `TransportEvent` and raw listeners is a read-only `Mapping`. Assigning, deleting or `pop()`-ing a key raises. Use `dict(event.params)` to serialize it with `json.dumps()` or to edit top-level keys, and `deepcopy(dict(event.params))` to edit nested values. Type hints that say `dict[str, Any]` become `Mapping[str, Any]`. |
| `UNSET` in truth tests | `UNSET` is falsy. `value or default` now returns `default` for an omitted field, and `if value:` is false. To tell an omitted field from a falsy value such as `0` or `""`, compare with `value is UNSET`. |

## 0.7.0 → 0.8.0

| Area | What to change |
| --- | --- |
| `ReceivedEvent` | Import it from `cdpify`; `cdpify.events` no longer exports it. It has a third field, `client`. Code that builds one, such as a test fake, must pass the client or connection the event arrived on. |
| `listen()`, `listen_all()` | Pass event classes positionally. The `event_type=` keyword is gone because both methods accept several classes. |
| Commands on a closing tab | A command that is waiting for its reply when its session ends now raises `CDPSessionClosedError` at once. It used to raise `CDPTimeoutError` after the command deadline. Catch `CDPSessionClosedError`, or its base `CDPConnectionError`, where you handled the timeout. |
| `for_session()` | An open session has one client, and `for_session()` returns it on every call. Code that relied on getting separate objects for one session ID must not. |
| Nested sessions | A session that was attached through another one is closed locally as soon as that parent session ends. Replace `parent.target.detach_from_target(session_id=child.session_id)` with `await child.detach()`. |
| Command parameters | NaN and infinity raise `ValueError`. Generated models in raw `execute()` parameters raise `TypeError`, so pass `encode_cdp(model)`. With `orjson`, both used to be sent in a wrong form. |

Session lookups you keep by hand can go. `received.client` replaces
`connection.for_session(received.session_id)` together with its special case
for root events, and `client.target_id` replaces a map from session ID to
target ID.

## 0.6.x → 0.7.0

Choose the type by the lifetime your code manages. A `CdpConnection` owns
one transport. A `CdpClient` uses one session on that connection.

| In 0.6.x | In 0.7.0 |
| --- | --- |
| `async with CdpClient(url) as client:` | `async with CdpConnection(url) as connection:` |
| `CdpClient(transport=transport)` | `CdpConnection(transport=transport)` |
| `tab: CdpSession = await client.attach(target_id)` | `tab: CdpClient = await connection.attach(target_id)` |
| `client.bind_session(sid)` | `connection.for_session(sid)` |
| `client.execute(method, params, session_id=sid)` | `connection.for_session(sid).execute(method, params)` |
| `client.listen_all(Event)` | `connection.listen_all(Event)` |
| `await client.target.detach_from_target(session_id=tab.session_id)` | `await tab.detach()` |

Both types expose the generated domains, `execute()`, `listen()` and
`listen_raw()`. Helpers that work on either can take a union:

```python
from cdpify import CdpClient, CdpConnection


async def title(page: CdpConnection | CdpClient) -> str:
    result = await page.runtime.evaluate(expression="document.title")
    return str(result.result.value)
```

Keep the existing `timeout_seconds`, `default_timeout_seconds`,
`open_timeout_seconds` and `close_timeout_seconds` keywords. Direct page
WebSocket URLs still work with `CdpConnection`. For multiple tabs, see
[Multiple targets](03-sessions.md).

If you subclass `DomainAccessors`, call `super().__init__(executor)` and
access the cached domains through their read-only properties. The
`CommandExecutor` protocol now requires only `execute(*, method, params)`.
The public `execute()` methods still accept positional `method` and `params`
and the keyword `timeout_seconds`. Custom transports still take `session_id`.

### Removed CDP APIs

- Remove calls to `emulation.set_virtual_keyboard_geometry_override()` and
  references to `EmulationCommand.SET_VIRTUAL_KEYBOARD_GEOMETRY_OVERRIDE` and
  `SetVirtualKeyboardGeometryOverrideParams`. If you still target a browser
  that supports the experimental command, you can send it directly with
  `await tab.execute("Emulation.setVirtualKeyboardGeometryOverride", params)`.
  Use the CDP spelling `keyboardRect` in the parameter dictionary.
- Remove references to
  `network.DeviceBoundSessionFetchResult.INVALID_PRE_PROVISIONED_KEY_INITIATOR_MISSING`.
  The updated protocol no longer defines this result.

## 0.5.x → 0.6.0

| Area | What to change |
| --- | --- |
| Domain packages | Use the client accessor's spelling in imports. For example, `cdpify.domains.indexeddb` becomes `cdpify.domains.indexed_db` and `cdpify.domains.layertree` becomes `cdpify.domains.layer_tree`. See [all domains](01-first-steps.md#all-domains) for the current spellings. |
| Generated names | Rename `network.set_blocked_ur_ls()` and `NetworkCommand.SET_BLOCKED_UR_LS` to `network.set_blocked_urls()` and `NetworkCommand.SET_BLOCKED_URLS`. Import `LifecycleEvent` from `cdpify.domains.page` in place of `LifecycleEventEvent`. |
| Binding sessions | Replace `client.session(session_id)` with `client.bind_session(session_id)` to bind an existing session ID locally. Use `await client.attach(target_id)` to create a session for a target ID. |
| Session lifetime | Catch `CDPSessionClosedError` for new commands or subscriptions on a detached session. It inherits from `CDPConnectionError`. After a reconnect, attach or bind a fresh session and reacquire any cached domain objects. |
| Timeout keywords | Rename library keywords `timeout`, `default_timeout`, `open_timeout` and `close_timeout` to `timeout_seconds`, `default_timeout_seconds`, `open_timeout_seconds` and `close_timeout_seconds`. Update custom `Transport.execute()` signatures as well. |
| Raw `execute()` | Change `client.execute(m, p, sid, t)` to `client.execute(m, p, session_id=sid, timeout_seconds=t)`. Change `session.execute(m, p, t)` to `session.execute(m, p, timeout_seconds=t)`. |

### Timeouts in detail

Generated methods accept only CDP parameters. A CDP parameter named `timeout`
keeps its protocol meaning and units, often milliseconds. Client-side deadlines
work like this:

```python
client = CdpClient(ws_url, default_timeout_seconds=30.0)   # default for every command

async with asyncio.timeout(2):                     # one call or a group of calls
    await client.page.navigate(url="https://example.com")

await client.execute("Page.reload", timeout_seconds=5)     # raw call, seconds
await client.execute("Page.reload", timeout_seconds=None)  # raw call, no deadline
```

### Bundled protocol changes

- Remove calls to `browser.add_privacy_sandbox_enrollment_override()` and
  imports of its generated command or parameter types. Chromium removed the
  underlying `Browser.addPrivacySandboxEnrollmentOverride` command.
- Remove references to `browser.PermissionType.TOP_LEVEL_STORAGE_ACCESS`,
  `dom.PseudoType.OVERSCROLL_BACKDROP`, and
  `page.PermissionsPolicyFeature.BROWSING_TOPICS` and `.INTEREST_COHORT`.
- In WebMCP, use the `tool_id` reported by the browser when constructing `Tool`
  and `RemovedTool` values. Supply exactly one of `tool_id` and `tool_name`
  to `web_mcp.invoke_tool()`. `tool_name` is deprecated and optional on that
  command, and `ToolInvokedEvent` may omit the name or ID. With strict decoding,
  older Chrome builds that omit the newly required `toolId` on a `Tool` or
  `RemovedTool` payload raise `CDPDecodeError`.

## 0.4.x → 0.5.0

| Area | What to change |
| --- | --- |
| Error imports | `cdpify.exceptions` is removed. Import from `cdpify.error` or from `cdpify` directly. |
| Optional `Any` fields | Use `UNSET` to omit a value. `None` now sends JSON `null`. Ordinary optional scalar fields still treat `None` as omitted. See [`UNSET` vs. `None`](04-timeouts-and-errors.md#unset-vs-none). |
| Missing required fields | Responses and events lacking required fields now raise `CDPDecodeError`. For the old tolerant behavior, decode manually with `decode_cdp(Model, payload, strict=False)`. |
| Command deadlines | Configure `default_timeout` on `CdpClient`; it now applies to every transport and covers sending as well as receiving. `WebSocketTransport` no longer accepts `default_timeout`. Use `asyncio.timeout()` for individual calls. |
| Bounded event buffers | Overflow now raises `CDPEventOverflowError` by default. Pass `overflow="drop_oldest"` to keep lossy buffering. Unbounded buffers (the default) are unaffected. |
| WebSocket compression | Off by default. Pass `compression="deflate"` to enable it. |

## 0.3.x → 0.4.0

0.4.0 renamed `Client` to `CdpClient` and `CDPSession` to `CdpSession`, made
named enums `StrEnum`s, switched type aliases to `type` statements, renamed
exceptions to `*Error` and changed `listen()` to take only the event class. The
[0.4.0 changelog](../CHANGELOG.md#040---2026-10-25) has before/after examples for
each change.
