"""Measure the embedded ConfUI HTTP handlers on disposable configs, without a network."""

import argparse
import base64
import io
import os
import runpy
import statistics
import sys
import tempfile
import time
import zipfile
from pathlib import Path


def fixture(n, m, homes):
    people = [f"user{i:04}" for i in range(n)]
    lines = ["[global]", "  usernames", "[accounts]"]
    lines.extend(f"  {user}: fixture{i}" for i, user in enumerate(people))
    lines.append("[groups]")
    lines.extend(f"  g{i}: " + ", ".join(people[i::10]) for i in range(10))
    for i in range(m):
        lines.extend(
            [
                f"[/docs{i:02}]",
                f"  ./docs{i:02}",
                "  accs:",
                "    r: @acct" if i % 4 == 0 else f"    r: @g{i % 10}",
                f"    w: @g{(i + 3) % 10}",
                "    rwmd: " + ", ".join(people[i::m]),
            ]
        )
    if homes:
        lines += ["[/home/${u}]", "  ./home/${u}", "  accs:", "    rwmd: ${u}"]
    return "\n".join(lines) + "\n"


def measure(folder, n, m, homes, rounds):
    from werkzeug.test import Client

    from confui.store import Store
    from confui.web import create_app

    config = folder / "test.conf"
    config.write_text(fixture(n, m, homes), encoding="utf-8")
    client = Client(create_app(Store(config), "test-only", 3924))
    base = "http://127.0.0.1:3924/"
    token = client.post("api/login", json={"password": "test-only"}, base_url=base).json["token"]

    def request(path="accounts", data=None):
        response = client.open(
            "api/" + path,
            method="POST" if data else "GET",
            base_url=base,
            headers={"Authorization": "Bearer " + token},
            json=data,
        )
        if response.status_code != 200:
            raise RuntimeError(response.data[:200])
        return response

    snap = request()
    revision = snap.json["revision"]
    assert len(snap.json["accounts"]) == n
    results = []
    for action in ("refresh", "preview", "save"):
        samples = []
        for i in range(1 + rounds):
            name = f"user{i + 1:04}"
            data = {
                "action": "edit",
                "name": name,
                "original": name,
                "revision": revision,
                "groups": ["g4", "g8"],
                "grants": {"/docs01": "rd"},
            }
            start = time.perf_counter()
            if action == "refresh":
                result = request()
            else:
                result = request("preview" if action == "preview" else "accounts", data)
            elapsed = time.perf_counter() - start
            if i:  # Exclude one warmup per route.
                samples.append(elapsed * 1000)
            if action == "preview":
                assert "d" in result.json["access"]["/docs01"]
            if action == "save":
                new = result.json["revision"]
                assert new != revision
                revision = new
        results.append(statistics.median(samples))
    print(f"{n:>5} {m:>7} {homes!s:>6} {len(snap.data):>7}", *(f"{t:>10.2f}" for t in results))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "script", nargs="?", type=Path, default=Path(__file__).resolve().parents[2] / "confui-sfx.py"
    )
    parser.add_argument("--rounds", type=int, default=7)
    args = parser.parse_args()
    if not 1 <= args.rounds <= 38:
        parser.error("Choose 1–38 rounds to keep each save distinct.")
    os.environ.pop("PRTY_CONFIG", None)
    sys.dont_write_bytecode = True
    with tempfile.TemporaryDirectory() as root:
        folder = Path(root)
        data = runpy.run_path(str(args.script))["PAYLOAD"]
        with zipfile.ZipFile(io.BytesIO(base64.b64decode(data))) as archive:
            archive.extractall(folder)
        sys.path.insert(0, root)
        print(f"Median ms over {args.rounds} requests per operation")
        print("users volumes  homes   bytes    refresh    preview       save")
        for n, m, homes in [(40, 8, False), (500, 30, False), (150, 12, True)]:
            measure(folder, n, m, homes, args.rounds)


if __name__ == "__main__":
    main()
