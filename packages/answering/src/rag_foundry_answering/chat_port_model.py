"""LangChain `BaseChatModel` adapter over our providers chat port (ADR-0026 D6).

This is one of two modules allowed to import `langchain_core` (the other is `multi_agent.py`). Every call goes through
the `ChatModel` port it is given: in R36 that is the run's budgeted chat, so each supervisor call counts against
`limits.max_model_calls`. Tools are passed as port `ToolSpec` values and tool calls come back as port `ToolCall`
values; no vendor SDK type is involved.
"""

from collections.abc import Callable, Sequence
from typing import Any

from langchain_core.callbacks import AsyncCallbackManagerForLLMRun, CallbackManagerForLLMRun
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.outputs import ChatGeneration
from langchain_core.outputs import ChatResult as LangChainChatResult
from langchain_core.utils.function_calling import convert_to_openai_tool
from pydantic import ConfigDict
from rag_foundry_providers.messages import ChatMessage, ChatRequest, ToolCall, ToolSpec

__all__ = ["ChatPortChatModel"]


def _text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(
            part if isinstance(part, str) else str(part.get("text", "")) if isinstance(part, dict) else ""
            for part in content
        )
    return str(content)


def _convert(message: AnyMessage) -> ChatMessage:
    if isinstance(message, SystemMessage):
        return ChatMessage(role="system", content=_text(message.content))
    if isinstance(message, ToolMessage):
        return ChatMessage(
            role="tool",
            content=_text(message.content),
            tool_call_id=message.tool_call_id,
            tool_name=message.name or None,
        )
    if isinstance(message, AIMessage):
        return ChatMessage(
            role="assistant",
            content=_text(message.content),
            tool_calls=tuple(
                ToolCall(
                    id=call.get("id") or f"call_{index}",
                    name=call["name"],
                    arguments=call["args"],
                )
                for index, call in enumerate(message.tool_calls)
            ),
        )
    if isinstance(message, HumanMessage):
        return ChatMessage(role="user", content=_text(message.content))
    return ChatMessage(role="user", content=_text(message.content))


class ChatPortChatModel(BaseChatModel):
    """Async-only chat model that forwards to a providers `ChatModel` and returns its tool calls.

    `check_tool_calls` (optional) sees the port's tool calls before LangChain does and may raise to stop the run; R36
    uses it to reject unknown tools, extra arguments and too many handoffs before any specialist runs.
    `before_call` (optional) runs before each port call and may raise to stop without spending a call.
    """

    model_config = ConfigDict(arbitrary_types_allowed=True)

    port: Any
    tool_specs: tuple[ToolSpec, ...] = ()
    max_output_tokens: int = 256
    temperature: float | None = 0.0
    check_tool_calls: Callable[[tuple[ToolCall, ...]], None] | None = None
    before_call: Callable[[], None] | None = None

    @property
    def _llm_type(self) -> str:
        return "rag-foundry-chat-port"

    def bind_tools(self, tools: Sequence[Any], *, parallel_tool_calls: bool | None = None, **kwargs: Any) -> Any:
        specs = []
        for tool in tools:
            function = convert_to_openai_tool(tool)["function"]
            specs.append(
                ToolSpec(
                    name=function["name"],
                    description=str(function.get("description", "")),
                    parameters_schema=dict(function.get("parameters", {"type": "object"})),
                )
            )
        return self.model_copy(update={"tool_specs": tuple(specs)})

    def _generate(
        self,
        messages: list[AnyMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> LangChainChatResult:
        raise NotImplementedError("ChatPortChatModel is async only")

    async def _agenerate(
        self,
        messages: list[AnyMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> LangChainChatResult:
        if self.before_call is not None:
            self.before_call()  # may raise to stop the run before a model call is spent
        request = ChatRequest(
            messages=tuple(_convert(message) for message in messages),
            max_output_tokens=self.max_output_tokens,
            temperature=self.temperature,
            tools=self.tool_specs,
        )
        result = await self.port.complete(request)
        if self.check_tool_calls is not None and result.tool_calls:
            self.check_tool_calls(result.tool_calls)
        message = AIMessage(
            content=result.text,
            tool_calls=[
                {"name": call.name, "args": dict(call.arguments), "id": call.id, "type": "tool_call"}
                for call in result.tool_calls
            ],
        )
        return LangChainChatResult(generations=[ChatGeneration(message=message)])
