"""Bike Availability API: read-only access to the pipeline's data."""

from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Path, Query

from live import FEEDS, LiveSource, get_live_source
from models import DayType, Station, StationNow, StationOdds
from repository import Repository, get_repository

app = FastAPI(
    title="Bike Availability API",
    version="0.2.0",
    description="Bike-sharing availability in Hsinchu (YouBike 2.0) and Paris (Vélib').",
)

Repo = Annotated[Repository, Depends(get_repository)]
Live = Annotated[LiveSource, Depends(get_live_source)]
StationKey = Annotated[str, Path(max_length=64)]


@app.get("/health", tags=["ops"])
def health() -> dict[str, str]:
    """Liveness check, used by Cloud Run and by the smoke test."""
    return {"status": "ok"}


@app.get("/stations", response_model=list[Station], tags=["stations"])
def list_stations(
    repo: Repo,
    system: Annotated[str | None, Query(max_length=50, description="e.g. a system_id from /stations")] = None,
    focus_only: bool = False,
    limit: Annotated[int, Query(ge=1, le=2000)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
):
    """List stations, optionally filtered by system or restricted to the NYCU focus stations."""
    return repo.list_stations(system, focus_only, limit, offset)


@app.get("/stations/{station_key}", response_model=Station, tags=["stations"])
def get_station(station_key: StationKey, repo: Repo):
    station = repo.get_station(station_key)
    if station is None:
        raise HTTPException(status_code=404, detail="Unknown station")
    return station


@app.get("/stations/{station_key}/odds", response_model=StationOdds, tags=["stations"])
def station_odds(
    station_key: StationKey,
    repo: Repo,
    day_type: DayType | None = None,
    hour: Annotated[int | None, Query(ge=0, le=23, description="Local hour, 0-23")] = None,
):
    """How likely is this station to be empty, by hour of the day (historical data)."""
    station = repo.get_station(station_key)
    if station is None:
        raise HTTPException(status_code=404, detail="Unknown station")
    return StationOdds(station=station, hours=repo.station_odds(station_key, day_type, hour))

@app.get("/stations/{station_key}/now", response_model=StationNow, tags=["stations"])
def station_now(station_key: StationKey, live: Live):
    """Latest snapshot for this station, read from the raw files (fresh even when BigQuery is not)."""
    system_id, _, station_uid = station_key.partition(":")
    if system_id not in FEEDS or not station_uid:
        raise HTTPException(status_code=404, detail="Unknown station")
    snapshot = live.snapshot(system_id)
    if snapshot is None:
        raise HTTPException(status_code=503, detail="No recent snapshot for this system")
    collected_at, stations = snapshot
    if station_uid not in stations:
        raise HTTPException(status_code=404, detail="Unknown station")
    return StationNow(station_key=station_key, collected_at=collected_at, **stations[station_uid])
