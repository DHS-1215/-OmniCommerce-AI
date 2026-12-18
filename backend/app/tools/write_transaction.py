"""Commit outcome tracking for the two customer-service write tools."""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any

from sqlalchemy.exc import IntegrityError
from app.core.exceptions import BaseAppException
from app.tools.base import ToolResult, business_error_result, unexpected_error_result

logger = logging.getLogger(__name__)


async def execute_idempotent_write_tool(*, name: str, factory: Callable, caller: Any,
                                        operation: Callable[[Any], Awaitable[Any]],
                                        convert: Callable[[Any], Any]) -> ToolResult:
    """Own the session only; operation owns its single business transaction.

    This adapter is intentionally not wired to any Tool endpoint yet.
    """
    # A session has not been opened yet, but a previous same-key operation
    # may already have committed. Only the service can resolve that history.
    status = "UNKNOWN"
    try:
        async with factory() as session:
            session.info.update(caller.info)
            try:
                # The transaction owner reports the authoritative commit status.
                status = "UNKNOWN"
                result = await operation(session)
                status = result.business_commit_status
            except BaseException as exc:
                status = getattr(exc, "business_commit_status", "UNKNOWN")
                raise
        output = ToolResult.ok(name, convert(result.resource))
    except asyncio.CancelledError as exc:
        exc.business_commit_status = status
        raise
    except Exception as exc:
        cause = exc.__context__
        while cause is not None:
            if isinstance(cause, asyncio.CancelledError):
                cause.business_commit_status = status
                logger.exception("Idempotent write cleanup failed during cancellation")
                raise cause from exc
            cause = cause.__context__
        logger.exception("Idempotent write %s failed (commit status %s)", name, status)
        output = business_error_result(name, exc) if isinstance(exc, BaseAppException) else unexpected_error_result(name, exc)
    output.business_commit_status = status
    return output


async def execute_write_tool(*, name: str, factory: Callable, caller: Any,
                             operation: Callable[[Any], Awaitable[Any]],
                             convert: Callable[[Any], Any]) -> ToolResult:
    status = "NOT_COMMITTED"
    transaction_error = None
    try:
        async with factory() as session:
            session.info.update(caller.info)
            try:
                async with session.begin():
                    value = await operation(session)
                    # The context manager will now attempt COMMIT. An exception there
                    # cannot establish whether the server committed the transaction.
                    status = "UNKNOWN"
            except BaseException as exc:
                transaction_error = exc
                raise
            status = "COMMITTED"
        result = ToolResult.ok(name, convert(value))
    except asyncio.CancelledError as exc:
        # Cancellation remains cancellation; retain the outcome for observers.
        exc.business_commit_status = status
        logger.warning("Write tool %s cancelled (commit status %s)", name, status)
        raise
    except Exception as exc:
        # A session/transaction exit failure can be chained to a cancellation.
        # Cleanup failure must not turn that cancellation into a normal result.
        cause = exc.__context__
        while cause is not None:
            if isinstance(cause, asyncio.CancelledError):
                cause.business_commit_status = status
                logger.exception("Write tool %s cleanup failed during cancellation", name)
                raise cause from exc
            cause = cause.__context__
        # PostgreSQL SQLSTATE class 23 is an authoritative constraint rejection.
        # A transport failure or a rollback after COMMIT is not such evidence.
        if (status == "UNKNOWN" and exc is transaction_error and isinstance(exc, IntegrityError)
                and str(getattr(exc.orig, "sqlstate", "")).startswith("23")):
            status = "NOT_COMMITTED"
        logger.exception("Write tool %s failed (commit status %s)", name, status)
        result = (business_error_result(name, exc) if isinstance(exc, BaseAppException)
                  else unexpected_error_result(name, exc))
    result.business_commit_status = status
    return result
