import asyncio

from _chrome import get_ws_url

from cdpify import CdpConnection


async def _main():
    print("=== Test 1: Basic Navigation ===")

    ws_url = get_ws_url()
    print(f"Connecting to: {ws_url}")

    async with CdpConnection(ws_url) as connection:
        result = await connection.page.navigate(url="https://example.com")

        print(f"Navigation Result: {result}")


if __name__ == "__main__":
    asyncio.run(_main())
