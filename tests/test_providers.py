"""Tests de proveedores, precios, llavero, registro y chat. Sin red: httpx.MockTransport."""
from __future__ import annotations

import json
import threading
import time
import unittest

import httpx

from helpers import TempHomeTestCase

from vectoria import events as E
from vectoria import paths
from vectoria.chat import BudgetExceeded, ChatService, ChatTarget, check_region_policy
from vectoria.config import Settings
from vectoria.events import EventBus
from vectoria.providers.anthropic import API_VERSION, AnthropicProvider
from vectoria.providers.base import ChatMessage, ChatRequest, ProviderError, ToolCall, ToolSpec, Usage
from vectoria.providers.http import iter_sse, parse_retry_after
from vectoria.providers.mock import MockProvider, Script
from vectoria.providers.openai_compat import OpenAICompatProvider
from vectoria.providers.pricing import Price, cost_usd, format_cost, parse_price
from vectoria.providers.registry import ConfigError, ProviderRegistry, validate
from vectoria.security import secrets as S
from vectoria.store import Store

KEY = "sk-canario-" + "Z9" * 20  # clave falsa: nunca debe aparecer en disco


def sse(*events: tuple[str | None, object]) -> bytes:
    out = []
    for name, data in events:
        if name:
            out.append(f"event: {name}")
        out.append("data: " + (data if isinstance(data, str) else json.dumps(data)))
        out.append("")
    return ("\n".join(out) + "\n").encode()


OPENAI_TEXT = sse(
    (None, {"model": "m1", "choices": [{"delta": {"role": "assistant", "content": ""}}]}),
    (None, {"choices": [{"delta": {"content": "Hola"}}]}),
    (None, {"choices": [{"delta": {"content": ", mundo"}, "finish_reason": "stop"}]}),
    (None, {"choices": [], "usage": {"prompt_tokens": 1000, "completion_tokens": 500,
                                      "prompt_tokens_details": {"cached_tokens": 200}}}),
    (None, "[DONE]"),
)

OPENAI_TOOLS = sse(
    (None, {"choices": [{"delta": {"tool_calls": [
        {"index": 0, "id": "call_a", "function": {"name": "read_file", "arguments": "{\"pa"}}]}}]}),
    (None, {"choices": [{"delta": {"tool_calls": [
        {"index": 0, "function": {"arguments": "th\": \"a.py\"}"}}]}}]}),
    (None, {"choices": [{"delta": {"tool_calls": [
        {"index": 1, "id": "call_b", "function": {"name": "list_dir", "arguments": "{}"}}]}}]}),
    (None, {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]}),
    (None, "[DONE]"),
)

ANTHROPIC_STREAM = sse(
    ("message_start", {"type": "message_start", "message": {
        "id": "msg_1", "model": "claude-x", "usage": {"input_tokens": 120,
                                                      "cache_read_input_tokens": 30,
                                                      "output_tokens": 1}}}),
    ("content_block_start", {"type": "content_block_start", "index": 0,
                             "content_block": {"type": "thinking", "thinking": ""}}),
    ("content_block_delta", {"type": "content_block_delta", "index": 0,
                             "delta": {"type": "thinking_delta", "thinking": "pienso"}}),
    ("content_block_delta", {"type": "content_block_delta", "index": 0,
                             "delta": {"type": "signature_delta", "signature": "firma"}}),
    ("content_block_stop", {"type": "content_block_stop", "index": 0}),
    ("ping", {"type": "ping"}),
    ("content_block_start", {"type": "content_block_start", "index": 1,
                             "content_block": {"type": "text", "text": ""}}),
    ("content_block_delta", {"type": "content_block_delta", "index": 1,
                             "delta": {"type": "text_delta", "text": "Voy a leer"}}),
    ("content_block_stop", {"type": "content_block_stop", "index": 1}),
    ("content_block_start", {"type": "content_block_start", "index": 2, "content_block": {
        "type": "tool_use", "id": "toolu_1", "name": "read_file", "input": {}}}),
    ("content_block_delta", {"type": "content_block_delta", "index": 2,
                             "delta": {"type": "input_json_delta", "partial_json": "{\"path\":"}}),
    ("content_block_delta", {"type": "content_block_delta", "index": 2,
                             "delta": {"type": "input_json_delta", "partial_json": " \"a.py\"}"}}),
    ("content_block_stop", {"type": "content_block_stop", "index": 2}),
    ("message_delta", {"type": "message_delta", "delta": {"stop_reason": "tool_use"},
                       "usage": {"output_tokens": 80}}),
    ("message_stop", {"type": "message_stop"}),
)


