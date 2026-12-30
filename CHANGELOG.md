# Changelog

All notable changes to this project are documented here.

## [0.11.0] - 2026-12-30

### Breaking changes

- `cdpify.shared` is now `cdpify.protocol`. Update imports such as
  `cdpify.shared.decorators.deprecated` to `cdpify.protocol.decorators.deprecated`.
  The generated domains import from the new package.
- cdpify raises its own errors instead of builtin exceptions. Each new class
  derives from `CdpError` and from the builtin it replaces, except
  `CdpMissingExtraError`:

  | Raised for | Old error | New error |
  | --- | --- | --- |
  | Invalid arguments, such as `url` and `transport` together | `TypeError`, `ValueError` | `CdpArgumentError` |
  | `UNSET` or an unsupported value in command parameters | `TypeError` | `CdpEncodeError` |
  | The default transport without `cdpify[websocket]` | `RuntimeError` | `CdpMissingExtraError` (an `ImportError`) |
  | `WebSocketTransport.events()` while an event handler is set | `RuntimeError` | `CdpEventConsumerError` |

  Replace `except RuntimeError` for a missing extra with
  `except CdpMissingExtraError` or `except ImportError`.
- The generator raises `cdpify.generator.errors.GenerationError` instead of
  `RuntimeError` when Ruff is missing or fails, and instead of `ValueError`
  for duplicate names.
- The bundled protocol removes `UserReidentificationIssueDetails`,
  `UserReidentificationIssueType`,
  `InspectorIssueCode.USER_REIDENTIFICATION_ISSUE` and
  `InspectorIssueDetails.user_reidentification_issue_details` from `audits`.
  It also replaces `PermissionsPolicyFeature.TOOLS` in `page` with
  `TOOL_COMPOSITION`.

### Added

- Update the generated client to protocol revision r1783413. The new APIs are
  newer than Chrome 159, which rejects most of them:
  - `dom.get_visible_content_quads()` returns the visible part of an element
    and its visible fraction.
  - `accessibility.get_partial_ax_tree()` accepts `ax_node_id` and `frame_id`.
  - `page.create_isolated_world(sandbox_world=True)` creates a world without
    `window` or network access. Chrome 159 ignores the option and creates a
    regular isolated world.
  - `page.start_screen_recording()` accepts `format="webm"`.
  - `system_info.get_supported_scrollbar_types()` and the `built_in_ai` domain
    are new.

### Fixes

- The generator ignores Ruff settings around the output directory. A
  `ruff.toml` in a parent directory could change the generated code or make
  `python -m cdpify.generator` fail.
- Unexpected errors while closing the WebSocket are logged as errors with a
  traceback. They used to appear only at debug level.

### Development

- Smelt is now 0.40.0. The shared Smelt Policy in `.smelt/base.yml` replaces the
  house policy. Ruff is a direct development dependency with its rules in
  `.smelt/ruff.toml`, and CI and the hooks run it separately from
  `uv run smelt check`. Three ignores for Smelt bugs are gone. New rules guard
  against:
  - duplicate enums and repeated `Annotated` parameter types
  - mutually exclusive flags
  - mutable fields on frozen models
  - imports between test modules
  - methods that should return `Self`
  - `contextlib.suppress(Exception)`
  - parameters that accept `None` only to replace it with an empty collection
  - classes and helpers nested in a function that use nothing from it

## [0.10.0] - 2026-12-20

### Breaking changes

