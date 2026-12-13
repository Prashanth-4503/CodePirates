"""Bound expensive calls without occupying Starlette's shared request workers."""
import asyncio
import os
from concurrent.futures import ThreadPoolExecutor
from threading import BoundedSemaphore

from fastapi import HTTPException


def setting(name, default, ceiling):
    return min(ceiling, max(1, int(os.getenv(name, str(default)))))


class Lane:
    def __init__(self, name, workers, capacity, max_wait):
        self.executor = ThreadPoolExecutor(max_workers=workers, thread_name_prefix=name)
        self.admission = BoundedSemaphore(capacity)
        self.max_wait = max_wait

    async def call(self, func, *args):
        def busy():
            return HTTPException(503, "Service is busy. Your request has not started. Retry shortly.",
                                 headers={"Retry-After": "3"})

        if not self.admission.acquire(blocking=False):
            raise busy()
        try:
            work = self.executor.submit(func, *args)
        except BaseException:
            self.admission.release()
            raise
        # Cancellation must not free capacity while a blocking call is still executing.
        work.add_done_callback(lambda _: self.admission.release())
        future = asyncio.wrap_future(work)
        done, _ = await asyncio.wait([future], timeout=self.max_wait)
        if not done and work.cancel():
            raise busy()
        return await future


passwords = Lane("password", setting("PROOFLOOP_AUTH_WORKERS", 2, 8), 160, 40)
oauth = Lane("oauth", 8, 160, 45)
prompts = Lane("prompt", setting("PROOFLOOP_AI_WORKERS", 6, 24), 128, 30)
public_runs = Lane("public-run", setting("PROOFLOOP_RUN_WORKERS", 3, 12), 128, 25)
