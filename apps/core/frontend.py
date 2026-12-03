"""Serves the bundled web frontend (``frontend/``) at ``/app/``.

The frontend is plain HTML, CSS and ES modules with no build step, so Django can serve it as-is and
the browser talks to the API on the same origin (no CORS, no extra service). For heavier traffic put
the same directory behind nginx or a CDN; nothing here is Django-specific.
"""

from django.conf import settings
from django.core.exceptions import SuspiciousFileOperation
from django.http import Http404
from django.views.decorators.http import require_safe
from django.views.static import serve

# Everything is same-origin. Inline style *attributes* are used for a few computed values (the shelf-life
# ruler fill), so they are allowed; inline <style> blocks and inline scripts are not.
CONTENT_SECURITY_POLICY = (
    "default-src 'self'; "
    "img-src 'self' data:; "
    "style-src 'self'; "
    "style-src-attr 'unsafe-inline'; "
    "frame-ancestors 'none'; "
    "base-uri 'self'; "
    "form-action 'self'"
)


@require_safe
def frontend(request, path=""):
    """Serve a file from ``settings.FRONTEND_DIR``; ``/app/`` is the single-page shell."""
    try:
        response = serve(request, path or "index.html", document_root=settings.FRONTEND_DIR)
    except SuspiciousFileOperation as exc:  # path traversal attempt: indistinguishable from "missing"
        raise Http404("Not found.") from exc
    if path.lower().endswith(".ttf"):
        response["Content-Type"] = "font/ttf"
    # ES modules are not fingerprinted, so make browsers revalidate (cheap: Last-Modified -> 304)
    # instead of running yesterday's code against today's API.
    response["Cache-Control"] = "no-cache"
    response["Content-Security-Policy"] = CONTENT_SECURITY_POLICY
    return response
