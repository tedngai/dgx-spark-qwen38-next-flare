#!/usr/bin/env python3
"""Write a Flare trust-store entry for a local publisher profile.

Development packages are signed by a per-user Ed25519 key. First use normally
needs an interactive namespace prompt; writing the same entry that `flare trust`
persists makes unattended container starts possible without the interactive
`--dangerously-*` flags.

The entry is exactly the format flare/src/trust.rs reads: fingerprint is
SHA-256 over the 32-byte verification key, public_key is its lowercase hex.
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import tempfile


def load_profiles(path):
    data = json.loads(Path(path).read_text())
    profiles = data if isinstance(data, list) else [data]
    result = []
    for profile in profiles:
        key = bytes(profile["public_key"])
        if len(key) != 32:
            raise ValueError("public_key must be 32 bytes")
        result.append({
            "name": profile.get("name") or "Local development signer",
            "namespace": profile["namespace"],
            "development": bool(profile.get("development")),
            "public_key": key,
            "fingerprint": hashlib.sha256(key).hexdigest(),
        })
    if not result:
        raise ValueError("publisher profile contains no keys")
    return result


def render(entries):
    lines = []
    for entry in entries:
        lines.extend([
            "[[trusted]]",
            f'fingerprint = "{entry["fingerprint"]}"',
            f'namespace = "{entry["namespace"]}"',
            f'public_key = "{entry["public_key"].hex()}"',
            f'name = "{entry["name"]}"',
            'identity = "profile"',
            "",
        ])
    return "\n".join(lines)


def write(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix=".trust-")
    try:
        with os.fdopen(descriptor, "w") as stream:
            stream.write(text)
        os.chmod(temporary, 0o600)
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise
    return path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--publisher", default="config/development-publisher.json")
    parser.add_argument("--trust-store", default="state/trust.toml")
    parser.add_argument("--force", action="store_true", help="Replace an existing store")
    args = parser.parse_args()

    if Path(args.trust_store).exists() and not args.force:
        raise SystemExit(f"{args.trust_store} exists; pass --force to replace it")
    entries = load_profiles(args.publisher)
    path = write(args.trust_store, render(entries))
    for entry in entries:
        print(f"Trusted {entry['namespace']} {entry['fingerprint']} -> {path}")


if __name__ == "__main__":
    main()