class Recorder:
    """Transporte falso que graba las peticiones y devuelve respuestas en orden."""

    def __init__(self, *responses: httpx.Response | Exception):
        self.responses = list(responses)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        r = self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]
        if isinstance(r, Exception):
            raise r
        return r

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self)

    def body(self, i: int = -1) -> dict:
        return json.loads(self.requests[i].content)


def stream_resp(content: bytes, status: int = 200, headers: dict | None = None) -> httpx.Response:
    h = {"content-type": "text/event-stream"}
    h.update(headers or {})
    return httpx.Response(status, content=content, headers=h)


def oa(rec: Recorder, **kw) -> OpenAICompatProvider:
    return OpenAICompatProvider("deepseek", "https://api.example.com/v1", "CN", lambda: KEY,
                                transport=rec.transport(), sleep=lambda s: None, **kw)


class SSEParserTest(unittest.TestCase):
    def test_events_comments_and_multiline(self):
        lines = ["event: a", "data: 1", "", ": keep-alive", "data: x", "data: y", "", "data: z"]
        got = list(iter_sse(iter(lines), threading.Event()))
        self.assertEqual(got, [("a", "1"), ("message", "x\ny"), ("message", "z")])

    def test_cancel_stops(self):
        ev = threading.Event()
        ev.set()
        with self.assertRaises(ProviderError) as cm:
            list(iter_sse(iter(["data: 1", ""]), ev))
        self.assertEqual(cm.exception.kind, "cancelled")

    def test_retry_after(self):
        self.assertEqual(parse_retry_after("3"), 3.0)
        self.assertIsNone(parse_retry_after("mañana"))
        self.assertIsNone(parse_retry_after(None))


