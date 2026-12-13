"""Optional standalone PostgreSQL grading and deadline worker."""
import asyncio
import signal

from . import store
from .main import start_assessment_workers


async def main():
    if not store.DATABASE_URL:
        raise RuntimeError("External grading requires the API's PostgreSQL database.")
    stopping = asyncio.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        asyncio.get_running_loop().add_signal_handler(sig, stopping.set)
    # API initialization owns schema migration. Start workers after API readiness.
    store.open_pool()
    tasks = start_assessment_workers()
    try:
        await stopping.wait()
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        store.close_pool()


if __name__ == "__main__":
    asyncio.run(main())