- Error classes and `RawCDPEvent` are spelled with `Cdp`, like `CdpClient` and
  `CdpConnection` ([#78](https://github.com/mathisarends/cdpify/pull/78)).
  Update imports, type annotations and `except` clauses to use the new names.

  | Old name | New name |
  | --- | --- |
  | `CDPError` | `CdpError` |
  | `CDPConnectionError` | `CdpConnectionError` |
  | `CDPSessionClosedError` | `CdpSessionClosedError` |
  | `CDPCommandError` | `CdpCommandError` |
  | `CDPTimeoutError` | `CdpTimeoutError` |
  | `CDPStreamClosedError` | `CdpStreamClosedError` |
  | `CDPEventOverflowError` | `CdpEventOverflowError` |
  | `CDPDecodeError` | `CdpDecodeError` |
  | `cdpify.events.RawCDPEvent` | `cdpify.events.RawCdpEvent` |
  | `CDPException` | `CdpError` |
  | `CDPConnectionException` | `CdpConnectionError` |
  | `CDPCommandException` | `CdpCommandError` |
  | `CDPTimeoutException` | `CdpTimeoutError` |

  The old names and the `cdpify.deprecated_exception()` helper have been removed.

- `python -m cdpify.generator` no longer accepts `--domain` and always
  generates every domain ([#77](https://github.com/mathisarends/cdpify/pull/77)).
  Remove `--domain` and its value from generation scripts. You can still use
  `--output-dir` to write the full client elsewhere. The client imports each
  domain on first access.

## [0.9.0] - 2026-12-15

Upgrading from 0.8.0? See the
[migration guide](https://github.com/mathisarends/cdpify/blob/v0.9.0/docs/migration.md#080--090).

### Breaking changes

- `TransportEvent.params` and `RawCDPEvent.params` now expose a read-only
  `Mapping[str, Any]`. Use `dict(event.params)` for JSON serialization or
  top-level edits and `deepcopy(dict(event.params))` to edit nested values
  ([#68](https://github.com/mathisarends/cdpify/pull/68)).
- `UNSET` is falsy. A check such as `if result.result.value:` used to pass
  when a script returned `undefined`. Code that relied on `UNSET` being truthy,
  for example `value or default`, now gets the default
  ([#64](https://github.com/mathisarends/cdpify/pull/64)).

### Fixed

- `await client.detach()` does nothing if the session has already ended, for
  example because its tab was closed. Depending on when Chrome's notification
  arrived, it used to succeed, raise `CDPCommandError` or raise
  `CDPSessionClosedError` ([#65](https://github.com/mathisarends/cdpify/pull/65)).
- Connecting to `localhost` on Windows no longer takes two seconds. Windows
  tries `::1` first, while Chrome listens on `127.0.0.1` only. cdpify now tries
  the next address after 250 ms with asyncio's own event loops
  ([#63](https://github.com/mathisarends/cdpify/pull/63)).

### Performance

- Events that no subscription matches are dropped without allocating a raw
  event and decode cache. With an enabled domain whose events nobody reads,
  local processing per event is about 15 to 25 percent faster
  ([#69](https://github.com/mathisarends/cdpify/pull/69)).

## [0.8.0] - 2026-12-13

Upgrading from 0.7.0? See the
[migration guide](https://github.com/mathisarends/cdpify/blob/v0.9.0/docs/migration.md#070--080).

### Breaking changes

- `ReceivedEvent` has a required `client` field and is exported from
  `cdpify` only. `cdpify.events` no longer exports it.
- `listen()` and `listen_all()` take their event classes positionally. The
  `event_type=` keyword has been removed.
- A command that is waiting for its reply when its session detaches or its
  target closes raises `CDPSessionClosedError` immediately. It used to raise
  `CDPTimeoutError` after the command deadline, 30 seconds by default.
- `connection.for_session(session_id)` returns the same `CdpClient` for as
  long as the session is open, which is also the client `attach()` returned.
- Sessions attached through another session are closed locally when that
  parent session ends. Chrome ends them without a notification.
- Command parameters are encoded the same way with and without `orjson`.
  Strings with lone UTF-16 surrogates are sent unchanged, NaN and infinity
  raise `ValueError`, and dataclasses in raw `execute()` parameters raise
  `TypeError`.

  With `orjson`, NaN used to become `null` and dataclasses were
  sent with their Python field names. Convert generated models with
  `encode_cdp()` ([#44](https://github.com/mathisarends/cdpify/issues/44)).

### Added

- Command parameters can contain `Enum`, `UUID`, `datetime`, `date` and `time`
  values without `orjson` too. They used to raise `TypeError` there.
- All cdpify errors can be copied and pickled with their fields and notes. A
  `CDPCommandError` raised in a `ProcessPoolExecutor` used to break the pool
  ([#48](https://github.com/mathisarends/cdpify/issues/48)).
- `listen(A, B, ...)` and `listen_all(A, B, ...)` deliver several event types
  through one subscription in the order Chrome sent them, typed as their
  union.
- `ReceivedEvent.client` is the client of the session an event arrived on, or
  the connection for a root event.
- `CdpClient.target_id` and `CdpClient.parent`, recorded from
  `Target.attachedToTarget` for explicit and automatic attachments.
- `CdpClient.is_closed` and `await CdpClient.wait_closed()`.

### Security

- Connections to `localhost`, `*.localhost` and loopback addresses no longer go
  through the proxy from `HTTP_PROXY`, `HTTPS_PROXY` or the system settings.
  Other hosts still use it ([#43](https://github.com/mathisarends/cdpify/issues/43)).
- Connection logs and errors name only the scheme, host and port of the
  WebSocket URL. They used to contain the full URL, including any API key
  ([#45](https://github.com/mathisarends/cdpify/issues/45)).

### Fixed

- A `CdpConnection` can be used again after a custom transport fails in
  `disconnect()`. `connect()` no longer raises the old error. If the transport
  is still connected, calling `disconnect()` again reaches it
  ([#47](https://github.com/mathisarends/cdpify/issues/47)).
- `await client.detach()` works for nested sessions, such as auto-attached
  workers and out-of-process frames. It used to send the command on the root
  connection, where Chrome rejects it with `No session with given id`.
- `disconnect()` no longer waits for the whole `close_timeout_seconds`,
  10 seconds by default, when events are still arriving
  ([#42](https://github.com/mathisarends/cdpify/issues/42)).
- Commands that are waiting when the peer closes the connection or a message
  exceeds `max_frame_size` raise a `CDPConnectionError` with the close code and
  reason instead of `Disconnected`. Its `__cause__` is the error from
  `websockets`, and every command raises its own instance
  ([#46](https://github.com/mathisarends/cdpify/issues/46)).
- With `orjson`, an `UNSET` inside a list or dictionary no longer reaches
  Chrome as `0`. It raises `TypeError` with both JSON backends. `UNSET` is
  still valid for omitting a whole field
  ([#59](https://github.com/mathisarends/cdpify/pull/59)).
- `WebSocketTransport.events()` can be read before `connect()`. The reader
  receives the first connection's events and ends if connecting fails. It used
  to wait forever. Each iterator stays on the connection that was current when
  `events()` was called, so call it again after a reconnect
  ([#58](https://github.com/mathisarends/cdpify/pull/58)).

## [0.7.0] - 2026-12-12

Upgrading from 0.6.x? See the [migration guide](https://github.com/mathisarends/cdpify/blob/v0.9.0/docs/migration.md#06x--070)
for examples.

### Breaking changes

- Open a WebSocket or custom transport with `CdpConnection(...)`. It owns
  connection lifecycle, root commands, `attach()`, `for_session()`,
  `listen_all()` and `listen_all_raw()`.
- `CdpClient` now represents a single target session and replaces `CdpSession`.
  Its read-only `session_id` is always a string. The `cdpify.session` module
  and `cdpify.events.EventSource` have been removed.
- Replace `bind_session(sid)` with `connection.for_session(sid)`. Raw commands
  use the same route as generated commands. Replace
  `client.execute(method, params, session_id=sid)` with
  `connection.for_session(sid).execute(method, params)`. Transport signatures
  and `*_seconds` options are unchanged.
- Generated domain properties are read-only and cached per instance.
  `DomainAccessors` subclasses must pass their executor to `super().__init__`.
  The `CommandExecutor` protocol describes the two keywords used by generated
  methods, `method` and `params`.
- The bundled CDP update removes the experimental
  `Emulation.setVirtualKeyboardGeometryOverride` command and the
  `DeviceBoundSessionFetchResult.INVALID_PRE_PROVISIONED_KEY_INITIATOR_MISSING`
  enum member.

### Added

- `await client.detach()` releases one session and ends its subscriptions.
  The target, other sessions and the connection stay open.
- Update the generated client to protocol revision r1770789, including
  `page.handle_file_chooser()`, `target.load_target()`, `tracing.clone()`
  and `tracing.flush()`.
- Officially support Python 3.15 and run the test suite on it with both JSON
  backends on Ubuntu, Windows and macOS.

## [0.6.1] - 2026-12-03

This version was tagged but never published to PyPI. Its Python 3.15 support
ships in 0.7.0.

## [0.6.0] - 2026-11-21

See the [migration guide](https://github.com/mathisarends/cdpify/blob/v0.9.0/docs/migration.md#05x--060) before upgrading from 0.5.x.

### Breaking changes

- Rename library timeout keywords to `timeout_seconds` on raw command execution
  and event reads and subscriptions, `default_timeout_seconds` for the client
  command budget, and `open_timeout_seconds` and `close_timeout_seconds` for
  WebSocket connections. Update custom `Transport.execute()` implementations
  to accept `timeout_seconds`. Generated CDP parameters keep their protocol
  names and units. For example, `Runtime.evaluate(timeout=...)` uses milliseconds.
- `CdpClient.execute()` and `CdpSession.execute()` take only `method` and
  `params` positionally. Pass `session_id=` and `timeout_seconds=` by keyword.
- Replace `client.session(session_id)` with `client.bind_session(session_id)`
  to bind an existing session ID. If you have a target ID, use
  `await client.attach(target_id)` to attach in flat mode and get a `CdpSession`.
- New commands and subscriptions on a detached session raise
  `CDPSessionClosedError`, a subclass of `CDPConnectionError`. After reconnecting,
  acquire a fresh session and use its domain objects.
- Generated multiword domain packages match their Python accessors, for example
  `cdpify.domains.indexed_db`. Rename `network.set_blocked_ur_ls()` to
  `network.set_blocked_urls()` and `NetworkCommand.SET_BLOCKED_UR_LS` to
  `SET_BLOCKED_URLS`. Import `LifecycleEvent` in place of `LifecycleEventEvent`.
  The CDP wire names are unchanged by these Python renames.
- The bundled protocol removes `Browser.addPrivacySandboxEnrollmentOverride`
  and its generated method and models, plus four enum members listed in the
  [migration guide](https://github.com/mathisarends/cdpify/blob/v0.9.0/docs/migration.md#bundled-protocol-changes).
- The bundled WebMCP spec requires `tool_id` on `Tool` and `RemovedTool`.
  `ToolInvokedEvent.tool_name` is now optional. Prefer `tool_id` to the
  deprecated `tool_name` when invoking a tool.

### Added

- `CdpClient.attach(target_id)` attaches to a target in flat mode and returns
  the bound session in one call.
- Bundled Chromium CDP revision
  [r1751165](https://github.com/ChromeDevTools/devtools-protocol/commit/62afb853b4629b6059542166e4eeb2975ce52f58)
  adds `bluetooth_emulation.simulate_gatt_mtu_change()` and
  `debugger.get_scope_chain()`. It also adds `check_for_repost` to `page.reload()`,
  `capture_area` to `page.start_screen_recording()`, and `Tool.output_schema`
  to WebMCP.
- Added a step-by-step documentation guide, runnable recipes and a migration
  guide. The source distribution includes the guides.

### Fixed

- Incoming WebSocket JSON containing an escaped lone UTF-16 surrogate now
  decodes with the standard-library fallback when `orjson` rejects it.
- Concurrent `connect()` calls no longer leak sockets. A second connection
  attempt after a successful handshake raises `CDPConnectionError`.
- Subscriptions scoped to a detached session drain buffered events and then
  close. Root and all-session subscriptions continue receiving events.
- `events.next(timeout_seconds=0)` returns an already buffered event without
  waiting. `.closed` becomes true as soon as a finished subscription drains.
- `typing.get_type_hints()` resolves cross-domain annotations on generated
  command methods at runtime.

### Development

- The generator validates generated names for collisions. CI checks architecture
  and maintainability with Smelt alongside the existing release checks.

## [0.5.0] - 2026-11-07

See the [migration guide](https://github.com/mathisarends/cdpify/blob/v0.9.0/docs/migration.md#04x--050) before upgrading.

### Breaking changes

- Renamed the error module from `cdpify.exceptions` to `cdpify.error`.
  Update imports such as `from cdpify.exceptions import CDPCommandError` to
  `from cdpify.error import CDPCommandError`. The old module is removed;
  error classes remain available from the root package (`from cdpify import
  CDPCommandError`) with the same behavior and inheritance.
- Optional `any` fields now default to `UNSET`, distinguishing omission from
  JSON `null`. For example, `CallArgument()` omits `value`, while
  `CallArgument(value=None)` sends `{"value": null}`. Ordinary optional scalar
  fields still use `None` to mean omitted. `UNSET` and `UnsetType` are public.
- `decode_cdp` now raises `CDPDecodeError` for missing required fields, including
  nested models. Unknown fields and future enum values remain supported. Use
  `decode_cdp(Model, payload, strict=False)` for the previous tolerant behavior
  that logs a warning and fills missing required fields with `None`.
- Command timeouts now cover sending and receiving. The
  `CdpClient(default_timeout=...)` setting is enforced for every transport and
  inherited by session views. Omit the raw `execute(timeout=...)` argument to
  inherit the default; pass `None` to disable it. Set `default_timeout=None` to
  disable the client default entirely.
- `WebSocketTransport` no longer accepts `default_timeout`; configure it on
  `CdpClient` instead. Standalone transport calls have no deadline unless
  `execute(timeout=seconds)` is specified. Generated methods retain only CDP's
  own parameters; use `asyncio.timeout(seconds)` for an individual caller budget.
- WebSocket compression is disabled by default for lower local latency. Pass
  `compression="deflate"` to `CdpClient` or `WebSocketTransport` to opt into
  compression when bandwidth matters more.
- Bounded event buffers now default to `overflow="error"`: overflow terminates
  only the affected stream and raises `CDPEventOverflowError` on its next read.
  Pass `overflow="drop_oldest"` on the client, transport or subscription to keep
  the old lossy behavior. The default queue size remains unlimited (`0`).

### Added

- Generated method docstrings include parameter descriptions, units and defaults
  from the spec. Model fields retain their attribute documentation. Experimental
  and deprecated markers are preserved on types, events and fields as well as
  commands.
- `listen_raw(method=None)` on clients and sessions, and `listen_all_raw()` on
  clients, return `TransportEvent` values with wire names, parameter dictionaries
  and session IDs. None matches every method in the selected scope.
- Per-subscription overflow overrides and structured `CDPEventOverflowError`
  details (`max_queue_size`, `dropped_events`). Overflow never blocks responses
  or other subscriptions; failed listeners unregister immediately.
- `compression`, `open_timeout` and `close_timeout` options for URL-based clients
  and the standalone WebSocket transport. Connection timeouts are in seconds.
- Reproducible codec, dispatch and optional Chrome round-trip benchmarks in
  `benchmarks/runtime.py`; offline regeneration and generated-code drift checks
  in `scripts/check_generated.py`.
- CI checks the library and public API with Pyright and runs isolated headless
  Chrome tests. Run those locally with `pytest -m integration` and optionally
  `CHROME_PATH`; they are excluded from the default unit-test run.

### Performance

- Generated command methods build wire dictionaries directly, avoiding an
  intermediate Params dataclass and reflective field traversal. Public Params
  models and keyword-only command signatures are retained. Nested models still
  serialize through the shared codec.
- The orjson transport sends UTF-8 bytes directly as text frames and receives
  bytes without first decoding to a Python string. This removes redundant
  UTF-8 conversions while preserving the CDP wire format.

## [0.4.0] - 2026-10-25

### Breaking changes

- Named protocol enums are now `StrEnum` subclasses instead of `Literal`
  aliases. Use constants such as `ResourceType.FETCH` and
  `CookieOperation.SET_COOKIE` in typed code. `decode_cdp` returns enum members,
  including in nested models and collections.

  Unknown strings from newer CDP
  versions remain instances of the corresponding enum with their original
  `.value`; they are not added to its declared members. Inline enums remain
  `Literal` annotations.
- Matching event listeners now share one decoded model per incoming event and
  event class, including `listen_all()`'s `ReceivedEvent.value`. Mutations are
  visible to other listeners. Treat event data as read-only or make a
  `copy.deepcopy(event)` before changing it privately.
- All generated type aliases use `type` statements, including primitives and
  arrays, e.g. `type FrameId = str` and `type Quad = list[float]`. Use them in
  annotations; pass plain values such as `frame_id: FrameId = "F1"` instead of
  calling `FrameId("F1")`. For runtime checks use `isinstance(value, str)` rather
  than `isinstance(value, FrameId)`.
- `Client` and `CDPSession` are renamed to `CdpClient` and `CdpSession`.
  Update imports to `from cdpify import CdpClient, CdpSession` and calls to
  `CdpClient(...)`. `client.session(...)` now returns `CdpSession`.
- Exceptions follow Python naming: `CDPException` → `CDPError`,
  `CDPConnectionException` → `CDPConnectionError`, `CDPCommandException` →
  `CDPCommandError`, `CDPTimeoutException` → `CDPTimeoutError`. The old names
  still work but emit a `DeprecationWarning` and will be removed in a future
  release.
- `CDPCommandError` takes `(method, code, message, data=None)` instead of the
  raw error dict. Use `CDPCommandError.from_response(method, error)` to build
  one from a CDP error payload. The message now names the failed method, e.g.
  `Page.navigate failed with CDP error -32000: Cannot navigate to invalid URL`.
- `listen()`, `listen_all()` and `CdpSession.listen()` are now regular methods
  that return an `EventSubscription` instead of async generators. `async for`
  and `aclose()` keep working. Code that relied on the generator type itself
  (e.g. `inspect.isasyncgen`) or on `asend()`/`athrow()` must be updated.
- `listen()`, `listen_all()` and `CdpSession.listen()` take the event class
  instead of an event name plus class, and `timeout` is keyword-only:

  ```python
  # Before
  client.listen(NetworkEvent.REQUEST_WILL_BE_SENT, RequestWillBeSentEvent)
  client.listen(
      event_name=NetworkEvent.REQUEST_WILL_BE_SENT,
      event_type=RequestWillBeSentEvent,
  )

  # After
  client.listen(RequestWillBeSentEvent)
  ```

  The CDP name comes from the new `__cdp_event__` class variable on generated
  event classes. For custom dataclasses pass `event_name="Domain.event"`.
- Calling a deprecated CDP command emits a `DeprecationWarning` instead of
  logging a warning on every call. Python's default filters show it once per
  call site; use `warnings.filterwarnings` or `-W` to change that.

  The decorator is now `warnings.deprecated` (PEP 702) on Python 3.13+, so IDEs and
  type checkers mark deprecated commands. `cdpify.shared.decorators.deprecated`
  requires a message: `@deprecated("...")` instead of `@deprecated()`.

### Added

- Optional `max_queue_size` on `CdpClient`, `WebSocketTransport`, `listen()`,
  `listen_all()`, and `CdpSession.listen()`. Zero keeps unlimited buffering;
  bounded queues drop their oldest event instead of blocking command responses.
  Subscriptions inherit the client limit unless overridden. Both subscriptions
  and the standalone WebSocket transport expose `dropped_events` counters.
- `cdpify[orjson]` enables optional `orjson` encoding and decoding in the WebSocket
  transport, with automatic fallback to `json` and outgoing text frames.
- Optional `CallbackTransport` protocol in `cdpify.transport` for direct event
  delivery without a transport queue. Existing `Transport` implementations work
  through their event iterator.
- `EventSubscription` registers its handler as soon as `listen()` is called, so
  events emitted before the first read are no longer lost. It supports
  `async with` for deterministic cleanup and `await events.next(timeout=...)`
  for waiting on a single event. `next()` raises `CDPStreamClosedError` once
  the stream has ended.
- Generated event classes expose their CDP method name as `__cdp_event__`,
  e.g. `LoadEventFiredEvent.__cdp_event__ == "Page.loadEventFired"`.
- `FindInPage` domain (`client.find_in_page`) from the latest CDP spec.

### Changed

- Generated `__cdp_event__` class variables refer to the domain's event enum,
  e.g. `LoadingFailedEvent.__cdp_event__ is NetworkEvent.LOADING_FAILED`.
- The root client and session views share the implementation of `listen()`.
- CI runs tests on Ubuntu, Windows, and macOS with Python 3.12, 3.13, and 3.14,
  including both JSON backends.
- `CDPTimeoutError` also inherits from the built-in `TimeoutError`, so
  `except TimeoutError` catches command timeouts.
- Docstrings of generated type aliases follow the alias, so IDEs and Sphinx
  show them on hover.
- Generated fields only carry `metadata={"cdp_name": ...}` when the CDP name
  differs from the Python name. Code that reads `field.metadata["cdp_name"]`
  directly should fall back to `field.name`.

### Fixed

- Distributions include the `py.typed` marker so type checkers recognize the
  installed package's inline annotations.
- A connection closing while a command is being sent now raises
  `CDPConnectionError` and does not leave an unobserved response-future exception.
  Commands submitted after shutdown starts are rejected immediately.
- Concurrent disconnects and browser-initiated closure now wait for the same
  cleanup. Cancelling a disconnect waiter no longer interrupts socket cleanup
  or masks cancellation with an error when detaching the event callback.
- Bounded event streams close even when their buffers are full, preserving
  buffered events on disconnect. Explicit subscription closure releases pending
  events immediately. Subscriptions from an earlier connection stay closed
  after reconnecting.
- `decode_cdp` now decodes nested models behind `type X = ...` aliases instead
  of leaving them as plain dicts.
- `decode_cdp` logs a warning when a field annotation cannot be resolved,
  instead of silently leaving nested values as plain dicts.
- A malformed message from the browser no longer closes the WebSocket
  connection. The message is logged and skipped.
- Events sent with `"params": null` are delivered with empty params instead of
  being dropped as malformed.
- Event listeners (`listen()`, `listen_all()`, `CdpSession.listen()`) now end
  when the transport event stream ends or the client disconnects. Previously
  they waited forever unless a `timeout` was set. Events that were already
  received are still delivered before the stream ends.
- Array type aliases keep their element type instead of `list[Any]`, e.g.
  `DOM.Quad = list[float]` and `Target.TargetFilter = list[FilterEntry]`.
  Fields typed as `TargetFilter` now decode to `FilterEntry` objects instead
  of plain dicts.
- Generated fields and parameters whose CDP name is a Python keyword get a
  trailing underscore (`or` → `or_`), so the generated code is valid again.

### Performance

- The default WebSocket transport delivers events directly to the router,
  removing the intermediate queue and client event-loop task.
- Event models are decoded lazily once per incoming event and target class,
  then reused by matching listeners. Unread events are not decoded; caches are
  released together with the buffered event instead of being retained globally.
- `decode_cdp` builds a converter per field once per model instead of
  inspecting type annotations for every value. Decoding typical Network
  events is 4–7× faster (`ResponseReceivedEvent`: 56 µs → 7 µs).
- `import cdpify` loads CDP domains lazily on first access. Import time drops
  from ~790 ms to ~85 ms.