class OpenAICompatTest(unittest.TestCase):
    def test_text_stream_and_usage(self):
        rec = Recorder(stream_resp(OPENAI_TEXT))
        p = oa(rec)
        tokens: list[str] = []
        r = p.chat(ChatRequest(model="m1", system="sis", messages=[ChatMessage("user", "hola")],
                               temperature=0.3, max_tokens=50), tokens.append, threading.Event())
        self.assertEqual(r.text, "Hola, mundo")
        self.assertEqual(tokens, ["Hola", ", mundo"])
        self.assertEqual((r.usage.input_tokens, r.usage.output_tokens, r.usage.cache_read_tokens),
                         (1000, 500, 200))
        self.assertEqual(r.stop_reason, "end_turn")
        req = rec.requests[0]
        self.assertEqual(str(req.url), "https://api.example.com/v1/chat/completions")
        self.assertEqual(req.headers["authorization"], f"Bearer {KEY}")
        body = rec.body()
        self.assertEqual(body["messages"][0], {"role": "system", "content": "sis"})
        self.assertEqual(body["max_tokens"], 50)
        self.assertEqual(body["temperature"], 0.3)
        self.assertEqual(body["stream_options"], {"include_usage": True})

    def test_options_temperature_and_max_field(self):
        rec = Recorder(stream_resp(OPENAI_TEXT))
        p = oa(rec, supports_temperature=False, max_tokens_field="max_completion_tokens",
               extra_body={"provider": {"data_collection": "deny"}})
        p.chat(ChatRequest(model="m", messages=[ChatMessage("user", "x")], temperature=0.5),
               None, threading.Event())
        body = rec.body()
        self.assertNotIn("temperature", body)
        self.assertIn("max_completion_tokens", body)
        self.assertEqual(body["provider"], {"data_collection": "deny"})

    def test_tool_calls_roundtrip(self):
        rec = Recorder(stream_resp(OPENAI_TOOLS))
        p = oa(rec)
        tools = [ToolSpec("read_file", "Lee", {"type": "object", "properties": {}})]
        r = p.chat(ChatRequest(model="m", messages=[ChatMessage("user", "lee")], tools=tools),
                   None, threading.Event())
        self.assertEqual(r.stop_reason, "tool_use")
        self.assertEqual([(c.id, c.name, c.arguments) for c in r.tool_calls],
                         [("call_a", "read_file", {"path": "a.py"}), ("call_b", "list_dir", {})])
        self.assertEqual(rec.body()["tools"][0]["function"]["name"], "read_file")
        # Reenvío con el resultado de la herramienta
        msgs = [ChatMessage("user", "lee"), r.to_message("deepseek"),
                ChatMessage("tool", "contenido", tool_call_id="call_a")]
        body = p.build_body(ChatRequest(model="m", messages=msgs))
        self.assertEqual(body["messages"][1]["tool_calls"][0]["function"]["arguments"],
                         json.dumps({"path": "a.py"}))
        self.assertEqual(body["messages"][2], {"role": "tool", "tool_call_id": "call_a",
                                               "content": "contenido"})

    def test_error_mapping_is_spanish_and_redacted(self):
        cases = [(401, "auth", "Clave inválida"), (402, "quota", "Sin saldo"),
                 (404, "not_found", "no encontrado"), (400, "bad_request", "rechazada")]
        for status, kind, words in cases:
            body = json.dumps({"error": {"message": f"bad key {KEY}"}}).encode()
            rec = Recorder(httpx.Response(status, content=body))
            with self.assertRaises(ProviderError) as cm:
                oa(rec).chat(ChatRequest(model="m", messages=[ChatMessage("user", "x")]), None,
                             threading.Event())
            self.assertEqual(cm.exception.kind, kind)
            self.assertIn(words, cm.exception.user_message())
            self.assertNotIn(KEY, cm.exception.user_message())

    def test_quota_detected_from_body(self):
        body = json.dumps({"error": {"message": "Insufficient Balance"}}).encode()
        rec = Recorder(httpx.Response(400, content=body))
        with self.assertRaises(ProviderError) as cm:
            oa(rec).chat(ChatRequest(model="m", messages=[ChatMessage("user", "x")]), None,
                         threading.Event())
        self.assertEqual(cm.exception.kind, "quota")

    def test_retries_429_then_ok_respecting_retry_after(self):
        slept: list[float] = []
        rec = Recorder(httpx.Response(429, content=b"{}", headers={"retry-after": "2"}),
                       httpx.Response(503, content=b"{}"),
                       stream_resp(OPENAI_TEXT))
        p = OpenAICompatProvider("x", "https://api.example.com/v1", "US", lambda: KEY,
                                 transport=rec.transport(), sleep=slept.append)
        r = p.chat(ChatRequest(model="m", messages=[ChatMessage("user", "x")]), None,
                   threading.Event())
        self.assertEqual(r.text, "Hola, mundo")
        self.assertEqual(len(rec.requests), 3)
        self.assertEqual(slept[0], 2.0)

    def test_gives_up_after_max_retries(self):
        rec = Recorder(httpx.Response(500, content=b"{}"))
        with self.assertRaises(ProviderError) as cm:
            oa(rec).chat(ChatRequest(model="m", messages=[ChatMessage("user", "x")]), None,
                         threading.Event())
        self.assertEqual(cm.exception.kind, "server")
        self.assertEqual(len(rec.requests), 4)  # 1 + 3 reintentos

    def test_network_error(self):
        rec = Recorder(httpx.ConnectError("boom"))
        with self.assertRaises(ProviderError) as cm:
            oa(rec).chat(ChatRequest(model="m", messages=[ChatMessage("user", "x")]), None,
                         threading.Event())
        self.assertEqual(cm.exception.kind, "network")

    def test_missing_key(self):
        p = OpenAICompatProvider("x", "https://a.example/v1", "US", lambda: None)
        with self.assertRaises(ProviderError) as cm:
            p.chat(ChatRequest(model="m", messages=[ChatMessage("user", "x")]), None,
                   threading.Event())
        self.assertEqual(cm.exception.kind, "config")

    def test_cancel_mid_stream(self):
        cancel = threading.Event()

        def body():
            yield b'data: {"choices":[{"delta":{"content":"uno"}}]}\n\n'
            cancel.set()
            yield b'data: {"choices":[{"delta":{"content":"dos"}}]}\n\n'
            yield b"data: [DONE]\n\n"
        rec = Recorder(httpx.Response(200, content=body(),
                                      headers={"content-type": "text/event-stream"}))
        got: list[str] = []
        with self.assertRaises(ProviderError) as cm:
            oa(rec).chat(ChatRequest(model="m", messages=[ChatMessage("user", "x")]), got.append,
                         cancel)
        self.assertEqual(cm.exception.kind, "cancelled")
        self.assertEqual(got, ["uno"])

    def test_list_models_gemini_prefix_and_openrouter_prices(self):
        data = {"data": [{"id": "models/gemini-x"},
                         {"id": "vendor/m", "context_length": 128000,
                          "pricing": {"prompt": "0.000001", "completion": "0.000002"}}]}
        rec = Recorder(httpx.Response(200, json=data))
        models = oa(rec).list_models()
        self.assertEqual([m.id for m in models], ["gemini-x", "vendor/m"])
        self.assertAlmostEqual(models[1].input_price, 1.0)
        self.assertAlmostEqual(models[1].output_price, 2.0)
        self.assertEqual(models[1].context_window, 128000)
        ok, msg = oa(Recorder(httpx.Response(200, json=data))).test_connection()
        self.assertTrue(ok)
        self.assertIn("2 modelos", msg)

    def test_reasoning_fields_are_separate_and_not_resent(self):
        stream = sse(
            (None, {"choices": [{"delta": {"content": "", "reasoning": "Pienso"}}]}),
            (None, {"choices": [{"delta": {"reasoning_content": " más"}}]}),
            (None, {"choices": [{"delta": {"content": "Hola"}, "finish_reason": "stop"}]}),
            (None, "[DONE]"))
        rec = Recorder(stream_resp(stream))
        thoughts: list[str] = []
        tokens: list[str] = []
        p = oa(rec)
        r = p.chat(ChatRequest(model="m", messages=[ChatMessage("user", "x")]), tokens.append,
                   threading.Event(), thoughts.append)
        self.assertEqual((r.text, r.reasoning), ("Hola", "Pienso más"))
        self.assertEqual(tokens, ["Hola"])
        self.assertEqual(thoughts, ["Pienso", " más"])
        body = p.build_body(ChatRequest(model="m", messages=[ChatMessage("user", "x"),
                                                             r.to_message("deepseek")]))
        self.assertNotIn("Pienso", json.dumps(body))

    def test_ollama_no_key(self):
        rec = Recorder(stream_resp(OPENAI_TEXT))
        p = OpenAICompatProvider("ollama", "http://localhost:11434/v1", "LOCAL", lambda: None,
                                 needs_key=False, transport=rec.transport())
        p.chat(ChatRequest(model="llama", messages=[ChatMessage("user", "x")]), None,
               threading.Event())
        self.assertNotIn("authorization", rec.requests[0].headers)


