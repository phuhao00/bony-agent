"""Visual grounding for browser UI elements via the Harness vision model."""

from __future__ import annotations

import asyncio
import base64
import json
import re
from typing import Optional, Tuple

from core.dsh_runtime import run_vision_completion
from core.llm_provider import deepseek_vision_model
from services.agent_s.config import AgentSConfig
from utils.logger import setup_logger

logger = setup_logger("agent_s.grounding")

_COORD_PATTERNS = [
    re.compile(r"<point>\s*(\d+)\s*,\s*(\d+)\s*</point>", re.I),
    re.compile(r"\((\d+)\s*,\s*(\d+)\)"),
    re.compile(r'"x"\s*:\s*(\d+)\s*,\s*"y"\s*:\s*(\d+)', re.I),
    re.compile(r"x\s*=\s*(\d+)\s*,\s*y\s*=\s*(\d+)", re.I),
    re.compile(r"(\d{2,4})\s+(\d{2,4})"),
]


def parse_grounding_response(text: str) -> Optional[Tuple[int, int]]:
    if not text:
        return None
    for pat in _COORD_PATTERNS:
        m = pat.search(text)
        if m:
            return int(m.group(1)), int(m.group(2))
    try:
        obj = json.loads(text.strip())
        if isinstance(obj, dict) and "x" in obj and "y" in obj:
            return int(obj["x"]), int(obj["y"])
    except Exception:
        pass
    return None


class UITarsGroundingClient:
    """Locates browser UI elements on screenshots with the Harness vision model."""

    def __init__(self, config: AgentSConfig):
        self.config = config
        self._model = deepseek_vision_model()

    @property
    def available(self) -> bool:
        return bool(self._model)

    async def ground(
        self,
        *,
        screenshot_png: bytes,
        element_description: str,
    ) -> Optional[Tuple[int, int]]:
        if not self.available or not screenshot_png or not element_description.strip():
            return None
        b64 = base64.b64encode(screenshot_png).decode("ascii")
        prompt = (
            f"Locate the UI element: {element_description}\n"
            f"Return the center point as <point>x,y</point> in coordinate space "
            f"{self.config.ground_width}x{self.config.ground_height}."
        )
        try:
            raw = await asyncio.to_thread(run_vision_completion, prompt, [f"data:image/png;base64,{b64}"])
            coords = parse_grounding_response(raw)
            if coords:
                logger.info("Grounded '%s' -> %s", element_description[:60], coords)
            return coords
        except Exception as exc:
            logger.warning("Grounding request failed: %s", exc)
            return None
