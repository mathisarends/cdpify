import asyncio
import base64
import logging
from pathlib import Path

from _chrome import get_ws_url

from cdpify import CdpConnection
from cdpify.domains.page import ScreencastFrameEvent

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
)


async def _main():
    output_dir = Path("screencast_frames")
    output_dir.mkdir(exist_ok=True)

    ws_url = get_ws_url(start_url="https://example.com")
    print(f"Connecting to: {ws_url}\n")

    async with CdpConnection(ws_url) as connection:
        await connection.page.enable()

        print("🎬 Starting screencast...")
        await connection.page.start_screencast(
            format="jpeg",
            quality=80,
            max_width=1280,
            max_height=720,
            every_nth_frame=1,
        )

        print("🎥 Recording screencast... Press Ctrl+C to stop\n")

        frame_count = 0
        try:
            async for event in connection.listen(ScreencastFrameEvent):
                frame_count += 1
                print(f"🎬 Frame {frame_count} received!")

                await connection.page.screencast_frame_ack(session_id=event.session_id)

                await _save_frame(event.data, frame_count, output_dir)
        except asyncio.CancelledError:
            # Ctrl+C cancels the _main task; KeyboardInterrupt only reaches
            # the caller of asyncio.run().
            print("\n⏹️  Stopping...")
            raise
        finally:
            print("🛑 Stopping screencast...")
            await connection.page.stop_screencast()
            print(f"📹 Recorded {frame_count} frames to {output_dir.absolute()}")


async def _save_frame(frame_data: str, frame_number: int, output_dir: Path) -> None:
    image_bytes = base64.b64decode(frame_data)
    output_path = output_dir / f"frame_{frame_number:04d}.jpg"
    output_path.write_bytes(image_bytes)
    print(f"✓ Saved frame {frame_number}")


if __name__ == "__main__":
    try:
        asyncio.run(_main())
    except KeyboardInterrupt:
        print("\n✅ Done!")
