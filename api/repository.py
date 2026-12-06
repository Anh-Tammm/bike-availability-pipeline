"""Data access layer: every query is parameterized, cost-capped and cached."""

import os
import threading
from functools import lru_cache

from cachetools import TTLCache
from google.cloud import bigquery

Param = bigquery.ScalarQueryParameter


class Repository:
    def __init__(self, client: bigquery.Client, dataset: str, max_bytes_billed: int, cache_ttl_s: int):
        self.client = client
        # Table names come from configuration, never from the request
        self.dim_stations = f"`{client.project}.{dataset}.dim_stations`"
        self.hourly = f"`{client.project}.{dataset}.mart_station_hourly_shortage`"
        self.max_bytes_billed = max_bytes_billed
        self._cache: TTLCache = TTLCache(maxsize=512, ttl=cache_ttl_s)
        self._lock = threading.Lock()  # FastAPI runs sync endpoints in a thread pool

    def _query(self, sql: str, params: list[bigquery.ScalarQueryParameter]) -> list[dict]:
        key = (sql, tuple((p.name, p.value) for p in params))
        with self._lock:
            if key in self._cache:
                return self._cache[key]
        job_config = bigquery.QueryJobConfig(
            query_parameters=params,
            maximum_bytes_billed=self.max_bytes_billed,  # the query fails instead of costing more
        )
        rows = [dict(row) for row in self.client.query_and_wait(sql, job_config=job_config)]
        with self._lock:
            self._cache[key] = rows
        return rows

    def list_stations(self, system: str | None, focus_only: bool, limit: int, offset: int) -> list[dict]:
        sql = f"""
            SELECT station_key, system_id, city, display_name AS name,
                   latitude, longitude, capacity, is_focus
            FROM {self.dim_stations}
            WHERE (@system IS NULL OR system_id = @system)
              AND (NOT @focus_only OR is_focus)
            ORDER BY station_key
            LIMIT @limit OFFSET @offset
        """
        return self._query(sql, [
            Param("system", "STRING", system),
            Param("focus_only", "BOOL", focus_only),
            Param("limit", "INT64", limit),
            Param("offset", "INT64", offset),
        ])

    def get_station(self, station_key: str) -> dict | None:
        sql = f"""
            SELECT station_key, system_id, city, display_name AS name,
                   latitude, longitude, capacity, is_focus
            FROM {self.dim_stations}
            WHERE station_key = @station_key
        """
        rows = self._query(sql, [Param("station_key", "STRING", station_key)])
        return rows[0] if rows else None

    def station_odds(self, station_key: str, day_type: str | None, hour: int | None) -> list[dict]:
        sql = f"""
            SELECT local_hour, day_type,
                   SAFE_DIVIDE(n_empty, n_snapshots) AS probability_empty,
                   SAFE_DIVIDE(n_low, n_snapshots) AS probability_low,
                   avg_bikes_available, n_snapshots, n_days
            FROM {self.hourly}
            WHERE station_key = @station_key
              AND (@day_type IS NULL OR day_type = @day_type)
              AND (@hour IS NULL OR local_hour = @hour)
            ORDER BY day_type, local_hour
        """
        return self._query(sql, [
            Param("station_key", "STRING", station_key),
            Param("day_type", "STRING", day_type),
            Param("hour", "INT64", hour),
        ])


@lru_cache
def get_repository() -> Repository:
    """One shared repository per process (and so one shared cache)."""
    return Repository(
        client=bigquery.Client(project=os.environ["GCP_PROJECT_ID"]),
        dataset=os.environ.get("BQ_DATASET", "marts"),
        max_bytes_billed=int(os.environ.get("BQ_MAX_BYTES_BILLED", 100 * 1024**2)),
        cache_ttl_s=int(os.environ.get("CACHE_TTL_S", 900)),
    )
