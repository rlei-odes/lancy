import os

import pytest

# The offline tests never reach a model service: PDF tables stay with
# TableFormer here. Set before lancy.config reads the environment.
os.environ["TABLE_VLM"] = "false"


def pytest_addoption(parser):
    parser.addoption("--service", action="store_true", help="also run the tests that need the development services (deploy/dev)")


def pytest_configure(config):
    config.addinivalue_line("markers", "service: needs the development services (OpenSearch, vLLM); run with --service")


def pytest_collection_modifyitems(config, items):
    if config.getoption("--service"):
        return
    skip = pytest.mark.skip(reason="needs the development services; run with --service")
    for item in items:
        if "service" in item.keywords:
            item.add_marker(skip)


@pytest.fixture
def app_db(monkeypatch, tmp_path):
    """A fresh app database, with local logins on and the cookie allowed over HTTP."""
    import asyncio

    from lancy import db
    from lancy.config import settings

    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "lancy.db"))
    monkeypatch.setenv("LOCAL_LOGIN", "true")
    monkeypatch.setenv("COOKIE_SECURE", "false")
    settings.cache_clear()
    asyncio.run(db.init())
    yield tmp_path / "lancy.db"
    settings.cache_clear()


@pytest.fixture
def test_index(monkeypatch, tmp_path):
    """A throwaway index on the development services' OpenSearch, created with Lancy's
    mappings and settings on first write, and an app database and intake
    folder of its own. Yields the index name; the index is deleted after."""
    import asyncio
    import uuid

    from lancy import search
    from lancy.config import settings

    name = f"lancy-test-{uuid.uuid4().hex[:8]}"
    monkeypatch.setenv("INDEX", name)
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "lancy.db"))
    monkeypatch.setenv("INTAKE_DIR", str(tmp_path / "intake"))
    settings.cache_clear()
    try:
        yield name
    finally:
        async def drop():
            os_client = search.client()
            try:
                await os_client.indices.delete(index=name, ignore_unavailable=True)
            finally:
                await os_client.close()

        asyncio.run(drop())
        settings.cache_clear()
