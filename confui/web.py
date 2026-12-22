"""Loopback-only administration. Never share cookies with Copyparty's file origin."""

import gzip
import re
import secrets
import threading
import time
from collections import deque
from importlib.metadata import PackageNotFoundError, distribution
from pathlib import Path
from urllib.parse import urlsplit

from flask import Flask, Response, abort, g, jsonify, render_template, request

import copyparty

from .auth import authenticate
from .config import Problem, check

WEB = Path(copyparty.__file__).parent / "web"
ASSETS = {"ui.css": "text/css", "browser.css": "text/css", "deps/scp.woff2": "font/woff2"}


def browser_asset(filename):
    """Read Copyparty assets from a checkout or the compressed wheel."""
    path = WEB / filename
    if path.is_file():
        return path.read_bytes()
    compressed = path.with_name(path.name + ".gz")
    if compressed.is_file():
        return gzip.decompress(compressed.read_bytes())
    # A source checkout can shadow an installed wheel without its optional webdeps.
    if filename.startswith("deps/"):
        try:
            font = distribution("copyparty").locate_file("copyparty/web/" + filename)
            if font.is_file():
                return font.read_bytes()
        except PackageNotFoundError:
            pass
    abort(404)


def proxy_origin(url):
    """Accept one exact HTTPS origin. Never derive it from forwarded headers."""
    error = "Use an HTTPS origin such as https://admin.example.net without a path."
    check(re.fullmatch(r"https://[A-Za-z0-9.\-:\[\]]+/?", url), error)
    parts = urlsplit(url)
    check(parts.hostname and parts.port != 0 and not parts.netloc.endswith(":"), error)
    host = parts.netloc.lower().removesuffix(":443")
    return "https://" + host


def create_app(store, password, port, public_url=None):
    check(bool(store.admins) != bool(password), "Choose an editor password or named ConfUI admins.")
    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = 65536
    sessions = {}
    # Repeated typos on the primary login must not lock out a recovery admin.
    # All other names share one bucket, so arbitrary input cannot grow this map.
    attempts = {user: deque() for user in (*store.admins, None)}
    lock = threading.Lock()
    local = "127.0.0.1" if port == 80 else f"127.0.0.1:{port}"
    origins = {local: "http://" + local}
    if public_url is not None:
        public = proxy_origin(public_url)
        host = urlsplit(public).netloc
        check(host != local, "Use a separate HTTPS hostname for the proxy.")
        origins[host] = public

    @app.before_request
    def authorize():
        host = request.host.lower()
        if host not in origins:
            raise Problem("Use the configured ConfUI address.", 403)
        g.proxied = host != local
        if not request.path.startswith("/api/"):
            return
        origin = request.headers.get("Origin")
        if (origin is not None or (g.proxied and request.method == "POST")) and origin != origins[host]:
            raise Problem("Wrong origin.", 403)
        if request.method == "POST":
            check(
                request.is_json and isinstance(request.get_json(silent=True), dict), "Expected a JSON object."
            )
        if request.path == "/api/login":
            return
        token = request.headers.get("Authorization", "")
        with lock:
            expiry, g.login = sessions.get(token, (0, None))
            if expiry <= time.monotonic():
                sessions.pop(token, None)
                raise Problem("Sign in to manage accounts.", 401)

    @app.after_request
    def protect(response):
        asset = request.endpoint in ("static", "asset") and response.status_code in (200, 304)
        response.headers.update(
            {
                "Cache-Control": "private, no-cache" if asset else "no-store",
                "X-Content-Type-Options": "nosniff",
                "Referrer-Policy": "no-referrer",
                "Cross-Origin-Resource-Policy": "same-origin",
                # The phi95 themes embed their scrollbar images in browser.css.
                "Content-Security-Policy": "default-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'none'; "
                "frame-ancestors 'none'; form-action 'self'",
            }
        )
        return response

    @app.errorhandler(Problem)
    def problem(exc):
        if exc.status == 401 and request.path != "/api/login":
            with lock:
                sessions.pop(request.headers.get("Authorization", ""), None)
        return jsonify(error=str(exc)), exc.status

    @app.errorhandler(OSError)
    @app.errorhandler(UnicodeError)
    def storage_error(exc):
        return jsonify(
            error="Check file permissions, paths and UTF-8 encoding. Refresh before retrying."
        ), 500

    @app.errorhandler(413)
    def too_large(exc):
        return jsonify(error="This edit exceeds 64 KiB. Make a smaller change."), 413

    @app.get("/")
    def index():
        theme = str(store.server.settings.get("theme", 0))
        if len(theme) != 1 or theme not in "0123456789":
            theme = "0"
        scheme = "https" if store.server.settings.get("https-only") else "http"
        return render_template(
            "index.html",
            theme=theme,
            server_port=store.port,
            scheme=scheme,
            named_login=bool(store.admins),
            proxied=g.proxied,
        )

    @app.get("/.cpr/w/<path:filename>")
    def asset(filename):
        if filename not in ASSETS:
            abort(404)
        response = Response(browser_asset(filename), mimetype=ASSETS[filename])
        response.add_etag()
        return response.make_conditional(request)

    @app.post("/api/login")
    def login():
        supplied = request.json.get("password")
        check(isinstance(supplied, str), "Enter a password.")
        username = request.json.get("username")
        if not isinstance(username, str) or username not in store.admins:
            username = None
        with lock:
            failures = attempts[username]
            now = time.monotonic()
            while failures and failures[0] <= now - 60:
                failures.popleft()
            if len(failures) >= 8:
                raise Problem("Too many attempts. Try again in a minute.", 429)
            identity = None
            if store.admins:
                identity = authenticate(store, username, supplied)
                valid = identity is not None
            else:
                valid = secrets.compare_digest(password.encode(), supplied.encode())
            if not valid:
                failures.append(now)
                raise Problem("Incorrect login or no ConfUI access.", 401)
            failures.clear()
            for key, (expiry, _) in list(sessions.items()):
                if expiry <= now:
                    del sessions[key]
            token = secrets.token_urlsafe(32)
            sessions["Bearer " + token] = now + 3600, identity
        return jsonify(token=token)

    @app.post("/api/logout")
    def logout():
        with lock:
            sessions.pop(request.headers["Authorization"], None)
        return jsonify(ok=True)

    @app.get("/api/accounts")
    def accounts():
        return jsonify(store.snapshot(g.login))

    @app.post("/api/accounts")
    def change():
        store.change(request.json, g.login)
        if (
            g.login
            and request.json.get("kind") != "group"
            and request.json.get("original") == g.login[0]
            and request.json.get("password")
        ):
            with lock:
                sessions.pop(request.headers["Authorization"], None)
            return jsonify(signInAgain=True)
        return jsonify(store.snapshot(g.login))

    @app.post("/api/preview")
    def preview():
        result = store.preview(request.json, g.login)
        return jsonify(impact=result) if request.json.get("kind") == "group" else jsonify(access=result)

    return app
