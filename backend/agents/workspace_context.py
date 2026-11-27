"""Format workspace context for agent chat input."""

from __future__ import annotations

from typing import Any, Dict, List, Optional


def normalize_workspace_context(raw: Optional[dict]) -> Dict[str, Any]:
    if not raw or not isinstance(raw, dict):
        return {}
    attached = raw.get("attached_files") or raw.get("attachedFiles") or []
    if not isinstance(attached, list):
        attached = []
    paths = [str(p).strip().replace("\\", "/").lstrip("/") for p in attached if str(p).strip()]
    out: Dict[str, Any] = {}
    root = str(raw.get("root") or "").strip()
    if root:
        out["root"] = root
    if paths:
        out["attached_files"] = paths
    attachments = raw.get("attachments") or []
    if isinstance(attachments, list):
        normalized_attachments = []
        for item in attachments:
            if not isinstance(item, dict):
                continue
            normalized_attachments.append(
                {
                    "name": str(item.get("name") or "").strip(),
                    "type": str(item.get("type") or "").strip(),
                    "size": item.get("size"),
                    "url": str(item.get("url") or "").strip(),
                }
            )
        if normalized_attachments:
            out["attachments"] = normalized_attachments
    branch = str(raw.get("branch") or "").strip()
    if branch:
        out["branch"] = branch
    return out


def augment_input_with_workspace(user_text: str, workspace_context: Optional[dict]) -> str:
    """Prepend uploaded media names only.

    Repository root, git branch, and source-file paths are ignored. Ordinary
    chat must not be prefixed with a codebase exploration instruction.
    """
    ctx = normalize_workspace_context(workspace_context)
    attachments: List[dict[str, Any]] = ctx.get("attachments") or []
    if not attachments:
        return user_text

    lines = ["[上传素材]", "用户上传的素材:"]
    for item in attachments:
        label = item.get("name") or item.get("url") or "attachment"
        detail = item.get("type") or ""
        size = item.get("size")
        suffix = f" ({detail}, {size} bytes)" if detail and size else f" ({detail})" if detail else ""
        lines.append(f"- {label}{suffix}")
    lines.append("")
    return "\n".join(lines) + user_text


def resolve_workspace_root(workspace_context: Optional[dict]) -> Optional[str]:
    """Return explicit workspace root from request context, if any."""
    ctx = normalize_workspace_context(workspace_context)
    root = str(ctx.get("root") or "").strip()
    return root or None
