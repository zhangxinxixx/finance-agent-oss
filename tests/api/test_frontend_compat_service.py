import pytest
from fastapi.testclient import TestClient

from apps.api.main import app
from apps.api.services import frontend_compat_service as service


@pytest.fixture
def frontend_roots(tmp_path, monkeypatch):
    dist = tmp_path / "dist"
    public = tmp_path / "public"
    (dist / "assets").mkdir(parents=True)
    public.mkdir()
    monkeypatch.setattr(service, "_FRONTEND_DIST_DIR", dist)
    monkeypatch.setattr(service, "_FRONTEND_PUBLIC_DIR", public)
    return dist, public


def test_nested_asset_is_served(frontend_roots):
    dist, _ = frontend_roots
    asset = dist / "assets" / "nested" / "app.js"
    asset.parent.mkdir()
    asset.write_text("console.log('isolated');")
    assert service.resolve_frontend_asset("nested/app.js") == asset
    response = TestClient(app).get("/assets/nested/app.js")
    assert response.status_code == 200
    assert response.text == "console.log('isolated');"


def test_built_fonts_are_served_only_inside_fonts_directory(frontend_roots):
    dist, _ = frontend_roots
    family = dist / "fonts" / "ibm-plex-sans"
    family.mkdir(parents=True)
    (family / "Regular.woff2").write_bytes(b"wOF2")
    outside = dist / "private.woff2"
    outside.write_bytes(b"private")
    (family / "other.woff2").symlink_to(outside)
    client = TestClient(app)
    response = client.get("/fonts/ibm-plex-sans/Regular.woff2")
    assert response.content == b"wOF2" and response.headers["content-type"] == "font/woff2"
    assert client.get("/fonts/ibm-plex-sans/other.woff2").status_code == 404
    assert client.get("/fonts/ibm-plex-sans/source.json").status_code == 404


@pytest.mark.parametrize("escape", ["prefix", "symlink", "absolute"])
def test_assets_cannot_escape_root(frontend_roots, escape):
    dist, _ = frontend_roots
    outside = dist / "assets-copy" / "private.js"
    outside.parent.mkdir()
    outside.write_text("private")
    if escape == "prefix":
        asset_path = "../assets-copy/private.js"
    elif escape == "symlink":
        (dist / "assets" / "linked").symlink_to(outside.parent, target_is_directory=True)
        asset_path = "linked/private.js"
    else:
        asset_path = str(outside)
    assert service.resolve_frontend_asset(asset_path) is None
    if escape == "symlink":
        assert TestClient(app).get("/assets/linked/private.js").status_code == 404


@pytest.mark.parametrize("root_index", [0, 1])
@pytest.mark.parametrize("escape", ["prefix", "symlink", "absolute"])
def test_root_assets_cannot_escape_either_root(frontend_roots, root_index, escape):
    root = frontend_roots[root_index]
    outside = root.with_name(root.name + "-copy") / "private.svg"
    outside.parent.mkdir()
    outside.write_text("private")
    if escape == "prefix":
        asset_name = f"../{outside.parent.name}/private.svg"
    elif escape == "symlink":
        (root / "private.svg").symlink_to(outside)
        asset_name = "private.svg"
    else:
        asset_name = str(outside)
    assert service.resolve_frontend_root_asset(asset_name) is None


def test_root_assets_preserve_dist_precedence_and_public_fallback(frontend_roots):
    dist, public = frontend_roots
    (public / "favicon.svg").write_text("public")
    assert service.resolve_frontend_root_asset("favicon.svg") == public / "favicon.svg"
    (dist / "favicon.svg").write_text("dist")
    assert service.resolve_frontend_root_asset("favicon.svg") == dist / "favicon.svg"
    assert TestClient(app).get("/favicon.svg").text == "dist"
    assert service.resolve_frontend_asset("missing.js") is None
    assert service.resolve_frontend_root_asset("missing.svg") is None


def test_rejected_dist_symlink_still_allows_safe_public_fallback(frontend_roots):
    dist, public = frontend_roots
    outside = dist.parent / "outside.svg"
    outside.write_text("private")
    (dist / "favicon.svg").symlink_to(outside)
    (public / "favicon.svg").write_text("public")
    assert service.resolve_frontend_root_asset("favicon.svg") == public / "favicon.svg"


@pytest.mark.parametrize("path", ["/api/nonexistent", "/api", "/docs/missing", "/missing.js", "/assets/missing"])
def test_unknown_backend_and_static_paths_keep_json_404(frontend_roots, path):
    dist, _ = frontend_roots
    (dist / "index.html").write_text("frontend")
    response = TestClient(app).get(path)
    assert response.status_code == 404
    assert response.headers["content-type"] == "application/json"
    assert response.json()["detail"]


def test_nested_spa_redirect_preserves_query(frontend_roots):
    response = TestClient(app).get("/scheduler/grid?tab=history", follow_redirects=False)
    assert response.status_code == 307
    assert response.headers["location"].endswith("/scheduler/grid?tab=history")
