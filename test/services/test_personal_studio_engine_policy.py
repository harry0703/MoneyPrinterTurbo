"""Regresión del Sprint 1: modo local gratuito y recuperación de trabajos.

La política exige que ninguna generación cambie de un motor local a uno remoto
sin autorización explícita. Estos casos fijan ese contrato y la recuperación de
trabajos interrumpidos por un reinicio.
"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.services.personal_studio import engines, jobs
from app.services.personal_studio.security import StudioError, atomic_json


class TestEnginePolicy(unittest.TestCase):
    def _resolve(self, requested="auto", profile=None, *, allow_remote=False):
        return engines.resolve_engine(
            requested, profile, allow_remote=allow_remote
        )

    def test_auto_uses_local_engine_when_available(self):
        with patch.object(engines, "openvoice_available", return_value=(True, "listo")):
            self.assertEqual(
                self._resolve(profile={"id": "v1"}), "openvoice_melotts"
            )

    def test_auto_refuses_silent_remote_fallback(self):
        with patch.object(engines, "openvoice_available", return_value=(False, "falta")), \
             patch.object(engines, "piper_binary", return_value=None), \
             patch.object(engines, "piper_model", return_value=None):
            with self.assertRaises(StudioError) as caught:
                self._resolve(profile={"id": "v1"})
        self.assertIn("local gratuito", str(caught.exception))

    def test_auto_uses_remote_only_with_authorization(self):
        with patch.object(engines, "openvoice_available", return_value=(False, "falta")), \
             patch.object(engines, "piper_binary", return_value=None), \
             patch.object(engines, "piper_model", return_value=None):
            self.assertEqual(
                self._resolve(profile={"id": "v1"}, allow_remote=True), "edge_tts"
            )

    def test_explicit_remote_requires_authorization(self):
        with self.assertRaises(StudioError) as caught:
            self._resolve("edge_tts")
        self.assertIn("remoto", str(caught.exception))
        self.assertEqual(self._resolve("edge_tts", allow_remote=True), "edge_tts")

    def test_unknown_engine_is_rejected(self):
        with self.assertRaises(StudioError):
            self._resolve("openai_tts")

    def test_cost_separates_local_from_remote(self):
        self.assertEqual(engines.engine_cost("openvoice_melotts")["kind"], "local")
        self.assertEqual(engines.engine_cost("piper")["confirmed_usd"], 0.0)
        remote = engines.engine_cost("edge_tts")
        self.assertEqual(remote["kind"], "remote")
        self.assertIsNone(remote["confirmed_usd"])


class TestJobRecovery(unittest.TestCase):
    def test_interrupted_job_is_marked_failed_not_completed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            atomic_json(
                root / "jobs.json",
                {
                    "schema_version": 1,
                    "jobs": [
                        {
                            "id": "j_interrupted",
                            "project_id": "p1",
                            "state": jobs.RUNNING,
                            "stage": "narracion",
                            "progress": 0.4,
                            "created_at": 1.0,
                        },
                        {
                            "id": "j_done",
                            "project_id": "p2",
                            "state": jobs.COMPLETED,
                            "stage": "listo",
                            "progress": 1.0,
                            "created_at": 2.0,
                        },
                    ],
                },
            )
            manager = jobs.StudioJobManager(root, build=lambda *a, **k: {})
            try:
                recovered = manager.get("j_interrupted")
                self.assertEqual(recovered["state"], jobs.FAILED)
                self.assertEqual(recovered["stage"], "interrumpido")
                self.assertTrue(recovered["recovered"])
                self.assertEqual(manager.get("j_done")["state"], jobs.COMPLETED)
                persisted = json.loads((root / "jobs.json").read_text(encoding="utf-8"))
                states = {item["id"]: item["state"] for item in persisted["jobs"]}
                self.assertEqual(states["j_interrupted"], jobs.FAILED)
            finally:
                manager.shutdown(wait=False)


if __name__ == "__main__":
    unittest.main()
