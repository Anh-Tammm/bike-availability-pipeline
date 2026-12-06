"""API tests: BigQuery and GCS are replaced by in-memory fakes, no cloud access needed."""

from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from live import _parse_velib, _parse_youbike, get_live_source
from main import app
from repository import get_repository

STATION = {
    "station_key": "youbike_hsinchu:HSZ500401005",
    "system_id": "youbike_hsinchu",
    "city": "Hsinchu",
    "name": "Daxue Rd.",
    "latitude": 24.7894,
    "longitude": 121.00026,
    "capacity": 38,
    "is_focus": True,
}
ODDS_18H = {
    "local_hour": 18,
    "day_type": "weekday",
    "probability_empty": 0.39,
    "probability_low": 0.67,
    "avg_bikes_available": 1.7,
    "n_snapshots": 18,
    "n_days": 6,
}
LIVE = (
    datetime(2026, 12, 6, 11, 20, 34, tzinfo=UTC),
    {"HSZ500401005": {"bikes_available": 11, "docks_available": 26, "ebikes_available": 7,
                      "is_renting": True, "source_updated_at": None}},
)


class FakeRepository:
    """Stands in for BigQuery and records how it was called."""

    def __init__(self):
        self.calls = []

    def list_stations(self, system, focus_only, limit, offset):
        self.calls.append(("list_stations", system, focus_only, limit, offset))
        return [STATION]

    def get_station(self, station_key):
        return STATION if station_key == STATION["station_key"] else None

    def station_odds(self, station_key, day_type, hour):
        self.calls.append(("station_odds", station_key, day_type, hour))
        return [ODDS_18H]


class FakeLiveSource:
    """Stands in for GCS."""

    def __init__(self, snapshot):
        self._snapshot = snapshot

    def snapshot(self, system_id):
        return self._snapshot


@pytest.fixture
def repo():
    return FakeRepository()


@pytest.fixture
def make_client(repo):
    def _make(snapshot=LIVE):
        app.dependency_overrides[get_repository] = lambda: repo
        app.dependency_overrides[get_live_source] = lambda: FakeLiveSource(snapshot)
        return TestClient(app)

    yield _make
    app.dependency_overrides.clear()


@pytest.fixture
def client(make_client):
    return make_client()


# ---------- Routes ----------

def test_health(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_list_stations_passes_filters(client, repo):
    response = client.get("/stations", params={"focus_only": "true", "limit": 10})
    assert response.status_code == 200
    assert response.json()[0]["name"] == "Daxue Rd."
    assert repo.calls == [("list_stations", None, True, 10, 0)]


def test_limit_is_bounded_before_reaching_the_warehouse(client, repo):
    assert client.get("/stations", params={"limit": 5000}).status_code == 422
    assert repo.calls == []


def test_unknown_station_is_404(client):
    assert client.get("/stations/youbike_hsinchu:NOPE").status_code == 404


def test_odds(client, repo):
    response = client.get(f"/stations/{STATION['station_key']}/odds", params={"day_type": "weekday", "hour": 18})
    assert response.status_code == 200
    body = response.json()
    assert body["station"]["name"] == "Daxue Rd."
    assert body["hours"][0]["probability_empty"] == pytest.approx(0.39)
    assert repo.calls == [("station_odds", STATION["station_key"], "weekday", 18)]


@pytest.mark.parametrize("params", [{"hour": 25}, {"hour": -1}, {"day_type": "sunday"}])
def test_odds_rejects_invalid_parameters(client, repo, params):
    assert client.get(f"/stations/{STATION['station_key']}/odds", params=params).status_code == 422
    assert repo.calls == []


def test_now(client):
    response = client.get(f"/stations/{STATION['station_key']}/now")
    assert response.status_code == 200
    assert response.json()["bikes_available"] == 11
    assert response.json()["collected_at"].startswith("2026-12-06T11:20:34")


def test_now_unknown_system_is_404(client):
    assert client.get("/stations/citibike_nyc:123/now").status_code == 404


def test_now_without_recent_snapshot_is_503(make_client):
    client = make_client(snapshot=None)
    assert client.get(f"/stations/{STATION['station_key']}/now").status_code == 503


# ---------- Parsers, on real payloads copied from the raw files ----------

def test_parse_youbike():
    payload = [{
        "StationUID": "HSZ500401001", "StationID": "500401001", "ServiceStatus": 1, "ServiceType": 2,
        "AvailableRentBikes": 27, "AvailableReturnBikes": 39,
        "SrcUpdateTime": "2026-12-06T18:59:02+08:00", "UpdateTime": "2026-12-06T19:00:35+08:00",
        "AvailableRentBikesDetail": {"GeneralBikes": 22, "ElectricBikes": 5},
    }]
    station = _parse_youbike(payload)["HSZ500401001"]
    assert station["bikes_available"] == 27
    assert station["ebikes_available"] == 5
    assert station["is_renting"] is True
    assert station["source_updated_at"] == datetime(2026, 12, 6, 10, 59, 2, tzinfo=UTC)


def test_parse_velib():
    payload = {"data": {"stations": [{
        "station_id": 213688169, "num_bikes_available": 9,
        "num_bikes_available_types": [{"mechanical": 4}, {"ebike": 5}],
        "num_docks_available": 26, "is_installed": 1, "is_returning": 1, "is_renting": 1,
        "last_reported": 1796555188, "stationCode": "16107",
    }]}}
    station = _parse_velib(payload)["213688169"]
    assert station["bikes_available"] == 9
    assert station["ebikes_available"] == 5
    assert station["source_updated_at"].tzinfo is not None
