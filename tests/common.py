"""Standard-library utilities; no inference or deployment on import."""

import contextlib
import datetime
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import re
import urllib.error
import urllib.parse
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_URL = "http://127.0.0.1:8011"
DEFAULT_CONTAINER = "flare-qwen38-flash"
DEFAULT_PROFILE = "production"
API_KEY_ENV = "FLARE_API_KEY"
SECRET_KEY = re.compile(r"api.?key|password|secret|authorization|^hf_token$|^github_pat$", re.I)
SECRET_VALUE = re.compile(r"\bhf_[A-Za-z0-9]{16,}\b|\bgh[pousr]_[A-Za-z0-9]{16,}\b|\bgithub_pat_[A-Za-z0-9_]+\b")


def scrub(value):
    if isinstance(value, dict):
        return {k: "[REDACTED]" if SECRET_KEY.search(k) else scrub(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [scrub(v) for v in value]
    if isinstance(value, str):
        return SECRET_VALUE.sub("[REDACTED]", value)
    return value


def label(value):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,79}", value):
        raise ValueError("Label must be 1-80 letters, digits, underscores or hyphens")
    return value


def stamp():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")


def write_json(path, data):
    """Exclusive creation: reports and baselines are never overwritten."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x") as stream:
        json.dump(scrub(data), stream, indent=2, allow_nan=False)
        stream.write("\n")
    return path


def report_path(name):
    return ROOT / "evidence" / f"{label(name)}-{stamp()}.json"


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def file_sha256(path, chunk=8 << 20):
    value = hashlib.sha256()
    with Path(path).open("rb") as stream:
        while True:
            block = stream.read(chunk)
            if not block:
                break
            value.update(block)
    return value.hexdigest()


class Client:
    """Minimal Flare client.

    Flare exposes an OpenAI-compatible surface plus `/health` and `/metrics`.
    There is no SGLang-style `/get_server_info`; the model card carries the
    prepared serving contract instead.
    """

    def __init__(self, base_url=DEFAULT_URL, timeout=600, api_key=None):
        parsed = urllib.parse.urlsplit(base_url)
        if (parsed.scheme not in ("http", "https") or not parsed.hostname
                or parsed.username or parsed.password or parsed.query or parsed.fragment
                or parsed.path.rstrip("/")):
            raise ValueError("Use an http(s) server origin, without credentials or a path")
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        if api_key is None:
            api_key = os.environ.get(API_KEY_ENV)
        if api_key is None:
            key_file = ROOT / "secrets" / "api_key"
            if key_file.is_file():
                api_key = key_file.read_text().strip()
        self.api_key = api_key

    def open(self, endpoint, payload=None, timeout=None):
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = "Bearer " + self.api_key
        data = None if payload is None else json.dumps(payload).encode()
        request = urllib.request.Request(self.base_url + endpoint, data=data, headers=headers)
        try:
            return urllib.request.urlopen(request, timeout=timeout or self.timeout)
        except urllib.error.HTTPError as error:
            detail = error.read().decode("utf-8", "replace")[:2000]
            raise urllib.error.HTTPError(
                error.url, error.code, f"{error.reason}: {detail}", error.headers, None,
            ) from None

    def json(self, endpoint, payload=None, timeout=None):
        with self.open(endpoint, payload, timeout) as response:
            return json.load(response)

    def health(self):
        try:
            with self.open("/health", timeout=10) as response:
                return {"status": "ok", "http_status": response.status}
        except urllib.error.HTTPError as error:
            return {"status": "unhealthy", "http_status": error.code, "detail": error.reason}

    def card(self):
        data = self.json("/v1/models")["data"]
        if len(data) != 1:
            raise ValueError("/v1/models must advertise exactly one loaded model")
        return data[0]

    def info(self):
        """Model card, health and the normalized contract used by the harness."""
        health = self.health()
        card = self.card()
        flare = card.get("flare") or {}
        config = {
            "status": "ready" if health["status"] == "ok" else "unhealthy",
            "served_model_name": card["id"],
            "root": card.get("root"),
            "context_length": card.get("max_model_len"),
            "max_concurrency": flare.get("max_concurrency"),
            "prefill_chunk_size": flare.get("prefill_chunk_size"),
            "default_max_tokens": flare.get("default_max_tokens"),
            "max_images_per_prompt": flare.get("max_images_per_prompt"),
            "image_feature_window_tokens": flare.get("image_feature_window_tokens"),
            "input_modalities": flare.get("input_modalities"),
            "output_modalities": flare.get("output_modalities"),
            "sampling_defaults": flare.get("sampling_defaults"),
        }
        if not isinstance(config["context_length"], int) or config["context_length"] < 1:
            raise ValueError("Model card does not advertise max_model_len")
        return {"health": health, "model": card, "config": config}

    def metrics(self):
        """Structured Flare snapshot; the Prometheus text form is not parsed."""
        return self.json("/metrics?format=json", timeout=10)

    def token_count(self, text):
        """Exact prepared-tokenizer count; `max_tokens: 0` submits no GPU work."""
        data = self.json("/v1/completions", {"prompt": text, "max_tokens": 0}, timeout=120)
        count = (data.get("usage") or {}).get("prompt_tokens")
        if not isinstance(count, int) or count < 1:
            raise ValueError("Tokenization returned no prompt_tokens")
        return count


def check_budget(config, concurrency, prompt_tokens, output_tokens):
    if min(concurrency, prompt_tokens, output_tokens) < 1:
        raise ValueError("Concurrency and token counts must be positive")
    if config.get("status") != "ready":
        raise ValueError("Server is not ready")
    limit = config.get("max_concurrency")
    if not isinstance(limit, int) or limit < 1:
        raise ValueError("Model card does not advertise max_concurrency; no inference sent")
    if concurrency > limit:
        raise ValueError("Client concurrency exceeds the package's prepared request capacity")
    context = config["context_length"]
    if prompt_tokens + output_tokens > context:
        raise ValueError("Prompt plus output exceeds the loaded context window")


def load_profile(name=DEFAULT_PROFILE):
    path = ROOT / "configs" / f"{name}.json"
    if not path.is_file():
        raise ValueError(f"Unknown profile: {name}")
    return json.loads(path.read_text())


def verify_profile(config, profile_name=DEFAULT_PROFILE):
    """Compare the live contract with the frozen profile; unknown keys are ignored."""
    profile = load_profile(profile_name)
    expected = profile.get("expected_config") or {}
    differences = {k: {"expected": v, "actual": config.get(k)}
                   for k, v in expected.items() if config.get(k) != v}
    if differences:
        raise ValueError("Live server does not match profile: " + json.dumps(differences))
    return profile


def require_live(args, parser):
    if not args.execute or not args.confirm_idle:
        parser.error("No inference sent: both --execute and --confirm-idle are required")


@contextlib.contextmanager
def experiment_lock():
    """Coordinates this workspace's tests, not other clients or other workspaces."""
    with (ROOT / ".benchmark.lock").open("a") as stream:
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise RuntimeError("Another experiment in this workspace is running") from error
        try:
            yield
        finally:
            fcntl.flock(stream, fcntl.LOCK_UN)


def percentile(values, fraction):
    values = sorted(v for v in values if v is not None and math.isfinite(v))
    if not values:
        return None
    position = (len(values) - 1) * fraction
    left, right = math.floor(position), math.ceil(position)
    return values[left] + (values[right] - values[left]) * (position - left)
