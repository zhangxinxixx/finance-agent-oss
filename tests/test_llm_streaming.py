"""A stream must terminate completely; unknown outcomes cannot be resent."""
import asyncio
from dataclasses import replace
from types import SimpleNamespace as NS

import pytest

from apps.llm.config import LLMConfig, ProviderConfig
from apps.llm.gateway import LLMGateway


def chunk(text=None, finish=None, usage=None):
    return NS(id="response-fixture", usage=usage, choices=[NS(index=0,
        delta=NS(content=text), finish_reason=finish)] if text is not None or finish else [])


class Stream:
    def __init__(self, events):
        self.events = events
        self.closed = False
    def __enter__(self): return self
    def __exit__(self, *args): self.closed = True
    def __iter__(self):
        for value in self.events:
            if isinstance(value, Exception):
                raise value
            yield value
    async def __aenter__(self): return self
    async def __aexit__(self, *args): self.closed = True
    async def __aiter__(self):
        for value in self.events:
            if isinstance(value, Exception):
                raise value
            yield value


def run(monkeypatch, events, asynchronous):
    audits, calls = [], []
    monkeypatch.setattr("apps.llm.gateway.persist_llm_call_audit", lambda p: audits.append(p) or "audit")
    provider = ProviderConfig("cockpit", "test-key", "http://localhost/v1", "gpt-6-astra", stream=True)
    other = replace(provider, name="fallback")
    gateway = LLMGateway(LLMConfig("cockpit", ("fallback",), {"cockpit":provider,"fallback":other}))
    stream = Stream(events)
    def create(**kwargs):
        calls.append(kwargs)
        return stream
    async def acreate(**kwargs): return create(**kwargs)
    client = NS(chat=NS(completions=NS(create=acreate if asynchronous else create)))
    monkeypatch.setattr(gateway, "_get_async_client" if asynchronous else "_get_sync_client", lambda _: client)
    def invoke():
        kwargs = dict(messages=[{"role":"user","content":"fixture"}], max_retries=2, json_mode=True,
            audit_context={"caller":"stream-test"})
        return asyncio.run(gateway.chat(**kwargs)) if asynchronous else gateway.chat_sync(**kwargs)
    return invoke, audits, calls, stream


@pytest.mark.parametrize("asynchronous", [False, True])
def test_complete_stream_retains_full_text_and_final_usage(monkeypatch, asynchronous):
    usage = NS(prompt_tokens=9, completion_tokens=4, total_tokens=13)
    invoke, audits, calls, stream = run(monkeypatch,
        [chunk('{"ok":'), chunk('true}'), chunk(finish="stop"), chunk(usage=usage)], asynchronous)
    result = invoke()
    assert result.content == '{"ok":true}' and result.usage["total_tokens"] == 13
    assert result.audit_id == "audit" and audits[0]["status"] == "success"
    assert len(calls) == 1 and calls[0]["stream"] is True and stream.closed
    assert "temperature" not in calls[0]
    assert "temperature" not in audits[0]["request_config"]["parameters"]


@pytest.mark.parametrize("asynchronous", [False, True])
@pytest.mark.parametrize("end", [TimeoutError("lost"), "length", None])
def test_partial_stream_is_unknown_with_audit_and_never_retried_or_fails_over(monkeypatch, asynchronous, end):
    events = [chunk('{"partial":')]
    if isinstance(end, Exception):
        events.append(end)
    elif end:
        events.append(chunk(finish=end))
    invoke, audits, calls, stream = run(monkeypatch, events, asynchronous)
    with pytest.raises(RuntimeError, match="All LLM providers failed"):
        invoke()
    assert len(calls) == 1 and stream.closed
    audit = audits[0]
    assert audit["status"] == "unknown" and audit["response_text"] == '{"partial":'
    assert audit["context"]["automatic_resend_allowed"] is False
    assert audit["context"]["usage_known"] is False
    assert audit["context"]["upstream_response_id"] == "response-fixture"


