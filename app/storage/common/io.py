"""Cancellation-safe blocking I/O shared by drivers that stage files."""

import asyncio


async def finish_io(operation, *args):
    """Do not close/unlink a file while its worker is still using it."""
    worker = asyncio.create_task(asyncio.to_thread(operation, *args))
    cancelled = False
    while not worker.done():
        try:
            await asyncio.shield(worker)
        except asyncio.CancelledError:
            cancelled = True
        except Exception:
            break
    if cancelled:
        # Retrieve any worker failure, but preserve the caller's cancellation.
        if not worker.cancelled():
            worker.exception()
        raise asyncio.CancelledError
    return worker.result()
