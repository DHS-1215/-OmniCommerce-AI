"""Close nested streams without replacing an exception or cancellation."""
import asyncio
import logging
from contextlib import asynccontextmanager

import anyio

logger = logging.getLogger(__name__)


async def finish_cleanup(awaitable, *, original=None, error_message):
    """Wait for cleanup even when the requesting task is cancelled repeatedly."""
    task = asyncio.ensure_future(awaitable)
    cancellation = None
    failure = None
    with anyio.CancelScope(shield=True):
        while not task.done():
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError as exc:
                if not task.cancelled():
                    cancellation = exc
            except BaseException:
                break
        try:
            task.result()
        except BaseException as exc:
            failure = exc

    if failure is not None and (original is not None or cancellation is not None):
        logger.error("%s code=MODEL_STREAM_CLEANUP_FAILED exception_type=%s",
                     error_message, type(failure).__name__)
    if cancellation is not None:
        if original is not None:
            raise cancellation from original
        if failure is not None:
            raise cancellation from failure
        raise cancellation
    if failure is not None and original is None:
        raise failure


@asynccontextmanager
async def closing_stream(stream):
    try:
        yield stream
    except BaseException as original:
        await finish_cleanup(stream.aclose(), original=original,
                             error_message="Failed to close a stream while handling an exception")
        raise
    else:
        await finish_cleanup(stream.aclose(), error_message="Failed to close a stream")
