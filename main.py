"""
Appwrite Open-Runtimes entrypoint and local runner for OpalPixel.
Bridges Appwrite Serverless Functions context (context.req / context.res) to Flask WSGI.
"""

import os
import urllib.parse
from werkzeug.test import EnvironBuilder
from app import create_app

# Initialize Flask application
app = create_app()


def main(context):
    """
    Appwrite Open-Runtimes function handler.
    Extracts HTTP request data from `context.req`, forwards to Flask WSGI,
    and returns response via `context.res.binary(...)`.
    """
    req = context.req

    method = getattr(req, "method", "GET").upper()
    path = getattr(req, "path", "/") or "/"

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

    response_iter = app(environ, start_response)
    response_body = b"".join(response_iter)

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
    app.run(host="0.0.0.0", port=port, debug=True)
