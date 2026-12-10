"""S-P3-T08: Verify built frontend-sandbox/dist is served cleanly by create_sandbox_app."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from stackhand.sandbox.api import DEFAULT_SANDBOX_STATIC_DIR, create_sandbox_app

_ASSET_HREF_RE = re.compile(r'(?:src|href)="(/assets/[^"]+)"')


def test_built_frontend_sandbox_dist_served_cleanly_without_404_or_api_shadowing() -> None:
    """Built frontend-sandbox/dist serves '/', inline SVG favicon, JS/CSS bundles, and never shadows /api."""
    dist_dir = Path(DEFAULT_SANDBOX_STATIC_DIR)
    if not (dist_dir / "index.html").is_file():
        pytest.skip(
            f"Built SPA not found at {dist_dir}; run `npm run build` in frontend-sandbox/ first."
        )

    app = create_sandbox_app(static_dir=dist_dir)
    with TestClient(app) as client:
        # 1. Root SPA index.html returns 200 with title & inline SVG data-URI favicon
        r_home = client.get("/")
        assert r_home.status_code == 200
        assert "Stackhand Sandbox" in r_home.text
        assert 'rel="icon"' in r_home.text
        assert "data:image/svg+xml" in r_home.text

        # 2. Every built JS/CSS asset referenced in index.html returns 200 (zero 404s)
        asset_paths = _ASSET_HREF_RE.findall(r_home.text)
        assert len(asset_paths) >= 2
        for asset_path in asset_paths:
            r_asset = client.get(asset_path)
            assert r_asset.status_code == 200, f"Asset {asset_path} returned {r_asset.status_code}"
            assert len(r_asset.content) > 0

        # 3. /favicon.ico endpoint stays 200 (SVG)
        r_fav = client.get("/favicon.ico")
        assert r_fav.status_code == 200
        assert "svg" in r_fav.headers["content-type"]

        # 4. API routes are NEVER shadowed by static mount
        r_stands = client.get("/api/stands")
        assert r_stands.status_code == 200
        assert len(r_stands.json()["stands"]) == 4

        r_matrix = client.get("/api/handles-matrix")
        assert r_matrix.status_code == 200
        assert r_matrix.json()["total"] == 36
