from typing import Any, Dict, List, Optional

from core.augmented_llm import _ainvoke_dsh_agent, augment_system_prompt, resolve_augmented_tools


class BaseAgent:
    """One Harness capability: a system prompt plus the MCP tools it may call.

    The main chat reads ``system_prompt`` and ``tools`` for its turn. Other
    callers (workflow nodes) run the capability directly with ``arun``. Either
    way the DeepSeek Harness owns the tool loop; nothing here routes or
    collaborates.
    """

    def __init__(
        self,
        name: str,
        system_prompt: str,
        agent_id: str = "",
        description: str = "",
        capabilities: Optional[List[str]] = None,
        with_memory: bool = False,
        with_rag: bool = False,
    ):
        self.name = name
        self.system_prompt = system_prompt
        self.tools: List[Any] = []
        self.with_memory = with_memory
        self.with_rag = with_rag
        self.agent_id = agent_id or name.lower().replace(" ", "_")
        self.description = description or system_prompt[:80]
        self.capabilities: List[str] = capabilities or []

    def add_skill(self, skill: Any):
        if hasattr(skill, "get_tools"):
            self.tools.extend(skill.get_tools())
        else:
            self.tools.extend(skill)

    def turn_tools(self) -> List[Any]:
        """Tools this capability carries outside the main chat's preference toggles."""
        return resolve_augmented_tools(self.tools, with_memory=self.with_memory, with_rag=self.with_rag)

    async def arun(self, text: str, *, conversation_id: Optional[str] = None) -> str:
        """Run one Harness turn with this capability's prompt and tools."""
        result = await _ainvoke_dsh_agent(
            system_prompt=augment_system_prompt(self.system_prompt),
            user_text=text,
            model=None,
            agent_id=self.agent_id,
            tools=self.turn_tools(),
            conversation_id=conversation_id,
        )
        return str(result.get("final_response") or "")

    def info(self) -> Dict[str, Any]:
        return {
            "agent_id": self.agent_id,
            "name": self.name,
            "description": self.description,
            "capabilities": self.capabilities,
        }