class AnthropicTest(unittest.TestCase):
    def _p(self, rec: Recorder) -> AnthropicProvider:
        return AnthropicProvider("anthropic", "https://api.anthropic.com/v1", "US", lambda: KEY,
                                 transport=rec.transport(), sleep=lambda s: None)

    def test_stream_thinking_text_and_tool(self):
        rec = Recorder(stream_resp(ANTHROPIC_STREAM))
        tokens: list[str] = []
        r = self._p(rec).chat(ChatRequest(model="claude-x", system="sis", temperature=0.7,
                                          messages=[ChatMessage("user", "hola")],
                                          tools=[ToolSpec("read_file", "Lee", {"type": "object"})]),
                              tokens.append, threading.Event())
        self.assertEqual(r.text, "Voy a leer")
        self.assertEqual(tokens, ["Voy a leer"])
        self.assertEqual(r.tool_calls[0].arguments, {"path": "a.py"})
        self.assertEqual(r.stop_reason, "tool_use")
        self.assertEqual((r.usage.input_tokens, r.usage.output_tokens, r.usage.cache_read_tokens),
                         (120, 80, 30))
        self.assertEqual(r.raw_content[0], {"type": "thinking", "thinking": "pienso",
                                            "signature": "firma"})
        req = rec.requests[0]
        self.assertEqual(req.headers["x-api-key"], KEY)
        self.assertEqual(req.headers["anthropic-version"], API_VERSION)
        body = rec.body()
        self.assertEqual(body["system"], "sis")
        self.assertNotIn("temperature", body)  # 400 con la versión 2026-10-21
        self.assertEqual(body["tools"][0]["input_schema"], {"type": "object"})

    def test_replay_keeps_thinking_and_groups_tool_results(self):
        rec = Recorder(stream_resp(ANTHROPIC_STREAM))
        p = self._p(rec)
        r = p.chat(ChatRequest(model="claude-x", messages=[ChatMessage("user", "hola")]), None,
                   threading.Event())
        msgs = [ChatMessage("user", "hola"), r.to_message("anthropic"),
                ChatMessage("tool", "print(1)", tool_call_id="toolu_1"),
                ChatMessage("tool", "fallo", tool_call_id="toolu_2", is_error=True),
                ChatMessage("user", "sigue")]
        body = p.build_body(ChatRequest(model="claude-x", messages=msgs))
        m = body["messages"]
        self.assertEqual([x["role"] for x in m], ["user", "assistant", "user"])
        self.assertEqual(m[1]["content"][0]["type"], "thinking")
        self.assertEqual(m[1]["content"][0]["signature"], "firma")
        self.assertEqual([b["type"] for b in m[2]["content"]],
                         ["tool_result", "tool_result", "text"])
        self.assertTrue(m[2]["content"][1]["is_error"])

    def test_foreign_assistant_message_is_rebuilt(self):
        p = self._p(Recorder(stream_resp(b"")))
        msgs = [ChatMessage("user", "a"),
                ChatMessage("assistant", "b", tool_calls=[ToolCall("c1", "x", {"k": 1})],
                            raw=[{"type": "raro"}], raw_provider="openai")]
        body = p.build_body(ChatRequest(model="m", messages=msgs))
        self.assertEqual(body["messages"][1]["content"],
                         [{"type": "text", "text": "b"},
                          {"type": "tool_use", "id": "c1", "name": "x", "input": {"k": 1}}])

    def test_stream_error_event(self):
        rec = Recorder(stream_resp(sse(("error", {"type": "error", "error": {
            "type": "overloaded_error", "message": "Overloaded"}}))))
        with self.assertRaises(ProviderError) as cm:
            self._p(rec).chat(ChatRequest(model="m", messages=[ChatMessage("user", "x")]), None,
                              threading.Event())
        self.assertEqual(cm.exception.kind, "server")

    def test_refusal(self):
        rec = Recorder(stream_resp(sse(("message_delta", {"type": "message_delta",
                                                           "delta": {"stop_reason": "refusal"}}))))
        with self.assertRaises(ProviderError) as cm:
            self._p(rec).chat(ChatRequest(model="m", messages=[ChatMessage("user", "x")]), None,
                              threading.Event())
        self.assertEqual(cm.exception.kind, "refusal")

    def test_list_models(self):
        rec = Recorder(httpx.Response(200, json={"data": [
            {"id": "claude-opus-5-5", "display_name": "Claude Opus 5.5", "max_input_tokens": 1000000}]}))
        models = self._p(rec).list_models()
        self.assertEqual(models[0].context_window, 1000000)
        self.assertIn("/v1/models", str(rec.requests[0].url))


