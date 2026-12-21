#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = [
#   "blinker==1.9.0",
#   "click==8.5.1",
#   "copyparty==1.20.29",
#   "Flask==3.1.3",
#   "itsdangerous==2.2.0",
#   "Jinja2==3.1.6",
#   "MarkupSafe==3.0.4",
#   "waitress==3.0.2",
#   "Werkzeug==3.1.9",
# ]
# ///
"""Build confui-sfx.py from source and the pinned Python distributions above."""

import base64
import io
import re
from importlib.metadata import distribution
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "confui-sfx.py"
COPYPARTY_ASSETS = (
    "copyparty/web/browser.css.gz",
    "copyparty/web/browser.html",
    "copyparty/web/browser.js.gz",
    "copyparty/web/splash.html",
    "copyparty/web/ui.css.gz",
    "copyparty/web/deps/scp.woff2",
)


def collect():
    files = {"licenses/confui.txt": (ROOT / "LICENSE").read_bytes()}
    for pattern in ("*.py", "static/*", "templates/*.html"):
        for path in (ROOT / "confui").glob(pattern):
            files[path.relative_to(ROOT).as_posix()] = path.read_bytes()

    pins = re.findall(r'^#   "([\w-]+)==([\d.]+)",', Path(__file__).read_text(), re.MULTILINE)
    for name, version in pins:
        dist = distribution(name)
        if dist.version != version:
            raise SystemExit(f"Expected {name} {version}, found {dist.version}. Build with uv run {__file__}")
        for item in dist.files:
            path = item.as_posix()
            if item.parts[0].endswith(".dist-info") and item.name in ("LICENSE", "LICENSE.txt"):
                dest = f"licenses/{name}-{version}.txt"
            elif path == "copyparty/res/COPYING.txt":
                dest = "licenses/copyparty-components.txt"
            elif path.startswith("copyparty/web/") and item.suffix != ".pyc":
                # The opt-in demo runs the stock server, including its browser UI.
                dest = path
            elif item.parts[0] == name.lower() and item.suffix == ".py":
                # MarkupSafe has a portable fallback for its optional C extension.
                dest = path
            else:
                continue
            files[dest] = item.read_binary()
        for required in (name.lower() + "/__init__.py", f"licenses/{name}-{version}.txt"):
            if required not in files:
                raise SystemExit("Missing distribution file: " + required)
    for required in COPYPARTY_ASSETS:
        if required not in files:
            raise SystemExit("Missing Copyparty asset: " + required)
    return files


def build():
    buffer = io.BytesIO()
    with ZipFile(buffer, "w") as archive:
        for name, content in sorted(collect().items()):
            # A fixed ZIP timestamp keeps rebuilds independent of local file times.
            archive.writestr(ZipInfo(name), content, compress_type=ZIP_DEFLATED, compresslevel=9)
    template = Path(__file__).with_name("confui-sfx.py.in").read_bytes()
    payload = base64.encodebytes(buffer.getvalue()).rstrip()
    OUTPUT.write_bytes(template.replace(b"@@PAYLOAD@@", payload))
    OUTPUT.chmod(0o755)
    print(f"Built {OUTPUT} ({OUTPUT.stat().st_size:,} bytes)")


if __name__ == "__main__":
    build()
