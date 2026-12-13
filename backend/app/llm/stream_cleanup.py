"""Close nested streams without replacing an exception or cancellation."""
import logging
from contextlib import asynccontextmanager

import anyio

logger = logging.getLogger(__name__)


@asynccontextmanager
async def closing_stream(stream):
    try:
        yield stream
    except BaseException:
        try:
            with anyio.CancelScope(shield=True):
                await stream.aclose()
        except BaseException:
            logger.exception("Failed to close a stream while handling an exception")
        raise
    else:
        with anyio.CancelScope(shield=True):
            await stream.aclose()
