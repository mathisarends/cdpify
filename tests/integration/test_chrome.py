"""Run with pytest -m integration; CHROME_PATH can select the browser."""

import asyncio
import json
import os
import shutil
import subprocess
import time

import pytest
import pytest_asyncio

from cdpify import CdpClient, CdpConnection, CDPTimeoutError
from cdpify.domains.page import FrameNavigatedEvent, LoadEventFiredEvent
from cdpify.domains.runtime import CallArgument, ConsoleAPICalledEvent
from cdpify.domains.target import AttachedToTargetEvent
from cdpify.error import CDPSessionClosedError, CDPStreamClosedError
from cdpify.transports import websocket as websocket_module

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def browser_url(tmp_path_factory):
    candidates = [
        os.environ.get("CHROME_PATH"),
        shutil.which("google-chrome"),
        shutil.which("chromium"),
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    ]
    executable = next((p for p in candidates if p and os.path.isfile(p)), None)
    if executable is None:
        pytest.skip("Chrome not found; set CHROME_PATH")
    profile = tmp_path_factory.mktemp("cdpify-chrome")
    process = subprocess.Popen(
        [
            executable,
            "--headless=new",
            "--remote-debugging-port=0",
            "--user-data-dir=" + str(profile),
            "--no-first-run",
            "--no-default-browser-check",
            "--no-sandbox",
            "about:blank",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
    )
    try:
        port_file = profile / "DevToolsActivePort"
        deadline = time.monotonic() + 20
        while True:
            try:
                lines = port_file.read_text(encoding="utf-8").splitlines()
            except (FileNotFoundError, PermissionError):
                # Chrome can still hold the file open while publishing the port.
                lines = []
            if len(lines) >= 2:
                port, path = lines[:2]
                break
            if process.poll() is not None or time.monotonic() >= deadline:
                pytest.fail("Chrome did not expose its debugger endpoint")
            time.sleep(0.05)
        yield f"ws://127.0.0.1:{port}{path}"
    finally:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


@pytest_asyncio.fixture
async def connection(browser_url):
    async with CdpConnection(browser_url) as connected:
        yield connected


async def page(connection: CdpConnection) -> CdpClient:
    target = await connection.target.create_target(url="about:blank")
    return await connection.attach(target.target_id)


async def worker_of(connection: CdpConnection, tab: CdpClient) -> CdpClient:
    async with tab.listen(AttachedToTargetEvent) as attached:
        await tab.target.set_auto_attach(
            auto_attach=True, wait_for_debugger_on_start=False, flatten=True
        )
        await tab.runtime.evaluate(
            expression="new Worker(URL.createObjectURL(new Blob([''])))"
        )
        event = await attached.next(timeout_seconds=5)
    return connection.for_session(event.session_id)


@pytest.mark.asyncio
async def test_typed_null_and_undefined_remain_distinct(connection) -> None:
    tab = await page(connection)
    root = await tab.runtime.evaluate(expression="globalThis")
    for arguments, expected in [
        ([CallArgument(value=None)], "null"),
        ([CallArgument()], "undefined"),
    ]:
        result = await tab.runtime.call_function_on(
            function_declaration="function(v){return v === null ? 'null' : typeof v}",
            object_id=root.result.object_id,
            arguments=arguments,
            return_by_value=True,
        )
        assert result.result.value == expected


@pytest.mark.asyncio
@pytest.mark.parametrize("backend", ["json", "orjson"])
async def test_undefined_cannot_turn_into_zero_in_a_json_array(
    connection, monkeypatch, backend
) -> None:
    monkeypatch.setattr(
        websocket_module,
        "orjson",
        None if backend == "json" else pytest.importorskip("orjson"),
    )
    tab = await page(connection)
    root = await tab.runtime.evaluate(expression="globalThis")
    missing = await tab.runtime.evaluate(expression="undefined")
    with pytest.raises(TypeError, match="UNSET"):
        await tab.runtime.call_function_on(
            function_declaration="function(x) { globalThis.received = x }",
            object_id=root.result.object_id,
            arguments=[CallArgument(value=[missing.result.value])],
        )
    result = await tab.runtime.evaluate(expression="typeof globalThis.received")
    assert result.result.value == "undefined"


@pytest.mark.asyncio
async def test_event_subscription_is_active_before_navigation(connection) -> None:
    tab = await page(connection)
    await tab.page.enable()
    async with (
        tab.listen(LoadEventFiredEvent) as typed,
        connection.listen_all_raw("Page.loadEventFired") as raw,
    ):
        result = await tab.page.navigate(url="data:text/html,<title>cdpify</title>")
        assert result.frame_id
        assert (await typed.next(timeout_seconds=5)).timestamp > 0
        wire = await raw.next(timeout_seconds=5)
        assert wire.session_id == tab.session_id
        assert wire.params["timestamp"] > 0


@pytest.mark.asyncio
async def test_session_events_end_when_chrome_detaches_target(connection) -> None:
    tab = await page(connection)
    async with tab.listen_raw() as events:
        await connection.target.detach_from_target(session_id=tab.session_id)

        with pytest.raises(CDPStreamClosedError):
            while True:
                await events.next(timeout_seconds=2.0)

    with pytest.raises(CDPSessionClosedError):
        tab.listen_raw()
    with pytest.raises(CDPSessionClosedError):
        await tab.page.enable()
    assert connection.is_connected


@pytest.mark.asyncio
async def test_connection_stays_usable_after_outer_timeout(
    connection,
) -> None:
    tab = await page(connection)
    with pytest.raises(TimeoutError) as error:
        async with asyncio.timeout(0.05):
            await tab.runtime.evaluate(
                expression="new Promise(() => {})", await_promise=True
            )
    assert not isinstance(error.value, CDPTimeoutError)
    assert (
        await tab.runtime.evaluate(expression="2 + 2", return_by_value=True)
    ).result.value == 4


@pytest.mark.asyncio
@pytest.mark.parametrize("backend", ["json", "orjson"])
@pytest.mark.parametrize("compression", [None, "deflate"])
async def test_large_payload_backends_and_compression(
    browser_url, monkeypatch, backend, compression
) -> None:
    monkeypatch.setattr(
        websocket_module,
        "orjson",
        None if backend == "json" else pytest.importorskip("orjson"),
    )
    async with CdpConnection(browser_url, compression=compression) as client:
        tab = await page(client)
        value = "Grüße 🌍" * 20000
        result = await tab.runtime.evaluate(
            expression=json.dumps(value), return_by_value=True
        )
        assert result.result.value == value


@pytest.mark.asyncio
async def test_switching_tabs_preserves_command_routes(
    connection: CdpConnection,
) -> None:
    first = await page(connection)
    second = await page(connection)
    await first.runtime.evaluate(expression="document.title = 'first'")
    await second.runtime.evaluate(expression="document.title = 'second'")
    await second.page.bring_to_front()
    title = await first.runtime.evaluate(expression="document.title")
    assert title.result.value == "first"
    await first.page.bring_to_front()
    title = await second.execute("Runtime.evaluate", {"expression": "document.title"})
    assert title["result"]["value"] == "second"


@pytest.mark.asyncio
async def test_detach_releases_only_one_attachment(connection: CdpConnection) -> None:
    target = await connection.target.create_target(url="about:blank")
    first = await connection.attach(target.target_id)
    second = await connection.attach(target.target_id)
    assert first.session_id != second.session_id
    async with first.listen_raw() as events:
        await first.detach()
        with pytest.raises(CDPStreamClosedError):
            await events.next(timeout_seconds=2)
    with pytest.raises(CDPSessionClosedError):
        await first.page.enable()
    result = await second.runtime.evaluate(expression="2 + 2")
    assert result.result.value == 4


@pytest.mark.asyncio
async def test_detach_after_closing_the_tab_never_fails(
    connection: CdpConnection,
) -> None:
    # Whether Chrome still knows the session when the command arrives varies.
    for _ in range(20):
        tab = await page(connection)
        await tab.page.close()
        await tab.detach()
        assert tab.is_closed is True
        await tab.detach()


@pytest.mark.asyncio
async def test_command_in_flight_fails_when_its_tab_closes(
    connection: CdpConnection,
) -> None:
    tab = await page(connection)
    assert tab.target_id is not None
    pending = asyncio.create_task(
        tab.runtime.evaluate(expression="new Promise(() => {})", await_promise=True)
    )
    await tab.runtime.evaluate(expression="1")

    await connection.target.close_target(target_id=tab.target_id)

    with pytest.raises(CDPSessionClosedError) as error:
        await asyncio.wait_for(pending, timeout=5)
    assert error.value.session_id == tab.session_id
    await asyncio.wait_for(tab.wait_closed(), timeout=5)
    assert tab.is_closed is True


@pytest.mark.asyncio
async def test_auto_attached_worker_detaches_through_its_parent(
    connection: CdpConnection,
) -> None:
    tab = await page(connection)
    worker = await worker_of(connection, tab)
    assert worker.parent is tab
    assert worker.target_id not in (None, tab.target_id)
    assert (await worker.runtime.evaluate(expression="1 + 1")).result.value == 2

    await worker.detach()

    assert worker.is_closed is True
    assert (await tab.runtime.evaluate(expression="2 + 2")).result.value == 4


@pytest.mark.asyncio
async def test_worker_console_event_keeps_its_origin_after_detach(connection) -> None:
    tab = await page(connection)
    worker = await worker_of(connection, tab)
    await worker.runtime.enable()
    async with connection.listen_all(ConsoleAPICalledEvent) as messages:
        await worker.runtime.evaluate(expression="console.log('worker')")
        await worker.detach()
        received = await messages.next(timeout_seconds=5)

    assert received.value.args[0].value == "worker"
    assert received.session_id == worker.session_id
    assert received.client.is_closed
    assert received.client.target_id == worker.target_id
    assert received.client.parent is tab


@pytest.mark.asyncio
async def test_worker_session_ends_when_its_parent_detaches(
    connection: CdpConnection,
) -> None:
    tab = await page(connection)
    worker = await worker_of(connection, tab)

    await tab.detach()

    assert worker.is_closed is True
    with pytest.raises(CDPSessionClosedError):
        await worker.runtime.evaluate(expression="1")


@pytest.mark.asyncio
async def test_event_types_share_a_stream_and_carry_their_client(
    connection: CdpConnection,
) -> None:
    tab = await page(connection)
    await tab.page.enable()
    async with (
        tab.listen(LoadEventFiredEvent, FrameNavigatedEvent) as ordered,
        connection.listen_all(LoadEventFiredEvent) as everywhere,
    ):
        await tab.page.navigate(url="data:text/html,<title>cdpify</title>")
        navigated = await ordered.next(timeout_seconds=5)
        loaded = await ordered.next(timeout_seconds=5)
        received = await everywhere.next(timeout_seconds=5)

    assert isinstance(navigated, FrameNavigatedEvent)
    assert isinstance(loaded, LoadEventFiredEvent)
    assert received.client is tab
    assert received.session_id == tab.session_id
