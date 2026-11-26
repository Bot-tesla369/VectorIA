"""Contratos propios de proveedor (T-025 listado de Qwen, T-026 herramientas de Kimi).

Sin red. Las respuestas se reconstruyen a partir de los campos que describe la documentación
oficial (consultada el 2026-11-25); no son grabaciones de una cuenta real.

- https://docs.modelstudio.console.alibabacloud.com/en/model-studio/list-models
- https://platform.kimi.ai/docs/guide/use-kimi-api-to-complete-tool-calls
- https://platform.kimi.ai/docs/guide/use-thinking-models
"""
from __future__ import annotations

import json
import threading
import unittest

import httpx

from helpers import TempHomeTestCase
from test_providers import KEY, OPENAI_TEXT, Recorder, sse, stream_resp

from vectoria import paths
from vectoria.agents.definition import AgentRepository
from vectoria.agents.skills import SkillRepository
from vectoria.chat import ChatService
from vectoria.config import Settings
from vectoria.events import EventBus
from vectoria.providers.base import ProviderError
from vectoria.providers.openai_compat import OpenAICompatProvider
from vectoria.providers.registry import ConfigError, ProviderRegistry, validate
from vectoria.security.secrets import MemorySecretStore
from vectoria.store import Store

WORKSPACE = "ws-ficticio.ap-southeast-1.maas.aliyuncs.com"
THOUGHT = ("Necesito leer ", "el recuerdo antes.")

KIMI_TOOL = sse(
    (None, {"choices": [{"delta": {"role": "assistant", "reasoning_content": THOUGHT[0]}}]}),
    (None, {"choices": [{"delta": {"reasoning_content": THOUGHT[1]}}]}),
    (None, {"choices": [{"delta": {"tool_calls": [
        {"index": 0, "id": "recall:0", "type": "function",
         "function": {"name": "recall", "arguments": "{\"na"}}]}}]}),
    (None, {"choices": [{"delta": {"tool_calls": [
        {"index": 0, "function": {"arguments": "me\": \"nota\"}"}}]}}]}),
    (None, {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]}),
    (None, "[DONE]"),
)


def qwen_page(ids: list[str], total: int, page: int) -> httpx.Response:
    return httpx.Response(200, json={
        "code": None, "message": None, "success": True, "request_id": "r",
        "output": {"total": total, "page_no": page, "page_size": 100, "models": [
            {"model": i, "name": i.upper(), "model_info": {"context_window": 131072},
             "prices": [{"range_name": "Default", "prices": [{"type": "input_token",
                                                              "price": "2"}]}]}
            for i in ids]}})


class RegistryCase(TempHomeTestCase):
    def setUp(self):
        super().setUp()
        paths.ensure_dirs()
        self.secrets = MemorySecretStore({"qwen": KEY, "moonshot": KEY, "zhipu": KEY,
                                          "openai": KEY})
        self.rec: Recorder | None = None
        self.registry = ProviderRegistry(self.secrets,
                                         transport_factory=lambda _pid: self.rec.transport())

    def provider(self, pid: str, *responses, base_url: str | None = None):
        self.rec = Recorder(*responses)
        if base_url:
            raw = self.registry.get(pid).to_dict()
            raw["base_url"] = base_url
            self.registry.update(pid, raw)
        return self.registry.create(pid)

    def qwen(self, *responses):
        return self.provider("qwen", *responses,
                             base_url=f"https://{WORKSPACE}/compatible-mode/v1")


class QwenListTest(RegistryCase):
    def test_uses_documented_route_and_shape_on_the_same_host(self):
        p = self.qwen(qwen_page(["qwen4-max", "qwen3.6-plus"], 3, 1),
                      qwen_page(["qwen-z"], 3, 2))
        models = p.list_models()
        self.assertEqual([m.id for m in models], ["qwen-z", "qwen3.6-plus", "qwen4-max"])
        self.assertEqual(models[-1].name, "QWEN4-MAX")
        self.assertEqual(models[-1].context_window, 131072)
        self.assertIsNone(models[-1].input_price)        # moneda sin declarar: no se inventa
        urls = [r.url for r in self.rec.requests]
        self.assertEqual([(u.host, u.path) for u in urls], [(WORKSPACE, "/api/v1/models")] * 2)
        self.assertEqual([u.params["page_no"] for u in urls], ["1", "2"])
        self.assertTrue(all(r.headers["authorization"] == f"Bearer {KEY}"
                            for r in self.rec.requests))

    def test_stops_when_a_page_brings_nothing_new(self):
        p = self.qwen(qwen_page(["a"], 99, 1))            # el Recorder repite la última
        self.assertEqual([m.id for m in p.list_models()], ["a"])
        self.assertEqual(len(self.rec.requests), 2)

    def test_connection_succeeds_with_documented_listing(self):
        ok, msg = self.qwen(qwen_page(["a"], 1, 1)).test_connection()
        self.assertTrue(ok, msg)

    def test_unknown_shape_or_failure_is_explicit(self):
        for body in ({"data": [{"id": "x"}]}, {"success": False, "message": "no disponible"}):
            p = self.qwen(httpx.Response(200, json=body))
            with self.assertRaises(ProviderError) as ctx:
                p.list_models()
            self.assertEqual(ctx.exception.kind, "bad_request")

    def test_bad_key_is_still_reported_as_auth(self):
        p = self.qwen(httpx.Response(401, json={"message": "no"}))
        with self.assertRaises(ProviderError) as ctx:
            p.list_models()
        self.assertEqual(ctx.exception.kind, "auth")

    def test_unsupported_listing_does_not_blame_the_key(self):
        """GLM: su listado no está confirmado."""
        p = self.provider("zhipu", httpx.Response(404, json={"error": {"message": "x"}}))
        with self.assertRaises(ProviderError) as ctx:
            p.list_models()
        self.assertEqual(ctx.exception.kind, "not_found")
        self.assertIn("a mano", ctx.exception.user_message())
        self.assertIn("no indica un problema con la clave", ctx.exception.user_message())

    def test_other_providers_keep_openai_listing(self):
        p = self.provider("openai", httpx.Response(200, json={"data": [{"id": "gpt-x"}]}))
        self.assertEqual([m.id for m in p.list_models()], ["gpt-x"])
        self.assertEqual(self.rec.requests[0].url.path, "/v1/models")


