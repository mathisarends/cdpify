import asyncio
import logging

from _chrome import get_ws_url

from cdpify import CdpConnection
from cdpify.domains.network import (
    LoadingFailedEvent,
    LoadingFinishedEvent,
    RequestWillBeSentEvent,
    ResponseReceivedEvent,
)

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
)


async def _main() -> None:
    ws_url = get_ws_url()
    print(f"Connecting to: {ws_url}\n")

    async with CdpConnection(ws_url) as connection:
        await connection.network.enable()

        print("🌐 Network monitoring started...")
        print("Press Ctrl+C to stop\n")

        tasks = [
            asyncio.create_task(_monitor_requests(connection)),
            asyncio.create_task(_monitor_responses(connection)),
            asyncio.create_task(_monitor_loading_finished(connection)),
            asyncio.create_task(_monitor_loading_failed(connection)),
        ]

        try:
            await asyncio.gather(*tasks)
        except asyncio.CancelledError:
            # Ctrl+C cancels the _main task; KeyboardInterrupt only reaches
            # the caller of asyncio.run().
            print("\n⏹️  Stopping...")
            raise
        finally:
            for task in tasks:
                task.cancel()
            print("✅ Network monitoring stopped")


async def _monitor_requests(connection: CdpConnection) -> None:
    async for event in connection.listen(RequestWillBeSentEvent):
        url = event.request.url
        method = event.request.method
        print(f"📤 Request: {method} {url}")


async def _monitor_responses(connection: CdpConnection) -> None:
    async for event in connection.listen(ResponseReceivedEvent):
        url = event.response.url
        status = event.response.status
        mime_type = event.response.mime_type
        print(f"📥 Response: {status} {url} ({mime_type})")


async def _monitor_loading_finished(connection: CdpConnection) -> None:
    async for event in connection.listen(LoadingFinishedEvent):
        request_id = event.request_id
        print(f"✓ Loading finished: {request_id}")


async def _monitor_loading_failed(connection: CdpConnection) -> None:
    async for event in connection.listen(LoadingFailedEvent):
        request_id = event.request_id
        error_text = event.error_text
        print(f"✗ Loading failed: {request_id} - {error_text}")


if __name__ == "__main__":
    try:
        asyncio.run(_main())
    except KeyboardInterrupt:
        print("\n✅ Done!")