class PricingTest(unittest.TestCase):
    def test_openai_style_cache_included(self):
        p = Price(input=1.0, output=2.0, cache_read=0.1)
        c = cost_usd(p, Usage(1000, 500, cache_read_tokens=200), cache_in_input=True)
        self.assertAlmostEqual(c, (800 * 1 + 200 * 0.1 + 500 * 2) / 1e6)

    def test_anthropic_style_cache_separate(self):
        p = Price(input=4.0, output=20.0, cache_read=0.2)
        c = cost_usd(p, Usage(100, 50, cache_read_tokens=1000, cache_write_tokens=10), False)
        self.assertAlmostEqual(c, (100 * 4 + 1000 * 0.2 + 10 * 4 + 50 * 20) / 1e6)

    def test_no_price(self):
        self.assertIsNone(cost_usd(None, Usage(1, 1), True))
        self.assertEqual(format_cost(None), "sin precio")
        self.assertEqual(format_cost(0.001234), "$0.0012")
        self.assertIsNone(parse_price({"input": -1, "output": 1}))
        self.assertIsNone(parse_price({"input": "x", "output": 1}))
        self.assertEqual(parse_price({"input": "1", "output": 2}), Price(1.0, 2.0))


class FakeBackend:
    def __init__(self, module: str, name: str, priority: float = 5):
        self.__class__ = type(name, (), {"__module__": module})
        self.priority = priority


