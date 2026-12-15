"""Cold starts, safe degradation and recovery using local fake responses only."""

from __future__ import annotations

import io
import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import MagicMock, patch

from mind.bootstrap import build_container
from mind.cli import main
from mind.infrastructure.config import load_config
from mind.infrastructure.similarity.ollama_embedder import OllamaSimilarityEngine
from tests.fakes import ts


def response(vector: object) -> MagicMock:
    result = MagicMock()
    result.__enter__.return_value.read.return_value = json.dumps({"embedding": vector}).encode()
    return result


class TestEmbeddingHealth(unittest.TestCase):
    def test_unavailable_health_projection_does_not_interrupt_ingestion(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"MIND_HOME": tmp}):
            cfg = Path(tmp) / "test.toml"
            cfg.write_text("[filters]\nforget_prob_l1=0\n")
            c = build_container(cfg)
            c.config.inbox_dir.mkdir()
            (c.config.inbox_dir / "one.json").write_text(
                '[{"level":"L1","content":"synthetic input"}]'
            )
            with (
                patch.object(c.store, "set_json", side_effect=sqlite3.OperationalError("busy")),
                patch("urllib.request.urlopen", side_effect=TimeoutError()),
            ):
                self.assertEqual(c.ideation.ingest_inbox(now_ms=ts(10))["accepted"], 1)
            self.assertEqual(len(c.store.list_active()), 1)
            log = "".join(p.read_text() for p in c.config.logs_dir.glob("*.jsonl"))
            self.assertIn("embedding_health", log)

    def test_cold_then_warm_and_cache(self) -> None:
        engine = OllamaSimilarityEngine(timeout_sec=2)
        with patch("urllib.request.urlopen", return_value=response([0.2, 0.5])) as request:
            self.assertEqual(engine.embed("one"), [0.2, 0.5])
            self.assertEqual(engine.embed("one"), [0.2, 0.5])
            self.assertEqual(engine.embed("two"), [0.2, 0.5])
            self.assertEqual([c.kwargs["timeout"] for c in request.call_args_list], [10, 2])

    def test_bad_vectors_trip_breaker_and_fall_back_to_text(self) -> None:
        for data in (None, [], [False], [0, 0], ["bad"], [float("nan")], [float("inf")]):
            with (
                self.subTest(data=data),
                patch("urllib.request.urlopen", return_value=response(data)) as request,
            ):
                engine = OllamaSimilarityEngine()
                self.assertIsNone(engine.embed("one"))
                self.assertIsNone(engine.embed("two"))
                self.assertEqual(request.call_count, 1)
                self.assertEqual(engine.score("same", "same"), 1)

    def test_health_survives_cli_processes_and_excludes_payload(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"MIND_HOME": tmp}):
            cfg = Path(tmp) / "test.toml"
            cfg.write_text("[similarity]\ntimeout_sec=2.0\n[filters]\nforget_prob_l1=0\n")
            c = build_container(cfg)
            inbox = c.config.inbox_dir
            inbox.mkdir()

            def health() -> dict:
                out = io.StringIO()
                with redirect_stdout(out):
                    self.assertEqual(main(["--config", str(cfg), "status"]), 0)
                return json.loads(out.getvalue())["similarity"]

            private = "synthetic-sensitive-marker"
            self.assertEqual(health()["status"], "unknown")
            (inbox / "one.json").write_text(
                json.dumps(
                    [
                        {"level": "L1", "content": private},
                        {"level": "L1", "content": private + "."},
                    ]
                )
            )
            with patch("urllib.request.urlopen", side_effect=TimeoutError(private)) as request:
                first = c.ideation.ingest_inbox(now_ms=ts(10))
                self.assertEqual(first["duplicate"], 1)
                self.assertEqual(request.call_count, 1)
                self.assertEqual(request.call_args.kwargs["timeout"], 10)
            self.assertEqual(health()["status"], "degraded")
            self.assertEqual(health()["reason"], "timeout")

            (inbox / "two.json").write_text('[{"level":"L1","content":"alternative"}]')
            with patch("urllib.request.urlopen", return_value=response([1, 0])):
                second = build_container(cfg).ideation.ingest_inbox(now_ms=ts(11))
                self.assertEqual(second["duplicate"], 1)
            self.assertEqual(health()["status"], "ok")
            events = [
                json.loads(line)
                for path in c.config.logs_dir.glob("*.jsonl")
                for line in path.read_text().splitlines()
            ]
            changes = [e for e in events if e["event_type"] == "embedding_health"]
            self.assertEqual([e["status"] for e in changes], ["degraded", "ok"])
            self.assertNotIn(private, json.dumps(changes))
            self.assertNotIn(private, json.dumps(health()))

            cfg.write_text("[similarity]\nuse_embeddings=false\n[filters]\nforget_prob_l1=0\n")
            (inbox / "three.json").write_text('[{"level":"L1","content":"other"}]')
            with patch("urllib.request.urlopen") as request:
                self.assertEqual(health()["status"], "disabled")
                self.assertEqual(
                    build_container(cfg).ideation.ingest_inbox(now_ms=ts(12))["accepted"], 1
                )
                request.assert_not_called()

    def test_bad_config(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "test.toml"
            for section, key, value in (
                ("similarity", "cold_start_timeout_sec", "nan"),
                ("similarity", "timeout_sec", "0"),
                ("dispatch", "max_l1_per_day", "-1"),
                ("dispatch", "max_l1_per_day", "0.5"),
                ("filters", "l1_idle_hours", "inf"),
                ("filters", "l1_half_life_hours", "0"),
                ("filters", "l1_half_life_hours", "-1"),
                ("filters", "l1_min_value", "nan"),
                ("filters", "l1_min_value", "false"),
                ("filters", "resonance_gap_min", "0"),
            ):
                cfg.write_text(f"[{section}]\n{key}={value}\n")
                with self.subTest(key=key), self.assertRaises(ValueError):
                    load_config(cfg)