class RegistryFlagsTest(RegistryCase):
    def test_defaults_survive_an_older_file_and_a_reload(self):
        paths.providers_path().write_text("providers:\n  qwen:\n    region: CN\n")
        self.registry.load()
        self.assertEqual(self.registry.get("qwen").models_api, "dashscope")
        self.assertTrue(self.registry.get("moonshot").replay_reasoning)
        self.assertFalse(self.registry.get("openai").replay_reasoning)

    def test_user_can_override_a_builtin_flag(self):
        for pid, key, value in (("qwen", "models_api", "openai"),
                                ("moonshot", "replay_reasoning", False)):
            raw = self.registry.get(pid).to_dict()
            raw[key] = value
            self.registry.update(pid, raw)
            self.registry.load()
            self.assertEqual(getattr(self.registry.get(pid), key), value)

    def test_invalid_listing_style_rejected(self):
        with self.assertRaises(ConfigError):
            validate("x1", {"base_url": "https://a.example/v1", "region": "US",
                            "models_api": "https://otro.example"})


class KimiToolLoopTest(RegistryCase):
    def setUp(self):
        super().setUp()
        self.store = Store()
        agents, skills = AgentRepository(), SkillRepository()
        agents.ensure_defaults()
        skills.ensure_defaults()
        self.chat = ChatService(self.store, self.registry, EventBus(), Settings(),
                                agents=agents, skills=skills)

    def tearDown(self):
        self.chat.shutdown()
        self.store.close()
        super().tearDown()

    def run_loop(self, pid: str, *responses, model="kimi-k3.1-pro", fallback=()):
        self.rec = Recorder(*responses)
        a = self.chat.agents.get("asistente")
        a.provider, a.model, a.fallback = pid, model, list(fallback)
        a.tools = ["recall"]
        conv = self.store.create_conversation(None, "c")
        _, fut = self.chat.send(conv, "lee la nota", self.chat.target_for(a))
        fut.result(10)
        return conv

    def assistant(self, i: int) -> dict:
        return [m for m in self.rec.body(i)["messages"] if m["role"] == "assistant"][0]

    def test_second_request_returns_the_assistant_message_complete(self):
        self.run_loop("moonshot", stream_resp(KIMI_TOOL), stream_resp(OPENAI_TEXT))
        messages = self.rec.body(1)["messages"]
        self.assertEqual([m["role"] for m in messages], ["system", "user", "assistant", "tool"])
        msg = self.assistant(1)
        self.assertEqual(msg["reasoning_content"], "".join(THOUGHT))
        self.assertEqual(msg["content"], "")
        self.assertEqual(msg["tool_calls"][0]["id"], "recall:0")
        self.assertEqual(json.loads(msg["tool_calls"][0]["function"]["arguments"]),
                         {"name": "nota"})
        self.assertEqual(messages[-1]["tool_call_id"], "recall:0")

    def test_reasoning_is_not_persisted(self):
        self.run_loop("moonshot", stream_resp(KIMI_TOOL), stream_resp(KIMI_TOOL),
                      stream_resp(OPENAI_TEXT))
        final = sse((None, {"choices": [{"delta": {"reasoning_content": THOUGHT[1]}}]}),
                    (None, {"choices": [{"delta": {"content": "fin"},
                                         "finish_reason": "stop"}]}), (None, "[DONE]"))
        self.run_loop("moonshot", stream_resp(final))
        dump = "".join(self.store.conn.iterdump())
        for piece in THOUGHT:
            self.assertNotIn(piece, dump)

    def test_other_providers_do_not_receive_it(self):
        self.run_loop("openai", stream_resp(KIMI_TOOL), stream_resp(OPENAI_TEXT), model="m")
        self.assertNotIn("reasoning_content", self.assistant(1))

    def test_never_replayed_to_a_fallback(self):
        self.run_loop("moonshot", stream_resp(KIMI_TOOL),
                      httpx.Response(401, json={"error": {"message": "x"}}),
                      stream_resp(OPENAI_TEXT), fallback=["openai/m"])
        self.assertEqual(self.rec.requests[2].url.host, "api.openai.com")
        self.assertNotIn("reasoning_content", self.assistant(2))
        self.assertNotIn(THOUGHT[0], self.rec.requests[2].content.decode())

    def test_not_replayed_to_another_model_of_the_same_provider(self):
        self.run_loop("moonshot", stream_resp(KIMI_TOOL),
                      httpx.Response(404, json={"error": {"message": "x"}}),
                      stream_resp(OPENAI_TEXT), fallback=["moonshot/kimi-k3"])
        self.assertEqual(self.rec.body(2)["model"], "kimi-k3")
        self.assertNotIn("reasoning_content", self.assistant(2))


if __name__ == "__main__":
    unittest.main()
