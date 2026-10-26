#!/usr/bin/env python3
"""Read-only preflight for the Flare Qwen3.8-Flash workspace. Sends no inference."""

import argparse
import json
import shlex
import shutil
import socket
import subprocess
import sys
import tomllib
from pathlib import Path

from common import (Client, DEFAULT_CONTAINER, DEFAULT_PROFILE, DEFAULT_URL, ROOT,
                    file_sha256, load_profile)

REQUIRED_FILES = (
    "config/config.toml",
    "configs/production.json",
    "configs/workloads.json",
    "docker/Dockerfile.prepare",
    "docker/Dockerfile.serve",
    "scripts/start.sh",
    "scripts/stop.sh",
    "scripts/prepare-model.sh",
)


def run(command, timeout=30):
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=timeout)
        return {"ok": result.returncode == 0, "stdout": result.stdout.strip(),
                "stderr": result.stderr.strip(), "returncode": result.returncode}
    except Exception as error:  # noqa: BLE001
        return {"ok": False, "error": f"{type(error).__name__}: {error}"}


_DOCKER = None


def docker_argv(*args):
    """Use direct Docker access, then the docker group via sg, then plain docker."""
    global _DOCKER
    if _DOCKER is None:
        if run(["docker", "info"], timeout=10)["ok"]:
            _DOCKER = "direct"
        elif shutil.which("sg") and run(["sg", "docker", "-c", "docker info"], timeout=10)["ok"]:
            _DOCKER = "sg"
        else:
            _DOCKER = "unavailable"
    if _DOCKER == "sg":
        return ["sg", "docker", "-c", shlex.join(["docker", *args])]
    return ["docker", *args]


def docker_access():
    info = run(docker_argv("info", "--format", "{{json .Runtimes}}"))
    if not info["ok"]:
        detail = info.get("stderr") or info.get("error") or ""
        return {"ok": False, "detail": detail,
                "remediation": ("sudo usermod -aG docker $USER (then log in again), or run the "
                                "scripts with sudo")}
    runtimes = json.loads(info["stdout"] or "{}")
    gpu_runtime = any(name in runtimes for name in ("nvidia", "nvidia-container-runtime"))
    cdi = any(Path(path).exists() for path in ("/etc/cdi/nvidia.yaml", "/var/run/cdi/nvidia.yaml"))
    return {"ok": gpu_runtime or cdi, "runtimes": sorted(runtimes), "cdi_spec": cdi,
            "remediation": ("sudo nvidia-ctk runtime configure --runtime=docker && "
                            "sudo systemctl restart docker") if not (gpu_runtime or cdi) else None}


def port_free(port):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind(("127.0.0.1", port))
        except OSError:
            return False
    return True


