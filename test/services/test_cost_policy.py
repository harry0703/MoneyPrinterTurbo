"""Sprint 1: presupuesto externo 0 USD y ningún host remoto implícito.

Estos casos fijan el criterio de aceptación del Sprint 1: ninguna generación
puede iniciar una operación de pago sin consentimiento explícito. Todo se
ejecuta con endpoints locales sin red y con el cliente HTTP simulado, así que
la suite no genera solicitudes facturables.
"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.config import config
from app.services import cartoon_studio, cost_policy


class TestEndpointClassification(unittest.TestCase):
    def test_loopback_and_private_addresses_are_local(self):
        for value in (
            "http://localhost:7861/v1",
            "http://127.0.0.1:7861/v1",
            "http://[::1]:7861/v1",
            "http://192.168.1.20:7861/v1",
            "http://10.0.0.5:7861/v1",
        ):
            with self.subTest(value=value):
                self.assertEqual(cost_policy.classify_endpoint(value), cost_policy.LOCAL_ONLY)

    def test_public_host_and_named_hosts_are_remote(self):
        for value in (
            "https://api.openai.com/v1",
            "http://intranet/images",
            "http://8.8.8.8/v1",
        ):
            with self.subTest(value=value):
                self.assertEqual(cost_policy.classify_endpoint(value), cost_policy.REMOTE)

    def test_unclassifiable_values_are_unknown_not_local(self):
        for value in ("", None, "not a url", "http://"):
            with self.subTest(value=value):
                self.assertEqual(cost_policy.classify_endpoint(value), cost_policy.UNKNOWN)

    def test_local_cost_is_zero_and_remote_is_unknown(self):
        local = cost_policy.cost_for(cost_policy.LOCAL_ONLY)
        self.assertEqual(local["confirmed_usd"], 0.0)
        remote = cost_policy.cost_for(cost_policy.REMOTE)
        self.assertIsNone(remote["confirmed_usd"])
        self.assertIsNone(remote["estimated_usd"])


class TestExternalBudget(unittest.TestCase):
    def test_default_is_zero(self):
        self.assertEqual(cost_policy.external_budget_usd({}), 0.0)

    def test_invalid_budget_blocks_spending(self):
        for value in ("lots", -1, float("inf"), float("nan")):
            with self.subTest(value=value):
                with self.assertRaises(cost_policy.CostPolicyError):
                    cost_policy.external_budget_usd({"external_budget_usd": value})

    def test_numeric_budget_is_accepted(self):
        self.assertEqual(
            cost_policy.external_budget_usd({"external_budget_usd": 0}), 0.0
        )
        self.assertEqual(
            cost_policy.external_budget_usd({"external_budget_usd": 5}), 5.0
        )


class TestRemoteAuthorization(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.log = Path(self.directory.name) / "cost" / "authorizations.jsonl"

    def test_local_endpoint_passes_without_authorization_or_log(self):
        record = cost_policy.require_remote_authorization(
            "cartoon_image",
            "http://127.0.0.1:7861/v1",
            authorized=False,
            app_config={"external_budget_usd": 0},
            log_path=self.log,
        )
        self.assertEqual(record["classification"], cost_policy.LOCAL_ONLY)
        self.assertEqual(record["cost"]["confirmed_usd"], 0.0)
        self.assertFalse(self.log.exists())

    def test_remote_endpoint_requires_explicit_authorization(self):
        with self.assertRaises(cost_policy.CostPolicyError) as caught:
            cost_policy.require_remote_authorization(
                "cartoon_image",
                "https://api.openai.com/v1",
                authorized=False,
                app_config={"external_budget_usd": 5},
                log_path=self.log,
            )
        self.assertIn("remoto", str(caught.exception))
        self.assertFalse(self.log.exists())

    def test_zero_budget_blocks_authorized_remote_endpoint(self):
        with self.assertRaises(cost_policy.CostPolicyError) as caught:
            cost_policy.require_remote_authorization(
                "cartoon_image",
                "https://api.openai.com/v1",
                authorized=True,
                app_config={"external_budget_usd": 0},
                log_path=self.log,
            )
        self.assertIn("presupuesto", str(caught.exception).lower())
        self.assertFalse(self.log.exists())

    def test_unknown_endpoint_is_rejected_even_when_authorized(self):
        with self.assertRaises(cost_policy.CostPolicyError):
            cost_policy.require_remote_authorization(
                "cartoon_image",
                "not a url",
                authorized=True,
                app_config={"external_budget_usd": 5},
                log_path=self.log,
            )
        self.assertFalse(self.log.exists())

    def test_authorized_remote_endpoint_is_recorded(self):
        record = cost_policy.require_remote_authorization(
            "cartoon_image",
            "https://api.openai.com/v1",
            authorized=True,
            app_config={"external_budget_usd": 2.5},
            log_path=self.log,
        )
        self.assertTrue(record["authorized"])
        self.assertIsNone(record["cost"]["confirmed_usd"])
        lines = self.log.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 1)
        stored = json.loads(lines[0])
        self.assertEqual(stored["endpoint"], "https://api.openai.com/v1")
        self.assertEqual(stored["budget_usd"], 2.5)
        # Two authorizations append, never overwrite the audit trail.
        cost_policy.require_remote_authorization(
            "cartoon_image",
            "https://api.openai.com/v1",
            authorized=True,
            app_config={"external_budget_usd": 2.5},
            log_path=self.log,
        )
        self.assertEqual(len(self.log.read_text(encoding="utf-8").splitlines()), 2)


class TestCartoonImageSpending(unittest.TestCase):
    def _storyboard(self):
        from test.services.test_cartoon_studio import manifest

        return cartoon_studio.parse_storyboard(manifest())

    def _local_config(self):
        return patch.dict(
            config.app,
            {
                "openai_image_base_url": "http://127.0.0.1:7861/v1",
                "openai_image_model": "local-test-model",
            },
        )

    def test_remote_endpoint_is_blocked_before_any_image_request(self):
        calls = []

        def request(prompt, aspect, save_dir):
            calls.append(prompt)
            raise AssertionError("el endpoint remoto no debe alcanzarse")

        with patch.dict(
            config.app,
            {
                "openai_image_base_url": "https://img.example.com/v1",
                "openai_image_model": "paid-model",
            },
        ), patch.dict(config.app, {"external_budget_usd": 0}):
            with tempfile.TemporaryDirectory() as temporary:
                with self.assertRaises(cost_policy.CostPolicyError):
                    cartoon_studio.generate_scene_images(
                        temporary, self._storyboard(), request_image=request
                    )
        self.assertEqual(calls, [])

    def test_fully_cached_project_renders_with_a_blocked_endpoint(self):
        calls = []

        def request(prompt, aspect, save_dir):
            calls.append(prompt)
            save_dir.mkdir(parents=True, exist_ok=True)
            path = save_dir / f"frame-{len(calls)}.png"
            path.write_bytes(b"not-a-real-png")
            return str(path), 32, 32

        with tempfile.TemporaryDirectory() as temporary:
            with self._local_config():
                cartoon_studio.generate_scene_images(
                    temporary, self._storyboard(), request_image=request
                )
            # The frames are already cached: a remote endpoint must not block
            # reuse, because nothing would be spent.
            with patch.dict(
                config.app,
                {
                    "openai_image_base_url": "https://img.example.com/v1",
                    "openai_image_model": "paid-model",
                    "external_budget_usd": 0,
                },
            ):
                records = cartoon_studio.generate_scene_images(
                    temporary, self._storyboard(), request_image=request
                )
        self.assertEqual([record["status"] for record in records], ["reused", "reused"])
        self.assertEqual(len(calls), 2)

    def test_local_endpoint_generates_without_authorization(self):
        calls = []

        def request(prompt, aspect, save_dir):
            calls.append(prompt)
            save_dir.mkdir(parents=True, exist_ok=True)
            path = save_dir / f"frame-{len(calls)}.png"
            path.write_bytes(b"not-a-real-png")
            return str(path), 32, 32

        with self._local_config(), tempfile.TemporaryDirectory() as temporary:
            records = cartoon_studio.generate_scene_images(
                temporary, self._storyboard(), request_image=request
            )
        self.assertEqual([record["status"] for record in records], ["generated", "generated"])

    def test_summary_reports_unconfigured_endpoint_without_raising(self):
        with patch.dict(
            config.app,
            {"openai_image_base_url": "", "openai_image_model": ""},
        ):
            summary = cartoon_studio.image_cost_summary()
        self.assertFalse(summary["configured"])
        self.assertEqual(summary["classification"], cost_policy.UNKNOWN)

    def test_summary_reports_local_endpoint_and_budget(self):
        with self._local_config():
            summary = cartoon_studio.image_cost_summary()
        self.assertTrue(summary["configured"])
        self.assertEqual(summary["classification"], cost_policy.LOCAL_ONLY)
        self.assertEqual(summary["cost"]["confirmed_usd"], 0.0)


class TestRenderJobOptions(unittest.TestCase):
    """La cola de render no puede perder ni inventar la autorización."""

    def test_flag_defaults_to_blocked(self):
        from app.services.cartoon_studio_jobs import RenderJobManager

        options = RenderJobManager._validate_options({})
        self.assertIs(options["allow_remote_images"], False)

    def test_flag_is_preserved_when_authorized(self):
        from app.services.cartoon_studio_jobs import RenderJobManager

        options = RenderJobManager._validate_options({"allow_remote_images": True})
        self.assertIs(options["allow_remote_images"], True)

    def test_non_boolean_flag_is_rejected(self):
        from app.services.cartoon_studio_jobs import RenderJobManager
        from app.services.cartoon_studio_workspace import StudioError

        for value in ("yes", 1, None):
            with self.subTest(value=value):
                with self.assertRaises(StudioError):
                    RenderJobManager._validate_options({"allow_remote_images": value})


if __name__ == "__main__":
    unittest.main()
