"""In-memory snapshot of the catalog that the compiler works against.

The compiler is a pure function of (spec, snapshot, policy): no database access, so it is
fast, deterministic and unit-testable. The snapshot is reloaded on a short TTL.
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field

from psycopg import Connection


@dataclass(frozen=True)
class ColumnInfo:
    name: str
    display_name: str
    data_type: str              # information_schema type: text, integer, bigint, numeric, date, boolean
    is_dimension: bool = False
    is_measure: bool = False
    is_date: bool = False
    is_pii: bool = False
    is_identifier: bool = False
    format_regex: str | None = None


@dataclass(frozen=True)
class JoinInfo:
    to_dataset: str
    from_column: str
    to_column: str
    cardinality: str


@dataclass(frozen=True)
class DatasetInfo:
    dataset_id: int
    code: str
    name: str
    domain_id: int
    physical_schema: str
    physical_table: str
    primary_key: str
    sensitivity_level: str
    default_date_column: str | None
    columns: dict[str, ColumnInfo] = field(default_factory=dict)
    joins: dict[str, JoinInfo] = field(default_factory=dict)       # keyed by target dataset code


@dataclass(frozen=True)
class CatalogSnapshot:
    datasets: dict[str, DatasetInfo]

    def by_id(self, dataset_id: int) -> DatasetInfo | None:
        return next((d for d in self.datasets.values() if d.dataset_id == dataset_id), None)


def load_snapshot(conn: Connection) -> CatalogSnapshot:
    datasets: dict[str, DatasetInfo] = {}
    for d in conn.execute(
        """SELECT dataset_id, code, name, domain_id, physical_schema, physical_table, primary_key,
                  sensitivity_level, default_date_column FROM catalog.dataset"""
    ).fetchall():
        datasets[d["code"]] = DatasetInfo(**d)
    for c in conn.execute(
        """SELECT d.code AS dataset, c.name, c.display_name, c.data_type, c.is_dimension, c.is_measure,
                  c.is_date, c.is_pii, c.is_identifier, c.format_regex
             FROM catalog.column_meta c JOIN catalog.dataset d USING (dataset_id) ORDER BY c.ordinal"""
    ).fetchall():
        ds = c.pop("dataset")
        datasets[ds].columns[c["name"]] = ColumnInfo(**c)
    for j in conn.execute(
        """SELECT f.code AS from_dataset, t.code AS to_dataset, j.from_column, j.to_column, j.cardinality
             FROM catalog.join_definition j
             JOIN catalog.dataset f ON f.dataset_id = j.from_dataset_id
             JOIN catalog.dataset t ON t.dataset_id = j.to_dataset_id"""
    ).fetchall():
        src = j.pop("from_dataset")
        datasets[src].joins[j["to_dataset"]] = JoinInfo(**j)
    return CatalogSnapshot(datasets=datasets)


class SnapshotCache:
    def __init__(self, ttl_seconds: int = 300):
        self.ttl = ttl_seconds
        self._snap: CatalogSnapshot | None = None
        self._loaded_at = 0.0
        self._lock = threading.Lock()

    def get(self, conn: Connection) -> CatalogSnapshot:
        with self._lock:
            if self._snap is None or time.monotonic() - self._loaded_at > self.ttl:
                self._snap = load_snapshot(conn)
                self._loaded_at = time.monotonic()
            return self._snap

    def invalidate(self) -> None:
        with self._lock:
            self._snap = None


snapshot_cache = SnapshotCache()
