import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from tensorust import TensorustError

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from app.config import config
from app.services import llm, tensorust_router


class FakeRouter:
    """Stands in for tensorust.Router; records route and usage calls."""

    instances = []

    def __init__(self, api_key=None, timeout=None, decisions=None):
        self.has_key = bool(api_key)
        self.timeout = timeout
        self.routes = []
        self.usage = []
        self.decisions = list(decisions or [])
        FakeRouter.instances.append(self)

    def route(self, messages, models=None, *, baseline=None):
        self.routes.append(
            {"messages": messages, "models": models, "baseline": baseline}
        )
        decision = self.decisions.pop(0)
        if isinstance(decision, Exception):
            raise decision
        return decision

    def report_usage(self, decision_id, input_tokens, output_tokens):
        self.usage.append((decision_id, input_tokens, output_tokens))


def _decision(requested_model):
    return {
        "decision_id": "dec_test",
        "model": requested_model,
        "requested_model": requested_model,
        "baseline": "openai/gpt-5.4",
        "est_savings_usd": 0.0042,
    }


class TestTensorustRouter(unittest.TestCase):
    def setUp(self):
        self.original_app_config = dict(config.app)
        config.app.update(
            {
                "llm_provider": "openai",
                "openai_api_key": "openai-key",
                "openai_base_url": "",
                "openai_model_name": "gpt-5.4",
                "deepseek_api_key": "deepseek-key",
                "deepseek_base_url": "",
                "deepseek_model_name": "",
                "tensorust_router_models": ["deepseek:deepseek-v4-flash"],
                "tensorust_router_api_key": "",
            }
        )
        FakeRouter.instances = []
        self.clients = []

    def tearDown(self):
        config.app.clear()
        config.app.update(self.original_app_config)

    def _use_router(self, *decisions):
        def factory(api_key=None, timeout=None):
            return FakeRouter(api_key=api_key, timeout=timeout, decisions=decisions)

        return patch("tensorust.Router", side_effect=factory)

    def _fake_openai(self, **client_kwargs):
        calls = []

        def create(**kwargs):
            calls.append(kwargs)
            message = types.SimpleNamespace(content="routed answer")
            usage = types.SimpleNamespace(prompt_tokens=120, completion_tokens=80)
            return types.SimpleNamespace(
                choices=[types.SimpleNamespace(message=message)], usage=usage
            )

        client = types.SimpleNamespace(
            chat=types.SimpleNamespace(completions=types.SimpleNamespace(create=create))
        )

        def factory(**kwargs):
            self.clients.append(kwargs)
            return client

        return calls, factory

    def _generate(self, prompt="Write a script about tides"):
        calls, factory = self._fake_openai()
        with (
            patch.object(llm, "OpenAI", side_effect=factory),
            patch.object(llm, "ChatCompletion", types.SimpleNamespace),
        ):
            return llm._generate_response(prompt), calls

    def test_off_by_default(self):
        config.app["tensorust_router_models"] = []
        with self._use_router():
            result, calls = self._generate()

        self.assertEqual(result, "routed answer")
        self.assertEqual(FakeRouter.instances, [])
        self.assertEqual(calls[0]["model"], "gpt-5.4")
        self.assertEqual(self.clients[0]["api_key"], "openai-key")

    def test_sends_the_request_to_the_chosen_candidate(self):
        with self._use_router(_decision("deepseek-v4-flash")):
            result, calls = self._generate("Write a script about tides")

        self.assertEqual(result, "routed answer")
        router = FakeRouter.instances[0]
        self.assertEqual(router.routes[0]["models"], ["gpt-5.4", "deepseek-v4-flash"])
        self.assertEqual(router.routes[0]["baseline"], "gpt-5.4")
        self.assertEqual(
            router.routes[0]["messages"],
            [{"role": "user", "content": "Write a script about tides"}],
        )
        self.assertEqual(calls[0]["model"], "deepseek-v4-flash")
        self.assertEqual(self.clients[0]["api_key"], "deepseek-key")
        self.assertEqual(self.clients[0]["base_url"], "https://api.deepseek.com")
        # the configured provider is untouched for the next request
        self.assertEqual(config.app["llm_provider"], "openai")
        # keyless demo: nothing to bill, so no usage report
        self.assertEqual(router.usage, [])

    def test_reports_token_usage_with_a_key(self):
        config.app["tensorust_router_api_key"] = "router-key"
        with self._use_router(_decision("deepseek-v4-flash")):
            self._generate()

        self.assertEqual(FakeRouter.instances[0].usage, [("dec_test", 120, 80)])

    def test_keeping_the_configured_model_still_reports_usage(self):
        config.app["tensorust_router_api_key"] = "router-key"
        with self._use_router(_decision("gpt-5.4")):
            _, calls = self._generate()

        self.assertEqual(calls[0]["model"], "gpt-5.4")
        self.assertEqual(self.clients[0]["api_key"], "openai-key")
        self.assertEqual(FakeRouter.instances[0].usage, [("dec_test", 120, 80)])

    def test_router_error_keeps_the_configured_provider(self):
        with self._use_router(TensorustError("router.tensorust.com unreachable")):
            result, calls = self._generate()

        self.assertEqual(result, "routed answer")
        self.assertEqual(calls[0]["model"], "gpt-5.4")
        self.assertEqual(self.clients[0]["api_key"], "openai-key")

    def test_unknown_configured_model_is_compared_against_the_first_other_candidate(
        self,
    ):
        config.app["openai_model_name"] = "my-finetune"
        unknown = TensorustError("unknown baseline model: my-finetune", status=400)
        with self._use_router(unknown, _decision("deepseek-v4-flash")):
            _, calls = self._generate()

        routes = FakeRouter.instances[0].routes
        self.assertEqual(
            [r["baseline"] for r in routes], ["my-finetune", "deepseek-v4-flash"]
        )
        self.assertEqual(calls[0]["model"], "deepseek-v4-flash")

    def test_connection_test_checks_the_configured_provider(self):
        with self._use_router(_decision("deepseek-v4-flash")):
            calls, factory = self._fake_openai()
            with (
                patch.object(llm, "OpenAI", side_effect=factory),
                patch.object(llm, "ChatCompletion", types.SimpleNamespace),
            ):
                ok, _, _ = llm.test_connection()

        self.assertTrue(ok)
        self.assertEqual(FakeRouter.instances, [])
        self.assertEqual(calls[0]["model"], "gpt-5.4")

    def test_parse_candidates_skips_malformed_entries_and_unknown_providers(self):
        self.assertEqual(
            tensorust_router.parse_candidates(
                [
                    "deepseek:deepseek-v4-flash",
                    "no-colon",
                    "nope:model",
                    "openai:",
                    " OpenAI : gpt-5.4-mini ",
                    "deepseek:deepseek-v4-flash",
                ]
            ),
            [("deepseek", "deepseek-v4-flash"), ("openai", "gpt-5.4-mini")],
        )
        self.assertEqual(
            tensorust_router.parse_candidates("groq:openai/gpt-oss-120b"),
            [("groq", "openai/gpt-oss-120b")],
        )
        self.assertEqual(tensorust_router.parse_candidates(None), [])


if __name__ == "__main__":
    unittest.main()
