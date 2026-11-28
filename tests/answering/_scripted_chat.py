"""Scripted ChatModel double with provider-shaped usage."""

import re

from rag_foundry_providers.fake import FakeChatModel, fake_chat_profile
from rag_foundry_providers.messages import ChatResult, ToolCall


class ScriptedChatModel:
    def __init__(self, responder, profile=None):
        self.profile = profile or fake_chat_profile()
        self.responder = responder
        self.requests = []

    async def complete(self, request):
        self.requests.append(request)
        text, finish_reason = self.responder(request)
        usage = (await FakeChatModel(self.profile).complete(request)).usage
        return ChatResult(text=text, finish_reason=finish_reason, usage=usage)


def cite_where(substring, text):
    def responder(request):
        user = next(message.content for message in request.messages if message.role == "user")
        pattern = re.compile(r"<<<EVIDENCE (S\d+) ([0-9a-f]{16})>>>\n(.*?)\n<<<END \1 \2>>>", re.DOTALL)
        for match in pattern.finditer(user):
            if substring in match.group(3):
                return f"{text} [{match.group(1)}]", "stop"
        return "INSUFFICIENT_EVIDENCE", "stop"

    return responder


class ScriptedToolChatModel(ScriptedChatModel):
    """ScriptedChatModel whose responder may return a `ChatResult`-shaped tool call turn.

    A responder returns `(text, finish_reason)` as before, or `tool_calls_reply(...)` for a turn that calls tools.
    """

    def __init__(self, responder, profile=None):
        base = profile or fake_chat_profile()
        caps = base.capabilities.model_copy(update={"tool_calling": True})
        super().__init__(responder, base.model_copy(update={"capabilities": caps}))

    async def complete(self, request):
        self.requests.append(request)
        reply = self.responder(request)
        usage = (await FakeChatModel(self.profile).complete(request)).usage
        if isinstance(reply, ToolTurn):
            calls = tuple(
                ToolCall(id=f"call-{len(self.requests)}-{i}", name=name, arguments=args)
                for i, (name, args) in enumerate(reply.calls)
            )
            return ChatResult(text="", tool_calls=calls, finish_reason="tool_calls", usage=usage)
        text, finish_reason = reply
        return ChatResult(text=text, finish_reason=finish_reason, usage=usage)


class ToolTurn:
    def __init__(self, calls):
        self.calls = tuple(calls)


def tool_calls_reply(*calls):
    """One supervisor turn that calls tools: each call is `(tool name, arguments dict)`."""
    return ToolTurn(calls)
