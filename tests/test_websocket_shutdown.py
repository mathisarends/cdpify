import asyncio
import json
import re

import pytest
from websockets.asyncio.server import ServerConnection, serve
from websockets.exceptions import ConnectionClosed
from websockets.utils import accept_key

from cdpify import CdpConnection, CDPConnectionError
from cdpify.transports.websocket import WebSocketTransport


@pytest.mark.asyncio
async def test_disconnect_completes_close_handshake_while_events_arrive() -> None:
    event = json.dumps({"method": "Test.event", "params": {"text": "x" * 2000}})
    close_codes = []

    async def flood(socket: ServerConnection) -> None:
        try:
            while True:
                await socket.send(event)
        except ConnectionClosed:
            close_codes.append(socket.close_code)

    async with serve(flood, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        transport = WebSocketTransport(
            f"ws://127.0.0.1:{port}", close_timeout_seconds=30
        )
        async with asyncio.timeout(10):
            await transport.connect()
            stream = transport.events()
            first = await anext(stream)
            await transport.disconnect()
            buffered = [event async for event in stream]

    assert close_codes == [1000]
    assert {event.method for event in [first, *buffered]} == {"Test.event"}


@pytest.mark.asyncio
@pytest.mark.parametrize("keeps_sending", [False, True])
async def test_close_timeout_bounds_peer_that_ignores_close_frame(
    keeps_sending: bool,
) -> None:
    event = b'{"method":"A.b"}'
    close_frame_received = asyncio.Event()

    async def send_events(writer: asyncio.StreamWriter) -> None:
        while keeps_sending:
            writer.write(bytes([0x81, len(event)]) + event)
            await writer.drain()

    async def read_until_client_drops(reader: asyncio.StreamReader) -> None:
        if await reader.readexactly(1) == b"\x88":
            close_frame_received.set()
        await reader.read()

    async def ignore_close(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        request = await reader.readuntil(b"\r\n\r\n")
        key = request.split(b"Sec-WebSocket-Key: ")[1].split(b"\r\n")[0]
        writer.write(
            b"HTTP/1.1 101 Switching Protocols\r\n"
            b"Upgrade: websocket\r\nConnection: Upgrade\r\n"
            b"Sec-WebSocket-Accept: " + accept_key(key.decode()).encode() + b"\r\n\r\n"
        )
        try:
            await asyncio.gather(send_events(writer), read_until_client_drops(reader))
        except ConnectionError:
            pass
        finally:
            writer.close()

    async with await asyncio.start_server(ignore_close, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        transport = WebSocketTransport(
            f"ws://127.0.0.1:{port}", close_timeout_seconds=0.2
        )
        async with asyncio.timeout(5):
            await transport.connect()
            disconnecting = asyncio.create_task(transport.disconnect())
            await close_frame_received.wait()
            assert not disconnecting.done()
            await disconnecting

    assert not transport.is_connected


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("oversized_reply", "reason"),
    [(False, "received 1011 .* browser crashed"), (True, "sent 1009 ")],
)
async def test_waiting_commands_report_why_the_connection_closed(
    caplog: pytest.LogCaptureFixture, oversized_reply: bool, reason: str
) -> None:
    received = asyncio.Queue[ServerConnection]()

    async def receive_commands(socket: ServerConnection) -> None:
        async for _ in socket:
            received.put_nowait(socket)

    async with serve(receive_commands, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        client = CdpConnection(f"ws://127.0.0.1:{port}", max_frame_size=1000)
        async with asyncio.timeout(10):
            await client.connect()
            commands = [
                asyncio.create_task(endpoint.execute("Test.command"))
                for endpoint in (client, client, client.for_session("S1"))
            ]
            for _ in commands:
                socket = await received.get()
            with caplog.at_level("INFO", logger="cdpify"):
                if oversized_reply:
                    await socket.send("x" * 5000)
                else:
                    await socket.close(1011, "browser crashed")
                errors = await asyncio.gather(*commands, return_exceptions=True)

            await client.disconnect()
            await client.connect()
            command = asyncio.create_task(client.execute("Test.command"))
            await received.get()
            await client.disconnect()
            with pytest.raises(CDPConnectionError) as local_error:
                await command

    for error in errors:
        assert type(error) is CDPConnectionError
        assert re.search(f"Connection closed: {reason}", str(error))
        assert isinstance(error.__cause__, ConnectionClosed)
    assert len({id(error) for error in errors}) == len(commands)
    assert re.search(f"Connection closed: {reason}", caplog.text)
    assert str(local_error.value) == "Disconnected"
    assert local_error.value.__cause__ is None
