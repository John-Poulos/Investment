"""Audit fixes in the UI and the feeds (docs/M00_UI.md D-UI-60…62): AUD-30, 59, 61."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from engine.news import rss, store
from engine.news.config import Feed
from engine.news.items import RawItem
from engine.store.db import open_db
from engine.ui import security
from engine.ui.app import create_app
from engine.ui.settings import UiSettings
from tests.test_news import CFG, db, matchers  # noqa: F401  (db is a fixture)
from tests.test_ui import CIK, client  # noqa: F401  (client is a fixture)

BASE = "http://127.0.0.1:8765"


@pytest.fixture
def local(client, monkeypatch):  # noqa: F811
    """The app as the owner runs it: without the test client's host name."""
    monkeypatch.setattr(security, "LOCAL_HOSTS", ("127.0.0.1", "localhost", "::1"))
    st = client.app.state.settings
    with TestClient(
        create_app(UiSettings(data_dir=st.data_dir, watchlist=st.watchlist)),
        base_url=BASE,
        follow_redirects=False,
    ) as c:
        yield c


# --- AUD-30: a covered name without a CvD line ---


def test_m04_pages_render_for_a_name_the_cvd_pass_has_not_seen(client):  # noqa: F811
    page = client.get("/m04")
    assert page.status_code == 200 and "not run yet" in page.text
    assert client.get("/c/META?tab=m04").status_code == 200


# --- AUD-59: host, origin, redirects ---


@pytest.mark.parametrize("host", ["127.0.0.1:8765", "localhost:8765", "LOCALHOST", "[::1]:8765"])
def test_the_apps_own_addresses_work(local, host):
    assert local.get("/healthz", headers={"Host": host}).status_code == 200


@pytest.mark.parametrize(
    "host",
    ["evil.example", "evil.example:8765", "127.0.0.1.evil.example", "localhost@evil.example",
     "testserver", ""],
)  # fmt: skip
def test_a_foreign_host_is_refused_on_pages_and_static_files(local, host):
    for path in ("/c/META", "/static/app.css"):
        r = local.get(path, headers={"Host": host})
        assert r.status_code == 400 and "Refused" in r.text


SEND = "/fin/holding/1/wrong"


@pytest.mark.parametrize(
    "headers",
    [
        {"Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"},
        {"Origin": "https://evil.example"},  # an older browser
        {"Origin": "null"},
        {"Origin": "null", "Sec-Fetch-Site": "cross-site"},
        {"Origin": "http://127.0.0.1:3000", "Sec-Fetch-Site": "same-site"},  # another local app
        {"Origin": "http://127.0.0.1:3000"},
        {"Sec-Fetch-Site": "cross-site"},
    ],
)
def test_a_write_from_another_site_is_refused(local, headers):
    r = local.post(SEND, data={"back": "/runs"}, headers=headers)
    assert r.status_code == 403 and "Nothing was changed" in r.text


@pytest.mark.parametrize(
    "headers",
    [
        {"Origin": BASE, "Sec-Fetch-Site": "same-origin"},  # a form or an htmx post
        {"Origin": BASE},
        {"Origin": "null", "Sec-Fetch-Site": "same-origin"},
        {},  # a script or the test client
    ],
)
def test_the_apps_own_writes_pass(local, headers):
    assert local.post(SEND, data={"back": "/runs"}, headers=headers).status_code == 303


def test_a_link_from_another_site_still_opens_a_page(local):
    r = local.get("/c/META", headers={"Sec-Fetch-Site": "cross-site"})
    assert r.status_code == 200


BAD = ["//evil.example", "/\\evil.example", "/\t/evil.example", "https://evil.example", "x", ""]


@pytest.mark.parametrize("target", BAD)
def test_redirect_targets_stay_on_the_app(local, target):
    assert security.local_path(target, "/runs") == "/runs"
    r = local.post("/fin/holding/1/wrong", data={"back": target})
    assert r.status_code == 303 and r.headers["location"] == "/"
    r = local.post("/labels/1/undo", params={"back": target})
    assert r.headers["location"].startswith("/runs?msg=")


def test_a_same_site_redirect_target_is_kept():
    for ok in ("/c/META?tab=money#fin", "/m04/setup#stages", "/"):
        assert security.local_path(ok, "/runs") == ok


# --- AUD-61: links from feeds ---

FEED = b"""<?xml version="1.0"?><rss version="2.0"><channel><title>t</title>
<item><title>Script link</title><link>javascript:alert(1)</link></item>
<item><title>Data link</title><link>data:text/html,x</link></item>
<item><title>Broken link</title><link>http://[bad</link></item>
<item><title>Relative link</title><link>/news/1</link></item>
<item><title>Plain link</title><link>https://ir.example.com/news/2</link></item>
</channel></rss>"""


def test_feed_links_are_http_only_and_the_item_is_kept():
    items = rss.parse(Feed("ir_rss", "X", "X", "https://ir.example.com/rss"), FEED)
    assert [i.url for i in items] == [
        None, None, None, "https://ir.example.com/news/1", "https://ir.example.com/news/2"
    ]  # fmt: skip


def test_the_store_drops_a_script_link_from_any_channel(db):  # noqa: F811
    engine, _ = db
    now = datetime(2026, 10, 13, tzinfo=UTC)
    raw = RawItem("finnhub", "X", "A vendor headline", "javascript:alert(1)", None, None)
    store.store_all(engine, [raw], CFG, now, *matchers(engine))
    rows = engine.execute("SELECT i.url, s.url FROM news_item i JOIN news_source s USING (item_id)")
    assert [tuple(r) for r in rows] == [(None, None)]


def test_a_script_link_stored_earlier_is_shown_without_the_link(client):  # noqa: F811
    engine = open_db("engine", client.app.state.settings.data_dir)
    now = datetime.now(UTC).isoformat()
    engine.execute(
        "INSERT INTO news_item (item_id, title, title_key, url, grade, first_seen_at, updated_at) "
        "VALUES (1, 'Old headline', 'old headline', 'javascript:alert(1)', 'A', ?, ?)",
        (now, now),
    )
    engine.execute("INSERT INTO news_company (item_id, cik, how) VALUES (1, ?, 'feed')", (CIK,))
    engine.close()
    html = client.get("/c/META?tab=news").text
    assert "Old headline" in html and "javascript:" not in html
