"""LangChain BaseChatModel backed by DeepSeek Harness (sdk-minimal)."""

from __future__ import annotations

import asyncio
from typing import Any, Iterator, List, Optional

from langchain_core.callbacks import CallbackManagerForLLMRun
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from pydantic import ConfigDict, Field

from utils.logger import setup_logger

logger = setup_logger("dsh_chat_model")


def message_images(messages: List[BaseMessage]) -> list[str]:
    """Base64 data URIs from ``image_url`` parts, sent to Harness as image blocks."""
    images: list[str] = []
    for msg in messages:
        if not isinstance(msg.content, list):
            continue
        for part in msg.content:
            if not isinstance(part, dict) or part.get("type") != "image_url":
                continue
            raw = part.get("image_url")
            url = raw.get("url") if isinstance(raw, dict) else raw
            if isinstance(url, str) and url.startswith("data:"):
                images.append(url)
    return images


def messages_to_prompt(messages: List[BaseMessage]) -> tuple[Optional[str], str]:
    """Split LangChain messages into optional system + user prompt body."""
    system_parts: list[str] = []
    body_parts: list[str] = []
    for msg in messages:
        content = msg.content
        if isinstance(content, list):
            texts = []
            for part in content:
                if isinstance(part, dict) and part.get("type") == "text":
                    texts.append(str(part.get("text") or ""))
                elif isinstance(part, str):
                    texts.append(part)
            content = "\n".join(t for t in texts if t)
        text = str(content or "").strip()
        if not text:
            continue
        if isinstance(msg, SystemMessage):
            system_parts.append(text)
        elif isinstance(msg, HumanMessage):
            body_parts.append(text)
        elif isinstance(msg, AIMessage):
            body_parts.append(f"Assistant: {text}")
        else:
            role = getattr(msg, "type", None) or getattr(msg, "role", "user")
            if str(role).lower() in {"system"}:
                system_parts.append(text)
            else:
                body_parts.append(text)
    system_prompt = "\n\n".join(system_parts) if system_parts else None
    user_prompt = "\n\n".join(body_parts) if body_parts else ""
    return system_prompt, user_prompt


class DshChatModel(BaseChatModel):
    """Drop-in ChatOpenAI replacement that runs completions through DSH."""

    model_config = ConfigDict(arbitrary_types_allowed=True, extra="ignore")

    model_name: str = Field(default="")
    temperature: float = 0.7
    streaming: bool = False
    provider_id: Optional[str] = None
    max_tokens: Optional[int] = None

    @property
    def _llm_type(self) -> str:
        return "deepseek-harness"

    @property
    def _identifying_params(self) -> dict[str, Any]:
        return {
            "model_name": self.model_name,
            "temperature": self.temperature,
            "provider_id": self.provider_id,
            "runtime": "deepseek-harness",
        }

    def _generate(
        self,
        messages: List[BaseMessage],
        stop: Optional[List[str]] = None,
        run_manager: Optional[CallbackManagerForLLMRun] = None,
        **kwargs: Any,
    ) -> ChatResult:
        from core.dsh_runtime import run_completion, run_vision_completion
        from core.llm_provider import LLMAccessError, access_failure_from_result, as_llm_access_error

        system_prompt, user_prompt = messages_to_prompt(messages)
        if not user_prompt and system_prompt:
            user_prompt = system_prompt
            system_prompt = None
        images = message_images(messages)
        logger.info(
            "[dsh_chat] generate model=%s prompt_len=%d system=%s images=%d",
            self.model_name or "<default>",
            len(user_prompt),
            bool(system_prompt),
            len(images),
        )

        # Provider errors surface as-is: no model or provider switch, no retry.
        try:
            if images:
                text = run_vision_completion(user_prompt, images, system_prompt=system_prompt)
            else:
                result = run_completion(user_prompt, system_prompt=system_prompt)
                failure = access_failure_from_result(result)
                if failure is not None:
                    raise failure
                text = result if isinstance(result, str) else getattr(result, "final_response", None)
        except LLMAccessError:
            raise
        except Exception as exc:
            access_exc = as_llm_access_error(exc)
            if access_exc is None:
                raise
            raise access_exc from exc

        text = str(text or "").strip()
        if stop:
            for token in stop:
                if token and token in text:
                    text = text.split(token, 1)[0]
        message = AIMessage(content=text)
        return ChatResult(generations=[ChatGeneration(message=message)])

    async def _agenerate(
        self,
        messages: List[BaseMessage],
        stop: Optional[List[str]] = None,
        run_manager: Optional[Any] = None,
        **kwargs: Any,
    ) -> ChatResult:
        return await asyncio.to_thread(self._generate, messages, stop, run_manager, **kwargs)

    def _stream(
        self,
        messages: List[BaseMessage],
        stop: Optional[List[str]] = None,
        run_manager: Optional[CallbackManagerForLLMRun] = None,
        **kwargs: Any,
    ) -> Iterator[Any]:
        """Yield each Harness text-delta as it arrives. Do not buffer the turn."""
        from langchain_core.messages import AIMessageChunk
        from langchain_core.outputs import ChatGenerationChunk

        from core.dsh_runtime import iter_completion_chunks
        from core.llm_provider import LLMAccessError, as_llm_access_error

        if message_images(messages):
            result = self._generate(messages, stop, run_manager, **kwargs)
            text = str(result.generations[0].message.content or "")
            if text:
                if run_manager:
                    run_manager.on_llm_new_token(text)
                yield ChatGenerationChunk(message=AIMessageChunk(content=text))
            return

        system_prompt, user_prompt = messages_to_prompt(messages)
        if not user_prompt and system_prompt:
            user_prompt = system_prompt
            system_prompt = None

        def _one_chunk(piece: str):
            text = piece
            stop_hit = False
            if stop:
                for token in stop:
                    if token and token in text:
                        text = text.split(token, 1)[0]
                        stop_hit = True
                        break
            if not text and not stop_hit:
                return None, False
            if not text:
                return None, True
            chunk = ChatGenerationChunk(message=AIMessageChunk(content=text))
            if run_manager:
                run_manager.on_llm_new_token(text)
            return chunk, stop_hit

        def _pump() -> Iterator[Any]:
            for piece in iter_completion_chunks(user_prompt, system_prompt=system_prompt):
                chunk, stop_hit = _one_chunk(piece)
                if chunk is not None:
                    yield chunk
                if stop_hit:
                    return

        # Provider errors surface as-is: no model or provider switch, no retry.
        try:
            yield from _pump()
        except LLMAccessError:
            raise
        except Exception as exc:
            access_exc = as_llm_access_error(exc)
            if access_exc is None:
                raise
            raise access_exc from exc


def build_dsh_chat_model(
    *,
    temperature: float = 0.7,
    model: Optional[str] = None,
    streaming: bool = False,
    provider_id: Optional[str] = None,
) -> DshChatModel:
    from core.llm_provider import get_current_model, get_provider_id

    resolved_model = model or get_current_model()
    resolved_provider = provider_id or get_provider_id()
    logger.info(
        "🔵 Generating with DSH Model: %s (provider=%s streaming=%s)",
        resolved_model,
        resolved_provider,
        streaming,
    )
    return DshChatModel(
        model_name=resolved_model,
        temperature=temperature,
        streaming=streaming,
        provider_id=resolved_provider,
    )
