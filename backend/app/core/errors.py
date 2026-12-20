from __future__ import annotations

from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse


class StructuredHTTPException(HTTPException):
    """HTTPException carrying a top-level structured JSON payload.

    Subclasses HTTPException so direct Python callers (services/tests) still
    catch HTTPException and inspect `.status_code` / `.detail["code"]`, while
    FastAPI emits the dict directly at the JSON root (e.g.
    `{"detail": "...", "code": "storage_busy"}`) without double-nesting.
    """

    def __init__(
        self,
        status_code: int,
        payload: dict[str, Any],
        headers: dict[str, str] | None = None,
    ) -> None:
        if "detail" not in payload or "code" not in payload:
            raise ValueError("StructuredHTTPException payload requires 'detail' and 'code'.")
        super().__init__(status_code=status_code, detail=payload, headers=headers)
        self.payload = payload


def storage_busy_error() -> StructuredHTTPException:
    return StructuredHTTPException(
        status_code=409,
        payload={
            "detail": "Another DuckDB operation is in progress. Please retry.",
            "code": "storage_busy",
        },
        headers={"Retry-After": "2"},
    )


def register_error_handlers(app: FastAPI) -> None:
    """Register shared structured error handlers on a FastAPI app."""

    @app.exception_handler(StructuredHTTPException)
    async def _handle_structured_http_error(
        _request: Request,
        exc: StructuredHTTPException,
    ) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content=exc.payload,
            headers=exc.headers,
        )
