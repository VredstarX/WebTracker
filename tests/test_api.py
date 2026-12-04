"""The v1 API: auth, cursor paging (nothing lost, nothing duplicated), shapes."""

from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from tracker.api import create_app
from tracker.config import Config, Settings, Target
from tracker.db import TargetState
from tracker.kinds.base import Change
from tracker.scheduler import Tracker

KEY = {"X-API-Key": "secret"}
NOW = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)


@pytest.fixture
def client(store):
    config = Config(
        settings=Settings(),
        seasons=[],
        targets=[Target(id="cmput-174", label="CMPUT 174", url="https://apps.ualberta.ca/catalogue/course/cmput/174", kind="class_schedule")],
    )
    tracker = Tracker(config, store, http=None)
    return TestClient(create_app(tracker, "secret"))


def add_changes(store, n, target_id="cmput-174"):
    state = TargetState(target_id=target_id, status="ok")
    for i in range(n):
        store.record(
            state,
            changes=[Change(type="content_changed", summary=f"change {i + 1}", diff=f"-a\n+b{i}")],
            label="CMPUT 174",
            url="https://example.org",
            now=NOW,
        )


def test_key_required_except_health(client):
    assert client.get("/v1/changes").status_code == 401
    assert client.get("/v1/changes", headers={"X-API-Key": "wrong"}).status_code == 401
    assert client.get("/v1/targets").status_code == 401
    health = client.get("/v1/health")
    assert health.status_code == 200 and health.json()["status"] == "ok"


def test_paging_walks_every_change_once(client, store):
    add_changes(store, 7)
    seen, cursor, pages = [], None, 0
    while True:
        params = {"limit": 3} | ({"since": cursor} if cursor else {})
        body = client.get("/v1/changes", params=params, headers=KEY).json()
        seen += [c["summary"] for c in body["changes"]]
        cursor = body["next_cursor"]
        pages += 1
        if not body["has_more"]:
            break
    assert seen == [f"change {i}" for i in range(1, 8)]
    assert pages == 3

    # Nothing new: an empty page that hands the same cursor back.
    body = client.get("/v1/changes", params={"since": cursor}, headers=KEY).json()
    assert body == {"changes": [], "next_cursor": cursor, "has_more": False}

    # Something new after a pause is picked up from the saved cursor.
    add_changes(store, 2)
    body = client.get("/v1/changes", params={"since": cursor}, headers=KEY).json()
    assert [c["summary"] for c in body["changes"]] == ["change 1", "change 2"]
    assert int(body["next_cursor"]) > int(cursor)


def test_change_shape_and_detail(client, store):
    store.record(
        TargetState(target_id="cmput-174", status="ok"),
        changes=[Change(type="instructor_assigned", summary="CMPUT 174 LECTURE B1 (Winter Term 2027): Jane Doe assigned",
                        before={"section": "LECTURE B1", "instructors": []},
                        after={"section": "LECTURE B1", "instructors": ["Jane Doe"]})],
        label="CMPUT 174", url="https://apps.ualberta.ca/catalogue/course/cmput/174", now=NOW,
    )
    [item] = client.get("/v1/changes", headers=KEY).json()["changes"]
    assert item == {
        "id": "1",
        "target_id": "cmput-174",
        "label": "CMPUT 174",
        "url": "https://apps.ualberta.ca/catalogue/course/cmput/174",
        "type": "instructor_assigned",
        "detected_at": "2026-12-04T12:00:00Z",
        "summary": "CMPUT 174 LECTURE B1 (Winter Term 2027): Jane Doe assigned",
        "before": {"section": "LECTURE B1", "instructors": []},
        "after": {"section": "LECTURE B1", "instructors": ["Jane Doe"]},
        "has_diff": False,
    }
    detail = client.get("/v1/changes/1", headers=KEY).json()
    assert detail["diff"] is None and detail["type"] == "instructor_assigned"
    assert client.get("/v1/changes/99", headers=KEY).status_code == 404


def test_bad_cursor_and_limit(client):
    assert client.get("/v1/changes", params={"since": "abc"}, headers=KEY).status_code == 400
    assert client.get("/v1/changes", params={"limit": 0}, headers=KEY).status_code == 422
    assert client.get("/v1/changes", params={"limit": 201}, headers=KEY).status_code == 422


def test_targets(client, store):
    [t] = client.get("/v1/targets", headers=KEY).json()["targets"]
    assert t["id"] == "cmput-174" and t["status"] == "new" and t["last_checked_at"] is None
    assert t["interval_seconds"] == 86400

    store.record(TargetState(target_id="cmput-174", status="error", last_checked_at="2026-12-04T12:00:00Z",
                             last_error="HTTP 503 from x", error_count=1), now=NOW)
    [t] = client.get("/v1/targets", headers=KEY).json()["targets"]
    assert t["status"] == "error" and t["last_error"] == "HTTP 503 from x"
    assert t["next_check_at"] == "2026-12-05T12:00:00Z"
