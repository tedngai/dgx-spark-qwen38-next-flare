"""Offline unit tests for the Flare harness. No network, GPU, Docker or inference."""

import io
import json
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import benchmark
import common
import host_memory
import prompts
import summarize


def sse(events):
    """Encode dicts as raw SSE byte lines, including comments and [DONE]."""
    lines = [b": keepalive\n", b"\n"]
    for event in events:
        lines.append(b"data: " + json.dumps(event).encode() + b"\n")
        lines.append(b"\n")
    lines.append(b"data: [DONE]\n")
    return lines


class FakeClock:
    def __init__(self):
        self.value = 0.0

    def __call__(self):
        self.value += 0.1
        return self.value


class CommonTests(unittest.TestCase):
    def test_label_validation(self):
        self.assertEqual(common.label("short-c1_cold"), "short-c1_cold")
        for bad in ("", "-leading", "with space", "x" * 81, "semi;colon"):
            with self.assertRaises(ValueError):
                common.label(bad)

    def test_scrub_redacts_keys_and_tokens(self):
        value = {"api_key": "secret", "nested": [{"HF_TOKEN": "hf_" + "a" * 20}], "keep": 1}
        self.assertEqual(common.scrub(value), {"api_key": "[REDACTED]",
                                               "nested": [{"HF_TOKEN": "[REDACTED]"}], "keep": 1})

    def test_write_json_is_exclusive(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "report.json"
            common.write_json(path, {"a": 1})
            with self.assertRaises(FileExistsError):
                common.write_json(path, {"a": 2})
            self.assertEqual(json.loads(path.read_text()), {"a": 1})

    def test_percentile(self):
        self.assertEqual(common.percentile([1, 2, 3, 4], 0.5), 2.5)
        self.assertEqual(common.percentile([5], 0.95), 5)
        self.assertIsNone(common.percentile([], 0.5))

    def test_check_budget(self):
        config = {"status": "ready", "max_concurrency": 4, "context_length": 1000}
        common.check_budget(config, 4, 500, 400)
        with self.assertRaises(ValueError):
            common.check_budget(config, 5, 500, 400)
        with self.assertRaises(ValueError):
            common.check_budget(config, 1, 900, 200)
        with self.assertRaises(ValueError):
            common.check_budget({**config, "status": "unhealthy"}, 1, 10, 10)
        with self.assertRaises(ValueError):
            common.check_budget({**config, "max_concurrency": None}, 1, 10, 10)


class StreamTests(unittest.TestCase):
    def test_consume_stream_uses_usage_not_event_count(self):
        clock = FakeClock()
        lines = sse([
            {"choices": [{"delta": {"role": "assistant"}}]},
            {"choices": [{"delta": {"content": ""}}]},
            {"choices": [{"delta": {"content": "Hello "}}],
             "usage": {"prompt_tokens": 10, "completion_tokens": 1}},
            {"choices": [{"delta": {"content": "world"}}],
             "usage": {"prompt_tokens": 10, "completion_tokens": 4}},
            {"choices": [], "usage": {"prompt_tokens": 10, "completion_tokens": 5,
                                      "prompt_tokens_details": {"cached_tokens": 8}}},
        ])
        result = benchmark.consume_stream(lines, 0.0, clock=clock)
        self.assertEqual(result["completion_tokens"], 5)
        self.assertEqual(result["cached_tokens"], 8)
        self.assertEqual(result["text"], "Hello world")
        self.assertGreater(result["ttft_seconds"], 0)
        self.assertIsNotNone(result["decode_tokens_per_second_estimate"])

    def test_consume_stream_requires_usage(self):
        lines = sse([{"choices": [{"delta": {"content": "hi"}}]}])
        with self.assertRaises(RuntimeError):
            benchmark.consume_stream(lines, 0.0, clock=FakeClock())

    def test_stream_error_event_is_fatal(self):
        lines = sse([{"error": {"message": "admission exhausted"}}])
        with self.assertRaises(RuntimeError):
            benchmark.consume_stream(lines, 0.0, clock=FakeClock())

    def test_no_text_is_fatal(self):
        lines = sse([{"choices": [{"delta": {"role": "assistant"}}],
                      "usage": {"prompt_tokens": 1, "completion_tokens": 1}}])
        with self.assertRaises(RuntimeError):
            benchmark.consume_stream(lines, 0.0, clock=FakeClock())


class BoundedTokenCountTests(unittest.TestCase):
    class Rejecting:
        def __init__(self, detail):
            self.detail = detail

        def token_count(self, text):
            raise urllib.error.HTTPError("u", 400, f"Bad Request: {self.detail}", {}, None)

    def test_context_overflow_counts_as_above_any_target(self):
        count = benchmark.bounded_token_count(self.Rejecting("prompt exceeds model context"), "x")
        self.assertGreater(count, 1 << 20)

    def test_other_http_errors_still_raise(self):
        with self.assertRaises(urllib.error.HTTPError):
            benchmark.bounded_token_count(self.Rejecting("something else"), "x")

    def test_fit_backs_off_from_an_over_context_probe(self):
        class Capped:
            def __init__(self):
                self.calls = 0

            def token_count(self, text):
                self.calls += 1
                if len(text.split()) > 400:
                    raise urllib.error.HTTPError(
                        "u", 400, "Bad Request: prompt exceeds model context", {}, None)
                return len(text.split())

        capped = Capped()
        fitted = prompts.fit_text(lambda t: benchmark.bounded_token_count(capped, t),
                                  300, "m-1", ())
        self.assertLessEqual(fitted["tokens"], 300)
        self.assertGreater(fitted["tokens"], 200)


class PromptTests(unittest.TestCase):
    @staticmethod
    def count(text):
        return len(text.split())

    def test_fit_never_exceeds_target_and_is_close(self):
        for target in (50, 500, 3000):
            fitted = prompts.fit_text(self.count, target, "m-1", ())
            self.assertLessEqual(fitted["tokens"], target)
            self.assertGreaterEqual(fitted["tokens"], target - 40)

    def test_fit_refuses_a_target_below_the_preamble(self):
        with self.assertRaises(ValueError):
            prompts.fit_text(self.count, 5, "m-1", ())

    def test_fit_is_deterministic(self):
        first = prompts.fit_text(self.count, 800, "m-1", ())
        second = prompts.fit_text(self.count, 800, "m-1", ())
        self.assertEqual(first["text"], second["text"])

    def test_codes_appear_once_each_and_at_depth(self):
        codes = ("AAA-111", "BBB-222", "CCC-333")
        fitted = prompts.fit_text(self.count, 400, "m-9", codes)
        for code in codes:
            self.assertEqual(fitted["text"].count(code), 1)
        positions = [fitted["text"].index(code) / len(fitted["text"]) for code in codes]
        self.assertEqual(positions, sorted(positions))
        self.assertLess(positions[0], positions[-1])
        self.assertIn("list every ACCESS CODE", fitted["text"])

    def test_build_prompts_are_distinct(self):
        built = prompts.build_prompts(self.count, 200, 3, "set-a", 7, "retrieval")
        self.assertEqual(len({row["sha256"] for row in built}), 3)
        self.assertTrue(all(row["expected_codes"] for row in built))
        decode = prompts.build_prompts(self.count, 100, 1, "set-a", 7, "decode")
        self.assertEqual(decode[0]["expected_codes"], [])


class ScheduleTests(unittest.TestCase):
    def test_offsets(self):
        self.assertEqual(benchmark.planned_arrival_offsets(3, 0.5, 10), [0.0, 0.5, 1.0])
        with self.assertRaises(ValueError):
            benchmark.planned_arrival_offsets(0, 0, 10)
        with self.assertRaises(ValueError):
            benchmark.planned_arrival_offsets(3, 10, 5)
        with self.assertRaises(ValueError):
            benchmark.planned_arrival_offsets(1, -1, 5)

    def test_wait_for_arrival_slot(self):
        slept = []
        offset = benchmark.wait_for_arrival_slot(10.0, 2.0, clock=lambda: 10.5,
                                                 sleeper=slept.append)
        self.assertEqual(slept, [1.5])
        self.assertAlmostEqual(offset, 0.5)


class MemoryTests(unittest.TestCase):
    def test_sample_and_summarize(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "meminfo"
            path.write_text("MemTotal: 1000 kB\nMemAvailable: 400 kB\nCached: 100 kB\n"
                            "SwapTotal: 200 kB\nSwapFree: 150 kB\n")
            sample = host_memory.sample_memory(path)
            self.assertEqual(sample["mem_total_bytes"], 1000 * 1024)
            summary = host_memory.summarize_memory([sample, sample])
            self.assertEqual(summary["minimum_mem_available_bytes"], 400 * 1024)
            self.assertEqual(summary["maximum_swap_used_bytes"], 50 * 1024)
            self.assertFalse(host_memory.memory_status([sample], 1)["low_memory_warning"])
            self.assertTrue(host_memory.memory_status([sample], 10 ** 9)["low_memory_warning"])

    def test_missing_fields_are_an_error(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "meminfo"
            path.write_text("MemTotal: 1000 kB\n")
            with self.assertRaises(ValueError):
                host_memory.sample_memory(path)


class SummaryTests(unittest.TestCase):
    def test_benchmark_summary_math(self):
        rounds = [{
            "aggregate_tokens_per_second": 100.0,
            "samples": [{
                "elapsed_seconds": 2.0, "ttft_seconds": 0.5, "completion_tokens": 50,
                "end_to_end_tokens_per_second": 25.0,
                "decode_tokens_per_second_estimate": 40.0,
            }],
        }, {
            "aggregate_tokens_per_second": 200.0,
            "samples": [{
                "elapsed_seconds": 1.0, "ttft_seconds": 0.25, "completion_tokens": 50,
                "end_to_end_tokens_per_second": 50.0,
                "decode_tokens_per_second_estimate": 60.0,
            }],
        }]
        summary = benchmark.summarize(rounds)
        self.assertEqual(summary["sample_count"], 2)
        self.assertEqual(summary["median_aggregate_tokens_per_second"], 150.0)
        self.assertIsNone(summary["ttft_p95_seconds"])

    def test_metrics_summary_acceptance(self):
        samples = [{"active": 1, "pending": 0, "free_pages": 9, "total_pages": 10},
                   {"active": 2, "pending": 1, "free_pages": 4, "total_pages": 10,
                    "generated_tokens": 512, "verification_drafts": 140,
                    "accepted_drafts": 120, "verification_rounds": 35}]
        baseline = {"generated_tokens": 100, "verification_drafts": 100,
                    "accepted_drafts": 90, "verification_rounds": 25}
        summary = benchmark.summarize_metrics(samples, baseline)
        self.assertEqual(summary["peak_active"], 2)
        self.assertEqual(summary["peak_pending"], 1)
        self.assertEqual(summary["minimum_free_pages"], 4)
        self.assertEqual(summary["generated_tokens"], 412)
        self.assertAlmostEqual(summary["draft_acceptance_fraction"], 0.75)
        self.assertAlmostEqual(summary["average_draft_depth"], 4.0)


class RenderTests(unittest.TestCase):
    def test_empty_evidence_is_explicit(self):
        with tempfile.TemporaryDirectory() as directory:
            original = common.ROOT
            try:
                common.ROOT = Path(directory)
                self.assertEqual(summarize.load(), [])
            finally:
                common.ROOT = original


if __name__ == "__main__":
    unittest.main()