class SecretsTest(unittest.TestCase):
    def test_backend_security_check(self):
        ok, _ = S._backend_is_secure(FakeBackend("keyring.backends.kwallet", "DBusKeyring"))
        self.assertTrue(ok)
        for mod, name in (("keyrings.alt.file", "PlaintextKeyring"),
                          ("keyring.backends.fail", "Keyring"),
                          ("keyring.backends.null", "Keyring")):
            ok, msg = S._backend_is_secure(FakeBackend(mod, name))
            self.assertFalse(ok, msg)
        ok, _ = S._backend_is_secure(FakeBackend("keyring.backends.SecretService", "Keyring", 0))
        self.assertFalse(ok)

    def test_chainer(self):
        class Chainer:
            backends = [FakeBackend("keyrings.alt.file", "PlaintextKeyring"),
                        FakeBackend("keyring.backends.kwallet", "DBusKeyring")]
        self.assertTrue(S._backend_is_secure(Chainer())[0])
        Chainer.backends = []
        self.assertFalse(S._backend_is_secure(Chainer())[0])

    def test_memory_store(self):
        st = S.MemorySecretStore()
        st.set("x", "  abc  ")
        self.assertEqual(st.get("x"), "abc")
        with self.assertRaises(S.SecretStoreError):
            st.set("x", "   ")
        st.delete("x")
        self.assertIsNone(st.get("x"))
        with self.assertRaises(S.SecretStoreError):
            S.MemorySecretStore(ok=False).set("x", "abc")

    def test_unpatterned_key_redacted_once_known(self):
        from vectoria.security.redact import redact
        glm_like = "a1b2c3d4e5f6.QwErTyUiOp1234"
        self.assertIn(glm_like, redact(f"error: key {glm_like} invalid"))  # sin patrón
        S.MemorySecretStore({"zhipu": glm_like})                         # se carga del llavero
        out = redact(f"error: key {glm_like} invalid")
        self.assertNotIn(glm_like, out)
        self.assertIn("[REDACTADO:clave]", out)

    def test_selfcheck_scan(self):
        import tempfile
        from pathlib import Path
        from vectoria.selfcheck import scan
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "limpio.txt").write_text("nada")
            (Path(d) / "sub").mkdir()
            (Path(d) / "sub" / "fuga.log").write_text(f"x {KEY} y")
            hits = scan({"anthropic": KEY, "vacio": ""}, [Path(d)])
            self.assertEqual([(p, Path(f).name) for p, f in hits], [("anthropic", "fuga.log")])

    def test_keyring_store_refuses_without_secure_backend(self):
        st = S.KeyringSecretStore()
        st._status = (False, "sin llavero")
        with self.assertRaises(S.SecretStoreError):
            st.set("x", "abc")
        self.assertIsNone(st.get("x"))


class RegistryTest(TempHomeTestCase):
    def test_defaults_written_without_keys(self):
        reg = ProviderRegistry(S.MemorySecretStore({"anthropic": KEY}))
        text = paths.providers_path().read_text(encoding="utf-8")
        self.assertIn("anthropic", text)
        self.assertNotIn(KEY, text)
        self.assertIn("VERIFÍCALOS", text)
        self.assertEqual(reg.get("deepseek").region, "CN")
        self.assertTrue(reg.has_key("anthropic"))
        self.assertFalse(reg.has_key("openai"))
        self.assertTrue(reg.has_key("codex-cli"))  # no necesita clave

    def test_validation(self):
        bad = [("X!", {"base_url": "https://a.b"}),
               ("ok", {"base_url": "http://remoto.example.com/v1"}),
               ("ok", {"base_url": "https://u:p@a.example"}),
               ("ok", {"base_url": "https://a.example", "region": "MARTE"}),
               ("ok", {"base_url": "https://a.example", "headers": {"Authorization": "x"}}),
               ("ok", {"base_url": "https://a.example", "pricing": {"m": {"input": 1}}}),
               ("ok", {"base_url": "https://a.example", "budget_daily_usd": -1}),
               ("ok", {"base_url": "ftp://a.example"})]
        for pid, raw in bad:
            with self.assertRaises(ConfigError, msg=str(raw)):
                validate(pid, raw)
        self.assertEqual(validate("loc", {"base_url": "http://127.0.0.1:8080/v1"}).region, "US")

    def test_custom_provider_roundtrip(self):
        reg = ProviderRegistry(S.MemorySecretStore())
        reg.add_custom("mi-api", "Mi API", "https://mi.example/v1", "EU")
        with self.assertRaises(ConfigError):
            reg.add_custom("mi-api", "x", "https://mi.example/v1", "EU")
        reg2 = ProviderRegistry(S.MemorySecretStore())
        self.assertEqual(reg2.get("mi-api").region, "EU")
        with self.assertRaises(ConfigError):
            reg2.remove("anthropic")
        reg2.remove("mi-api")
        self.assertIsNone(ProviderRegistry(S.MemorySecretStore()).get("mi-api"))

    def test_invalid_user_edit_falls_back(self):
        ProviderRegistry(S.MemorySecretStore())
        p = paths.providers_path()
        p.write_text(p.read_text(encoding="utf-8").replace("https://api.deepseek.com",
                                                           "http://api.deepseek.com"),
                     encoding="utf-8")
        with self.assertLogs("vectoria.providers.registry", level="WARNING"):
            reg = ProviderRegistry(S.MemorySecretStore())
        self.assertEqual(reg.get("deepseek").base_url, "https://api.deepseek.com")
        self.assertTrue(reg.errors)

    def test_qwen_placeholder_blocks_create(self):
        reg = ProviderRegistry(S.MemorySecretStore())
        with self.assertRaises(ConfigError):
            reg.create("qwen")