def trust_store(path):
    if not path.is_file():
        return {"present": False}
    data = tomllib.loads(path.read_text())
    return {"present": True, "entries": data.get("trusted", [])}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default=DEFAULT_URL)
    parser.add_argument("--container", default=DEFAULT_CONTAINER)
    parser.add_argument("--port", type=int, default=8011)
    parser.add_argument("--allow-missing-package", action="store_true",
                        help="Pre-preparation check: package, publisher and trust store may be absent")
    parser.add_argument("--hash-package", action="store_true", help="Also hash the package (slow)")
    parser.add_argument("--expect-running", action="store_true",
                        help="Post-start check: the service holds the port and host memory")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    profile = load_profile(DEFAULT_PROFILE)
    package = ROOT / profile["package"]["path"]
    checks = {}

    checks["python"] = {"passed": sys.version_info[:2] >= (3, 12),
                        "version": sys.version.split()[0]}
    missing = [name for name in REQUIRED_FILES if not (ROOT / name).is_file()]
    checks["workspace"] = {"passed": not missing, "missing": missing, "root": str(ROOT)}

    docker = docker_access()
    checks["docker"] = {"passed": docker["ok"], **docker}

    gpu = run(["nvidia-smi", "--query-gpu=name,driver_version", "--format=csv,noheader"])
    checks["gpu"] = {"passed": gpu["ok"], "devices": gpu.get("stdout", "").splitlines()}

    image = run(docker_argv("image", "inspect", profile["image"]["serve_tag"],
                            "--format", "{{.Id}}"))
    checks["serve_image"] = {"passed": image["ok"],
                             "image_id": image.get("stdout") or None,
                             "tag": profile["image"]["serve_tag"]}

    package_state = {"present": package.is_file(), "path": str(package)}
    if package.is_file():
        package_state["bytes"] = package.stat().st_size
        expected_sha = profile["package"].get("sha256")
        if expected_sha is None:
            # The frozen profile starts with null pins; the export writes the first
            # measured hash as evidence. Compare against that until the profile is
            # deliberately updated.
            records = sorted((ROOT / "evidence").glob("package-*.json"))
            for record in reversed(records):
                try:
                    candidate = json.loads(record.read_text())
                except (OSError, json.JSONDecodeError):
                    continue
                if candidate.get("sha256"):
                    expected_sha = candidate["sha256"]
                    package_state["hash_source"] = record.name
                    break
        package_state["expected_sha256"] = expected_sha
        if args.hash_package:
            package_state["sha256"] = file_sha256(package)
            package_state["hash_matches"] = (
                None if expected_sha is None
                else package_state["sha256"] == expected_sha
            )
    checks["package"] = {"passed": package_state["present"] or args.allow_missing_package,
                         **package_state}

    publisher = ROOT / "config/development-publisher.json"
    checks["publisher_profile"] = {"passed": publisher.is_file() or args.allow_missing_package,
                                   "path": str(publisher)}

    trust = trust_store(ROOT / "state/trust.toml")
    checks["trust_store"] = {"passed": bool(trust.get("entries")) or args.allow_missing_package,
                             **trust}

    checks["api_key"] = {"passed": (ROOT / "secrets/api_key").is_file()
                         or args.allow_missing_package,
                         "path": str(ROOT / "secrets/api_key")}

    config_path = ROOT / "config/config.toml"
    if config_path.is_file():
        config = tomllib.loads(config_path.read_text())
        reserve = (config.get("memory") or {}).get("reserve")
        checks["config"] = {"passed": bool(reserve), "reserve": reserve,
                            "server": config.get("server")}
    else:
        checks["config"] = {"passed": False, "error": "config/config.toml missing"}

    usage = shutil.disk_usage(ROOT)
    checks["disk"] = {"passed": usage.free >= (profile["host"].get("minimum_free_gib", 200) << 30),
                      "free_gib": round(usage.free / (1 << 30), 1)}
    meminfo = Path("/proc/meminfo").read_text()
    available_kb = next(int(line.split()[1]) for line in meminfo.splitlines()
                        if line.startswith("MemAvailable:"))
    minimum_gib = profile["host"].get("minimum_available_gib", 90)
    checks["memory"] = {"passed": (available_kb << 10) >= (minimum_gib << 30),
                        "available_gib": round((available_kb << 10) / (1 << 30), 1),
                        "minimum_gib": minimum_gib}

    port_bound = not port_free(args.port)
    checks["port"] = {"passed": port_bound if args.expect_running else not port_bound,
                      "port": args.port, "bound": port_bound}

    client = Client(args.base_url, timeout=10)
    try:
        info = client.info()
        checks["service"] = {"passed": info["config"]["status"] == "ready", "running": True,
                             "config": info["config"]}
        expected = profile.get("expected_config") or {}
        drift = {key: {"expected": value, "actual": info["config"].get(key)}
                 for key, value in expected.items() if info["config"].get(key) != value}
        checks["service_profile"] = {"passed": not drift, "drift": drift}
    except Exception as error:  # noqa: BLE001 - service may legitimately be stopped
        checks["service"] = {"passed": not args.expect_running, "running": False,
                             "detail": f"{type(error).__name__}: {error}"}
        checks["service_profile"] = {"passed": not args.expect_running,
                                     "drift": None, "detail": "service not reachable"}

    if args.expect_running:
        # These two gates protect a cold start: free memory and a free port. While
        # the service runs they invert, so record the serving observation instead
        # of reusing the pre-start threshold.
        ready = checks["service"].get("running") and checks["service"].get("passed")
        checks["memory"].update({"passed": ready, "mode": "serving",
                                 "note": "Host MemAvailable while serving; the "
                                         f"{minimum_gib} GiB gate applies before start."})
        checks["port"].update({"passed": bool(ready and port_bound), "mode": "serving",
                               "note": "The port must be held by the serving container."})

    state = run(docker_argv("inspect", args.container,
                            "--format", "{{.State.Status}} {{.State.OOMKilled}} {{.RestartCount}}"))
    checks["container"] = {"passed": True, "state": state.get("stdout") or "absent"}

    passed = all(check["passed"] for check in checks.values())
    result = {"kind": "validate-setup", "passed": passed, "checks": checks}
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        for name, check in checks.items():
            mark = "PASS" if check["passed"] else "FAIL"
            detail = {k: v for k, v in check.items() if k != "passed"}
            print(f"[{mark}] {name}: {json.dumps(detail, default=str)[:400]}")
        print(f"\n{'PASS' if passed else 'FAIL'}: setup validation")
    raise SystemExit(0 if passed else 1)


if __name__ == "__main__":
    main()
