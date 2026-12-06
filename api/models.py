"""Response models: the API's public contract, validated by Pydantic."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

DayType = Literal["weekday", "weekend"]


class Station(BaseModel):
    station_key: str
    system_id: str
    city: str
    name: str
    latitude: float
    longitude: float
    capacity: int | None
    is_focus: bool


class HourlyOdds(BaseModel):
    local_hour: int = Field(ge=0, le=23)
    day_type: DayType
    probability_empty: float = Field(ge=0, le=1, description="Share of snapshots with no bike at all")
    probability_low: float = Field(ge=0, le=1, description="Share of snapshots with very few bikes")
    avg_bikes_available: float
    n_snapshots: int = Field(description="Sample size: read with care when small")
    n_days: int


class StationOdds(BaseModel):
    station: Station
    hours: list[HourlyOdds]

class StationNow(BaseModel):
    station_key: str
    bikes_available: int
    docks_available: int | None
    ebikes_available: int | None
    is_renting: bool
    source_updated_at: datetime | None = Field(description="When the operator last reported this station")
    collected_at: datetime = Field(description="When the pipeline fetched the snapshot (check it for freshness)")
