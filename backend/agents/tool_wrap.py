"""Turn a plain function into a LangChain tool without replacing the original."""

from __future__ import annotations

from typing import Any, Callable

from langchain_core.tools import StructuredTool


def as_langchain_tool(fn: Callable[..., Any]) -> Any:
    if getattr(fn, "name", None) and callable(getattr(fn, "invoke", None)):
        return fn
    return StructuredTool.from_function(fn)
