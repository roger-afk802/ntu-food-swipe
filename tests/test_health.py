from fastapi.testclient import TestClient

from main import app

client = TestClient(app)


def test_health_returns_ok() -> None:
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_frontend_is_served_on_the_api_origin_without_shadowing_routes() -> None:
    page = client.get("/")

    assert page.status_code == 200
    assert "text/html" in page.headers["content-type"]
    assert 'src="app.js"' in page.text
    assert client.get("/app.js").status_code == 200
    assert client.get("/health").json() == {"status": "ok"}
    assert client.get("/api/me").status_code == 401


def test_public_config_exposes_no_auth_settings_without_supabase() -> None:
    assert client.get("/api/public-config").json() == {"auth": None}


def test_public_config_exposes_only_the_publishable_project_settings() -> None:
    from config import Settings
    from main import create_app

    settings = Settings(repository_backend="supabase", supabase_url="https://mock.supabase.co/",
                        supabase_publishable_key="sb_publishable_test")
    with TestClient(create_app(settings)) as supabase_client:
        body = supabase_client.get("/api/public-config").json()

    assert body == {"auth": {"supabase_url": "https://mock.supabase.co",
                             "supabase_publishable_key": "sb_publishable_test"}}


def test_legal_pages_are_public_and_linked_from_the_home_page() -> None:
    from config import Settings
    from main import create_app

    production = Settings(repository_backend="supabase", supabase_url="https://mock.supabase.co",
                          supabase_publishable_key="sb_publishable_test")
    with TestClient(create_app(production)) as public:
        privacy, terms, home = public.get("/privacy"), public.get("/terms"), public.get("/")

    for page, title in ((privacy, "隱私權政策"), (terms, "服務條款")):
        assert page.status_code == 200
        assert page.headers["content-type"].startswith("text/html")
        assert f"<title>{title}" in page.text
    assert 'href="/terms"' in privacy.text and 'href="/privacy"' in terms.text
    assert 'href="/privacy"' in home.text and 'href="/terms"' in home.text


def test_legal_pages_publish_the_contact_address_without_placeholders() -> None:
    for path in ("/privacy", "/terms"):
        page = client.get(path).text
        assert 'href="mailto:rogerprojectz@gmail.com"' in page
        assert "待填" not in page
        assert "四人小組" in page and "三人" not in page


def test_frontend_files_are_revalidated_so_updates_reach_browsers() -> None:
    # Regression: without Cache-Control, a browser could keep running an old app.js
    # (no business-page links) after the frontend changed.
    for path in ("/", "/app.js", "/business-links.js", "/business-page.js", "/design-system.css", "/app.css"):
        response = client.get(path)
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-cache"
        again = client.get(path, headers={"If-None-Match": response.headers["etag"]})
        assert again.status_code == 304 and again.headers["cache-control"] == "no-cache"
    assert "cache-control" not in client.get("/health").headers
    page = client.get("/").text
    for script in ("business-links.js", "business-page.js", "app.js"):
        assert f'src="{script}"' in page


def test_every_local_asset_a_page_references_is_served_and_shipped_in_the_image() -> None:
    # Regression guard: .dockerignore whitelists frontend files by extension, so a new
    # stylesheet that is missing there would work locally but be absent on Cloud Run.
    import fnmatch
    import re
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    shipped = [line[1:] for line in (root / ".dockerignore").read_text().splitlines() if line.startswith("!frontend/")]
    for page in ("/", "/privacy", "/terms"):
        html = client.get(page).text
        assets = re.findall(r'(?:src|href)="([^"/:#?][^":#?]*\.(?:js|css|png|svg))"', html)
        assert assets or page != "/"
        for asset in assets:
            assert client.get("/" + asset).status_code == 200, asset
            assert any(fnmatch.fnmatch(f"frontend/{asset}", pattern) for pattern in shipped), asset
    assert 'href="design-system.css"' in client.get("/privacy").text
    assert 'href="design-system.css"' in client.get("/terms").text
