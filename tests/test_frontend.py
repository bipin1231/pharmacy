"""The bundled web app: served correctly, complete, and only calling API routes that exist."""

import re
from pathlib import Path

import pytest
from django.conf import settings
from django.urls import Resolver404, resolve

FRONTEND = Path(settings.FRONTEND_DIR)


def test_root_redirects_to_the_app(client):
    response = client.get("/")
    assert response.status_code == 302
    assert response["Location"] == "/app/"


def test_app_shell_is_served_with_security_headers(client):
    response = client.get("/app/")
    assert response.status_code == 200
    assert response["Content-Type"].startswith("text/html")
    assert b'id="app"' in b"".join(response.streaming_content)
    assert response["Cache-Control"] == "no-cache"
    csp = response["Content-Security-Policy"]
    assert "default-src 'self'" in csp and "frame-ancestors 'none'" in csp
    # inline style *attributes* are allowed (ruler fill); inline scripts and style blocks are not
    assert "unsafe-inline" not in csp.replace("style-src-attr 'unsafe-inline'", "")


@pytest.mark.parametrize(
    "path, content_type",
    [
        ("/app/js/main.js", "javascript"),
        ("/app/css/app.css", "text/css"),
        ("/app/fonts/FiraSans-Regular.ttf", "font"),
    ],
)
def test_assets_are_served_with_the_right_type(client, path, content_type):
    response = client.get(path)
    assert response.status_code == 200
    assert content_type in response["Content-Type"]
    response.close()


@pytest.mark.parametrize("path", ["/app/nope.js", "/app/../config/settings.py", "/app/js/../../manage.py"])
def test_unknown_files_and_path_traversal_are_404(client, path):
    assert client.get(path).status_code == 404


def test_only_safe_methods_are_allowed(client):
    assert client.post("/app/").status_code == 405


def test_every_page_the_router_imports_exists():
    main = (FRONTEND / "js" / "main.js").read_text()
    pages = set(re.findall(r'import\("\./pages/(\w+)\.js"\)', main))
    assert {"sell", "invoices", "stock", "medicines", "people"} <= pages
    for page in pages:
        assert (FRONTEND / "js" / "pages" / f"{page}.js").is_file(), page


def test_every_font_the_stylesheet_references_is_bundled():
    css = (FRONTEND / "css" / "app.css").read_text()
    urls = re.findall(r'url\("\.\./(fonts/[^"]+)"\)', css)
    assert urls
    for rel in urls:
        assert (FRONTEND / rel).is_file(), rel


def test_every_api_path_the_frontend_calls_resolves():
    """Catches the UI and the API drifting apart (a renamed route, a typo in a path)."""
    literal = re.compile(r"""["'`](/(?:auth|branches|categories|medicines|inventory|invoices|users)/[^"'`]*)["'`]""")
    paths = set()
    for source in (FRONTEND / "js").rglob("*.js"):
        for match in literal.findall(source.read_text()):
            paths.add(re.sub(r"\$\{[^}]*\}", "1", match))
    assert len(paths) >= 12, paths  # the scan itself must be finding things
    for path in sorted(paths):
        try:
            resolve(f"/api/v1{path}")
        except Resolver404:  # pragma: no cover - failure message only
            pytest.fail(f"frontend calls {path}, which no API route matches")