def test_stream_uses_real_sdk_sse_and_correlates_gateway_request(monkeypatch):
    import httpx
    from openai import OpenAI
    audits = []
    monkeypatch.setattr("apps.llm.gateway.persist_llm_call_audit", lambda p: audits.append(p) or "audit")
    events = [
        {"id":"resp-fixture","object":"chat.completion.chunk","created":1,"model":"gpt-6-astra","choices":[{"index":0,"delta":{"content":"complete"},"finish_reason":None}]},
        {"id":"resp-fixture","object":"chat.completion.chunk","created":1,"model":"gpt-6-astra","choices":[{"index":0,"delta":{},"finish_reason":"stop"}]},
        {"id":"resp-fixture","object":"chat.completion.chunk","created":1,"model":"gpt-6-astra","choices":[],"usage":{"prompt_tokens":3,"completion_tokens":2,"total_tokens":5}}]
    import json
    def handle(request):
        body = json.loads(request.content)
        assert body["stream"] is True and body["response_format"] == {"type":"json_object"}
        assert body["model"] == "gpt-6-astra"
        assert "temperature" not in body
        return httpx.Response(200, headers={"content-type":"text/event-stream", "x-request-id":"request-fixture"},
            text="".join("data: "+json.dumps(e)+"\n\n" for e in events)+"data: [DONE]\n\n")
    provider = ProviderConfig("cockpit","test-key","http://localhost/v1","gpt-6-astra",stream=True)
    gateway = LLMGateway(LLMConfig("cockpit",(),{"cockpit":provider}))
    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        gateway._sync_clients["cockpit"] = OpenAI(api_key="test-key",base_url=provider.base_url,http_client=client,max_retries=0)
        result = gateway.chat_sync([{"role":"user","content":"test"}],json_mode=True,max_retries=0)
    assert result.content == "complete" and result.total_tokens == 5
    assert audits[0]["context"]["gateway_request_id"] == "request-fixture"
    assert audits[0]["context"]["upstream_response_id"] == "resp-fixture"


@pytest.mark.parametrize("asynchronous", [False, True])
def test_explicit_http_rejection_keeps_reason_and_is_not_retried(monkeypatch, asynchronous):
    import httpx
    from openai import AsyncOpenAI, OpenAI

    audits, calls = [], []
    monkeypatch.setattr("apps.llm.gateway.persist_llm_call_audit", lambda p: audits.append(p) or "audit")
    provider = ProviderConfig("cockpit", "test-key", "http://localhost/v1", "gpt-6-astra", stream=True)
    gateway = LLMGateway(LLMConfig("cockpit", ("fallback",), {"cockpit": provider, "fallback": replace(provider, name="fallback")}))
    def reject(request):
        calls.append(request)
        return httpx.Response(400, json={"error": {
            "message": "Unsupported parameter: 'temperature' is not supported with this model.",
            "type": "invalid_request_error", "param": "temperature", "code": None,
        }})
    async def invoke_async():
        async with httpx.AsyncClient(transport=httpx.MockTransport(reject)) as http:
            client = AsyncOpenAI(api_key="test-key", base_url=provider.base_url, http_client=http, max_retries=0)
            gateway._async_clients.update(cockpit=client, fallback=client)
            return await gateway.chat([{"role": "user", "content": "fixture"}], max_retries=2)
    with pytest.raises(RuntimeError, match="Unsupported parameter"):
        if asynchronous:
            asyncio.run(invoke_async())
        else:
            with httpx.Client(transport=httpx.MockTransport(reject)) as http:
                client = OpenAI(api_key="test-key", base_url=provider.base_url, http_client=http, max_retries=0)
                gateway._sync_clients.update(cockpit=client, fallback=client)
                gateway.chat_sync([{"role": "user", "content": "fixture"}], max_retries=2)
    assert len(calls) == 1
    assert audits[0]["status"] == "failed"
    assert audits[0]["error_type"] == "BadRequestError"
    assert "temperature" in audits[0]["error_message"]
    assert audits[0]["response_text"] is None
