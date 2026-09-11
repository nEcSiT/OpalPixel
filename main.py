"""
Appwrite Open-Runtimes entrypoint and local runner for OpalPixel.
Bridges Appwrite Serverless Functions context (context.req / context.res) to Flask WSGI.
"""

import os
import sys
import urllib.parse
import traceback

# Ensure the function directory is at the front of sys.path for runtime imports
_base_dir = os.path.dirname(os.path.abspath(__file__))
if _base_dir not in sys.path:
    sys.path.insert(0, _base_dir)

from werkzeug.test import EnvironBuilder

_app = None


def get_app(context=None):
    """Lazily initialize and return the Flask application instance."""
    global _app
    if _app is None:
        if context:
            context.log("[Appwrite] Starting create_app()...")
        from app import create_app
        _app = create_app()
        if context:
            context.log("[Appwrite] create_app() completed successfully.")
    return _app


def main(context):
    """
    Appwrite Open-Runtimes function handler.
    Extracts HTTP request data from `context.req`, forwards to Flask WSGI,
    and returns response via `context.res.binary(...)`.
    """
    req = context.req
    method = getattr(req, "method", "GET").upper()
    path = getattr(req, "path", "/") or "/"

    context.log(f"[Appwrite] Incoming execution request: {method} {path}")

    try:
        flask_app = get_app(context)
    except Exception as e:
        context.error(f"[Appwrite] Failed to initialize Flask app: {e}\n{traceback.format_exc()}")
        return context.res.text(f"App initialization error: {e}", 500)

    # Query string extraction
    query_string = getattr(req, "query_string", "")
    if not query_string and hasattr(req, "query") and isinstance(req.query, dict):
        query_string = urllib.parse.urlencode(req.query)

    # Headers
    headers = dict(getattr(req, "headers", {}) or {})

    # Body extraction
    body = getattr(req, "body_raw", None)
    if body is None:
        body = getattr(req, "body", "")
    if isinstance(body, str):
        body = body.encode("utf-8")

    # Build WSGI environment
    builder = EnvironBuilder(
        path=path,
        query_string=query_string,
        method=method,
        headers=headers,
        data=body,
    )
    environ = builder.get_environ()

    # Capture response
    status_code = [200]
    response_headers = []

    def start_response(status, headers, exc_info=None):
        try:
            status_code[0] = int(status.split()[0])
        except (ValueError, IndexError):
            status_code[0] = 200
        response_headers.extend(headers)

    try:
        context.log("[Appwrite] Dispatching to Flask WSGI handler...")
        response_iter = flask_app(environ, start_response)
        response_body = b"".join(response_iter)
        context.log(f"[Appwrite] WSGI response finished (Status: {status_code[0]}, bytes: {len(response_body)})")
    except Exception as e:
        context.error(f"Error handling request {method} {path}: {e}\n{traceback.format_exc()}")
        return context.res.text(f"Internal server error: {e}", 500)

    # Format headers for Appwrite response
    resp_headers_dict = {}
    for k, v in response_headers:
        if k in resp_headers_dict:
            resp_headers_dict[k] = f"{resp_headers_dict[k]}, {v}"
        else:
            resp_headers_dict[k] = v

    return context.res.binary(response_body, status_code[0], resp_headers_dict)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    get_app().run(host="0.0.0.0", port=port, debug=True)