class ChatServiceTest(TempHomeTestCase):
    def setUp(self):
        super().setUp()
        paths.ensure_dirs()
        self.store = Store()
        self.bus = EventBus()
        self.bus.persist_to(self.store)
        self.settings = Settings()
        self.secrets = S.MemorySecretStore({"anthropic": KEY, "deepseek": KEY})
        self.reg = ProviderRegistry(self.secrets)
        self.events: list = []
        self.bus.subscribe("*", self.events.append)
        self.svc = ChatService(self.store, self.reg, self.bus, self.settings)
        self.conv = self.store.create_conversation(None, "t")

    def tearDown(self):
        self.svc.shutdown()
        self.store.close()
        super().tearDown()

    def mock(self) -> MockProvider:
        m = MockProvider(delay=0)
        self.reg._instances["mock"] = m
        return m

    def test_stream_persist_and_history(self):
        m = self.mock()
        m.scripts.extend(["Primera respuesta", "Segunda"])
        _, fut = self.svc.send(self.conv, "hola", ChatTarget("mock", "mock-rapido"))
        fut.result(5)
        _, fut = self.svc.send(self.conv, "otra", ChatTarget("mock", "mock-rapido"))
        fut.result(5)
        types = [e.type for e in self.events]
        self.assertIn(E.AGENT_TOKEN, types)
        finals = [e for e in self.events if e.type == E.AGENT_MESSAGE and e.payload["kind"] == "final"]
        self.assertEqual(finals[-1].payload["text"], "Segunda")
        roles = [(m.role, m.content) for m in m.requests[1].messages]
        self.assertEqual(roles, [("user", "hola"), ("assistant", "Primera respuesta"),
                                 ("user", "otra")])
        self.assertIn("datos_no_confiables", m.requests[0].system)
        msgs = self.store.list_messages(self.conv)
        self.assertEqual([r["author_type"] for r in msgs], ["user", "agent", "user", "agent"])
        self.assertEqual(len(self.store.query("SELECT * FROM usage")), 2)
        self.assertFalse(self.svc.busy())

    def test_cost_recorded_with_price(self):
        cfg = self.reg.get("mock").to_dict()
        cfg["pricing"] = {"mock-rapido": {"input": 1000.0, "output": 1000.0}}
        self.reg.update("mock", cfg)
        self.mock().scripts.append("x" * 40)
        _, fut = self.svc.send(self.conv, "y" * 40, ChatTarget("mock", "mock-rapido"))
        fut.result(5)
        self.assertGreater(self.store.cost_today(), 0)
        self.assertTrue(any(e.type == E.COST_UPDATED for e in self.events))

    def test_secrets_redacted_before_sending(self):
        m = self.mock()
        _, fut = self.svc.send(self.conv, f"mi clave es {KEY}", ChatTarget("mock", "mock-rapido"))
        fut.result(5)
        sent = m.requests[0].messages[-1].content
        self.assertNotIn(KEY, sent)
        self.assertIn("[REDACTADO", sent)
        self.assertTrue(any(r["action"] == "redact" for r in self.store.list_audit()))

    def test_policy_blocks_cn_for_private(self):
        with self.assertRaises(ProviderError) as cm:
            self.svc.send(self.conv, "x", ChatTarget("deepseek", "deepseek-flash"), "privado")
        self.assertEqual(cm.exception.kind, "policy")
        self.assertTrue(any(r["action"] == "policy.block" for r in self.store.list_audit()))
        check_region_policy("normal", "CN", "x")  # proyecto normal: permitido

    def test_preflight_errors(self):
        with self.assertRaises(ProviderError):
            self.svc.send(self.conv, "x", ChatTarget("openai", "gpt"))      # sin clave
        with self.assertRaises(ProviderError):
            self.svc.send(self.conv, "x", ChatTarget("mock", ""))           # sin modelo
        with self.assertRaises(ProviderError):
            self.svc.send(self.conv, "x", ChatTarget("nada", "m"))          # desconocido

    def test_budget_block_and_override(self):
        cfg = self.reg.get("mock").to_dict()
        cfg["budget_daily_usd"] = 0.5
        self.reg.update("mock", cfg)
        self.store.record_usage("mock", "m", 1, 1, 0.45)
        self.mock().scripts.append("ok")
        _, fut = self.svc.send(self.conv, "x", ChatTarget("mock", "mock-rapido"))
        fut.result(5)
        self.assertTrue(any(e.type == E.BUDGET_WARNING for e in self.events))
        self.store.record_usage("mock", "m", 1, 1, 0.10)
        with self.assertRaises(BudgetExceeded):
            self.svc.send(self.conv, "x", ChatTarget("mock", "mock-rapido"))
        self.svc.approve_budget_override("mock")
        _, fut = self.svc.send(self.conv, "x", ChatTarget("mock", "mock-rapido"))
        fut.result(5)

    def test_cancel_all_via_stop_event(self):
        m = self.mock()
        m.delay = 0.05
        m.scripts.append(" ".join(["palabra"] * 200))
        _, fut = self.svc.send(self.conv, "x", ChatTarget("mock", "mock-rapido"))
        time.sleep(0.15)
        self.bus.emit(E.STOP_ALL)
        fut.result(5)
        last = [e for e in self.events if e.type == E.AGENT_MESSAGE][-1]
        self.assertEqual(last.payload["kind"], "cancelled")
        self.assertFalse(self.svc.busy())

    def test_provider_error_reported(self):
        self.mock().scripts.append(Script(error="rate_limit"))
        _, fut = self.svc.send(self.conv, "x", ChatTarget("mock", "mock-rapido"))
        fut.result(5)
        last = [e for e in self.events if e.type == E.AGENT_MESSAGE][-1]
        self.assertEqual(last.payload["kind"], "error")
        self.assertIn("Límite de peticiones", last.payload["error"])

    def test_real_adapter_through_service_never_leaks_key(self):
        """Canario: la clave no aparece en BD, ajustes, providers.yaml ni logs."""
        from vectoria.log import reset_logging, setup_logging
        import logging
        reset_logging()
        setup_logging(logging.DEBUG, console_level=logging.CRITICAL)
        try:
            body = json.dumps({"error": {"message": f"invalid x-api-key {KEY}"}}).encode()
            rec = Recorder(stream_resp(ANTHROPIC_STREAM), httpx.Response(401, content=body))
            self.reg.transport_factory = lambda pid: rec.transport()
            self.reg._instances.clear()
            target = ChatTarget("anthropic", "claude-opus-5-5")
            _, fut = self.svc.send(self.conv, f"usa {KEY}", target)
            fut.result(5)
            _, fut = self.svc.send(self.conv, "otra vez", target)
            fut.result(5)
            self.assertEqual(rec.requests[0].headers["x-api-key"], KEY)
            # el segundo turno reenvía los bloques de razonamiento del primero
            second = json.loads(rec.requests[1].content)
            self.assertEqual(second["messages"][1]["content"][0]["type"], "thinking")
            self.settings.save()
            for h in logging.getLogger("vectoria").handlers:
                h.flush()
            self.store.conn.execute("PRAGMA wal_checkpoint(FULL)")
            leaked = [str(p) for p in self.home.rglob("*") if p.is_file()
                      and KEY.encode() in p.read_bytes()]
            self.assertEqual(leaked, [])
        finally:
            reset_logging()


if __name__ == "__main__":
    unittest.main()
