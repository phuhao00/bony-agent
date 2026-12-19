"""SSE helpers for the main-chat Harness turn stream."""

from __future__ import annotations

import json
from typing import Any, AsyncIterator, Iterator


def format_sse_event(payload: dict[str, Any]) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


def metadata_event(
    *,
    trace_id: str,
    provider: str,
    model: str,
    capability: str | None = None,
) -> dict[str, Any]:
    return {
        "type": "metadata",
        "trace_id": trace_id,
        "provider": provider,
        "model": model,
        "capability": capability,
    }


async def wrap_sse_stream(events: AsyncIterator[dict[str, Any]]) -> AsyncIterator[str]:
    async for event in events:
        yield format_sse_event(event)
    yield format_sse_event({"type": "done"})


def iter_sse_strings(events: Iterator[dict[str, Any]]) -> Iterator[str]:
    for event in events:
        yield format_sse_event(event)
    yield format_sse_event({"type": "done"})
