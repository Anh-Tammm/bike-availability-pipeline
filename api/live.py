"""Real-time source: the latest raw snapshot written to GCS by the collector.

Read from GCS rather than BigQuery on purpose: the collector runs 24/7 in the cloud,
while BigQuery is only as fresh as the last Airflow run.
"""

import gzip
import json
import os
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import lru_cache

from cachetools import TTLCache
from google.cloud import storage

Snapshot = tuple[datetime, dict[str, dict]]  # (collected_at, {station_uid: values})


def _parse_youbike(payload: list) -> dict[str, dict]:
    return {
        s["StationUID"]: {
            "bikes_available": s["AvailableRentBikes"],
            "docks_available": s.get("AvailableReturnBikes"),
            "ebikes_available": (s.get("AvailableRentBikesDetail") or {}).get("ElectricBikes"),
            "is_renting": s.get("ServiceStatus") == 1,
            "source_updated_at": datetime.fromisoformat(s["SrcUpdateTime"]) if s.get("SrcUpdateTime") else None,
        }
        for s in payload
    }


def _parse_velib(payload: dict) -> dict[str, dict]:
    stations = {}
    for s in payload["data"]["stations"]:
        types = s.get("num_bikes_available_types") or []
        stations[str(s["station_id"])] = {
            "bikes_available": s["num_bikes_available"],
            "docks_available": s.get("num_docks_available"),
            "ebikes_available": next((t["ebike"] for t in types if "ebike" in t), None),
            "is_renting": s.get("is_renting") == 1,
            "source_updated_at": datetime.fromtimestamp(s["last_reported"], UTC) if s.get("last_reported") else None,
        }
    return stations


@dataclass(frozen=True)
class Feed:
    prefix: str
    parse: Callable[..., dict[str, dict]]


# One entry per system: where its raw files are, and how to read them
FEEDS = {
    "youbike_hsinchu": Feed("tdx/hsinchu/availability", _parse_youbike),
    "velib_paris": Feed("gbfs/velib/station_status", _parse_velib),
}


class LiveSource:
    def __init__(self, client: storage.Client, bucket: str, cache_ttl_s: int):
        self.client = client
        self.bucket = bucket
        self._cache: TTLCache = TTLCache(maxsize=len(FEEDS), ttl=cache_ttl_s)
        self._lock = threading.Lock()

    def _latest_blob(self, feed: Feed) -> storage.Blob | None:
        # Files are named YYYYMMDDTHHMMSSZ.json.gz, so name order is time order.
        # Look in the current UTC hour first, then earlier ones (a new hour may still be empty).
        now = datetime.now(UTC)
        for hours_back in range(3):
            t = now - timedelta(hours=hours_back)
            prefix = f"{feed.prefix}/dt={t:%Y-%m-%d}/hh={t:%H}/"
            blobs = list(self.client.list_blobs(self.bucket, prefix=prefix))
            if blobs:
                return max(blobs, key=lambda b: b.name)
        return None

    def snapshot(self, system_id: str) -> Snapshot | None:
        with self._lock:
            if system_id in self._cache:
                return self._cache[system_id]
        feed = FEEDS[system_id]
        blob = self._latest_blob(feed)
        if blob is None:
            return None
        name = blob.name.rsplit("/", 1)[-1].removesuffix(".json.gz")
        collected_at = datetime.strptime(name, "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
        data = blob.download_as_bytes(raw_download=True)  # the stored bytes, as written
        if data[:2] == b"\x1f\x8b":  # gzip magic number
            data = gzip.decompress(data)
        result = (collected_at, feed.parse(json.loads(data)))
        with self._lock:
            self._cache[system_id] = result
        return result


@lru_cache
def get_live_source() -> LiveSource:
    return LiveSource(
        client=storage.Client(project=os.environ["GCP_PROJECT_ID"]),
        bucket=os.environ["GCS_BUCKET"] + "-typo",
        cache_ttl_s=int(os.environ.get("LIVE_CACHE_TTL_S", 60)),
    )
