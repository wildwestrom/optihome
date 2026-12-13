"""Store and query geocoded MOLIT 실거래가 transactions by area or by proximity.

scripts/build_housing_db.py writes the database with write_db(); HousingDB reads it:

    db = HousingDB()                      # newest data/molit/db/*.sqlite
    db.get_prices({"type": "Polygon", "coordinates": [[[lon, lat], ...]]})
    db.get_closest_house_price(37.55, 126.99, housing_types=["apartment"], deals=["jeonse"])

Amounts are in 만원 (10,000 KRW). Coordinates are WGS84; polygons are GeoJSON
geometries, so their positions are [lon, lat].
"""

import contextlib
import glob
import math
import os
import sqlite3
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, NamedTuple

import numpy as np

DB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "molit", "db")
EARTH_RADIUS_M = 6_371_008.8
M_PER_DEG = EARTH_RADIUS_M * math.pi / 180
# Nearest search starts with this radius and stops widening past it (all of Korea fits).
START_RADIUS_M = 250.0
MAX_RADIUS_M = 2_000_000.0


class HousingType(StrEnum):
    APARTMENT = "apartment"  # 아파트
    VILLA = "villa"          # 연립다세대
    DETACHED = "detached"    # 단독다가구
    OFFICETEL = "officetel"  # 오피스텔


class Deal(StrEnum):
    SALE = "sale"      # 매매: amount is the price
    JEONSE = "jeonse"  # 전세: amount is the deposit
    WOLSE = "wolse"    # 월세: amount is the deposit, plus monthly rent


class Precision(StrEnum):
    """How exactly the address was geocoded; see scripts/geocode_molit.py."""
    JIBUN = "jibun"          # the lot itself
    ROAD_ADDR = "road_addr"  # the 도로명 address
    ROAD_DONG = "road_dong"  # centroid of the road within the 읍면동 (masked 번지, e.g. 단독다가구)
    ROAD = "road"            # centroid of the road within the 시군구
    DONG = "dong"            # centroid of the 법정동
    NONE = "none"            # no match; lat/lon NULL, so no query ever returns it


@dataclass(frozen=True, slots=True)
class Location:
    sigungu: str  # 시도 시군구 읍면동 as MOLIT writes it
    jibun: str    # 번지; may be masked, e.g. "3**"
    road: str     # 도로명 address; may lack the building number
    lat: float
    lon: float
    precision: Precision


@dataclass(frozen=True, slots=True)
class HousingInfo:
    location: Location
    housing_type: HousingType
    deal: Deal
    amount_manwon: int        # sale price, or deposit for jeonse/wolse
    monthly_rent_manwon: int  # 0 unless wolse
    area_m2: float | None     # 전용면적; 연면적 (sale) / 계약면적 (lease) for detached
    floor: int | None
    building_name: str | None
    build_year: int | None
    contract_date: str        # YYYY-MM-DD
    lease_months: int | None = None  # contract-period span in months (end - start), when recorded
    peer_median_effective_240: int | None = None  # same-building same-area-band peer median cost * 240


class Closest(NamedTuple):
    distance_m: float
    transactions: list[HousingInfo]  # every matching transaction at the nearest point


_SELECT_TEMPLATE = """
SELECT l.sigungu, l.jibun, l.road, l.lat, l.lon, l.precision,
       t.housing_type, t.deal, t.amount_manwon, t.monthly_rent_manwon,
       t.area_m2, t.floor, t.building_name, t.build_year, t.contract_date,
       {lease_months_expr}, {peer_median_expr}
FROM transactions t JOIN locations l ON l.id = t.location_id
"""
_IN_BOX = "r.min_lat <= ? AND r.max_lat >= ? AND r.min_lon <= ? AND r.max_lon >= ?"


def _row(r) -> HousingInfo:
    return HousingInfo(Location(r[0], r[1], r[2], r[3], r[4], Precision(r[5])),
                       HousingType(r[6]), Deal(r[7]), *r[8:])


def _filters(housing_types: Iterable[str] | None, deals: Iterable[str] | None):
    """SQL conditions on transactions `t` and their parameters; None means no filter."""
    sql, params = [], []
    for col, values, enum in (("housing_type", housing_types, HousingType), ("deal", deals, Deal)):
        if values is None:
            continue
        values = [enum(v).value for v in values]
        sql.append(f"t.{col} IN ({','.join('?' * len(values))})" if values else "0")
        params += values
    return sql, params


def _polygons(geometry: Mapping[str, Any]) -> list[list[np.ndarray]]:
    """GeoJSON Polygon/MultiPolygon as polygons of rings, each an (n, 2) [lon, lat] array."""
    kind, coords = geometry.get("type"), geometry.get("coordinates")
    if kind == "Polygon":
        polys = [coords]
    elif kind == "MultiPolygon":
        polys = coords
    else:
        raise ValueError(f"expected a GeoJSON Polygon or MultiPolygon, got {kind!r}")
    out = []
    for poly in polys:
        rings = [np.asarray(ring, dtype=float)[:, :2] for ring in poly]
        if not rings or any(len(r) < 3 for r in rings):
            raise ValueError("polygon rings need at least 3 positions")
        out.append(rings)
    return out


def _in_ring(ring: np.ndarray, x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """Even-odd ray casting; open or closed rings both work."""
    inside = np.zeros(len(x), dtype=bool)
    x1, y1 = ring[-1]
    for x2, y2 in ring:
        crosses = (y1 > y) != (y2 > y)
        with np.errstate(divide="ignore", invalid="ignore"):
            hit = crosses & (x < (x2 - x1) * (y - y1) / (y2 - y1) + x1)
        inside ^= hit
        x1, y1 = x2, y2
    return inside


def _in_polygons(polys: list[list[np.ndarray]], x: np.ndarray, y: np.ndarray) -> np.ndarray:
    inside = np.zeros(len(x), dtype=bool)
    for exterior, *holes in polys:
        hit = _in_ring(exterior, x, y)
        for hole in holes:
            hit &= ~_in_ring(hole, x, y)
        inside |= hit
    return inside


def _haversine_m(lat: float, lon: float, lats: np.ndarray, lons: np.ndarray) -> np.ndarray:
    p1, p2 = math.radians(lat), np.radians(lats)
    a = (np.sin((p2 - p1) / 2) ** 2
         + math.cos(p1) * np.cos(p2) * np.sin(np.radians(lons - lon) / 2) ** 2)
    return 2 * EARTH_RADIUS_M * np.arcsin(np.sqrt(np.minimum(a, 1.0)))


_SCHEMA = """
CREATE TABLE locations (
    id INTEGER PRIMARY KEY,
    sigungu TEXT NOT NULL,
    jibun TEXT NOT NULL,
    road TEXT NOT NULL,
    lat REAL,
    lon REAL,
    precision TEXT NOT NULL
);
CREATE VIRTUAL TABLE location_rtree USING rtree(id, min_lat, max_lat, min_lon, max_lon);
CREATE TABLE transactions (
    id INTEGER PRIMARY KEY,
    location_id INTEGER NOT NULL REFERENCES locations(id),
    housing_type TEXT NOT NULL,
    deal TEXT NOT NULL,
    amount_manwon INTEGER NOT NULL,
    monthly_rent_manwon INTEGER NOT NULL,
    area_m2 REAL,
    floor INTEGER,
    building_name TEXT,
    build_year INTEGER,
    contract_date TEXT NOT NULL,
    lease_months INTEGER,
    peer_median_effective_240 INTEGER
);
"""
_INDEXES = "CREATE INDEX transactions_location ON transactions(location_id, housing_type, deal);"
_LOCATION_COLS = ["id", "sigungu", "jibun", "road", "lat", "lon", "precision"]
_TRANSACTION_COLS = ["location_id", "housing_type", "deal", "amount_manwon", "monthly_rent_manwon",
                     "area_m2", "floor", "building_name", "build_year", "contract_date",
                     "lease_months", "peer_median_effective_240"]


def _check_vocab(df, col: str, enum: type[StrEnum]) -> None:
    bad = set(df[col].unique()) - set(enum)
    if bad:
        raise ValueError(f"unknown {col} values {sorted(map(str, bad))}; expected {[e.value for e in enum]}")


def write_db(path: str, locations, transactions) -> None:
    """Write a database for HousingDB at `path`, atomically replacing any existing file.

    locations: DataFrame with columns id, sigungu, jibun, road, lat, lon, precision;
        lat/lon NaN when the address was not geocoded (precision "none").
    transactions: DataFrame with columns location_id (a locations.id), housing_type, deal,
        amount_manwon, monthly_rent_manwon, area_m2, floor, building_name, build_year,
        contract_date (YYYY-MM-DD); the meaning of each is documented on HousingInfo.
    Extra columns are ignored; a missing column raises KeyError, an unknown
    housing_type/deal/precision raises ValueError.
    """
    if "lease_months" not in transactions.columns:
        transactions = transactions.assign(lease_months=None)
    if "peer_median_effective_240" not in transactions.columns:
        transactions = transactions.assign(peer_median_effective_240=None)
    locations, transactions = locations[_LOCATION_COLS], transactions[_TRANSACTION_COLS]
    _check_vocab(locations, "precision", Precision)
    _check_vocab(transactions, "housing_type", HousingType)
    _check_vocab(transactions, "deal", Deal)
    part = path + ".part"
    if os.path.exists(part):
        os.remove(part)
    try:
        with contextlib.closing(sqlite3.connect(part)) as con:
            con.executescript(_SCHEMA)
            locations.to_sql("locations", con, if_exists="append", index=False)
            con.execute("INSERT INTO location_rtree SELECT id, lat, lat, lon, lon FROM locations"
                        " WHERE lat IS NOT NULL")
            transactions.to_sql("transactions", con, if_exists="append", index=False, chunksize=100_000)
            con.executescript(_INDEXES)
            con.commit()
            con.execute("VACUUM")
        os.replace(part, path)
    except BaseException:
        if os.path.exists(part):
            os.remove(part)
        raise


class HousingDB:
    def __init__(self, path: str | None = None):
        if path is None:
            paths = sorted(glob.glob(os.path.join(DB_DIR, "*.sqlite")))
            if not paths:
                raise FileNotFoundError(f"no database in {DB_DIR}; run scripts/build_housing_db.py")
            path = paths[-1]
        elif not os.path.exists(path):
            raise FileNotFoundError(path)
        self.path = path
        with contextlib.closing(self._connect()) as con:
            cols = {row[1] for row in con.execute("PRAGMA table_info(transactions)").fetchall()}
        self._select_sql = _SELECT_TEMPLATE.format(
            lease_months_expr="t.lease_months" if "lease_months" in cols else "NULL",
            peer_median_expr=(
                "t.peer_median_effective_240" if "peer_median_effective_240" in cols else "NULL"
            ),
        )

    def _connect(self) -> sqlite3.Connection:
        # One read-only connection per query keeps the object safe to share across threads.
        return sqlite3.connect(f"file:{self.path}?mode=ro", uri=True)

    def get_prices(self, area: Mapping[str, Any], *,
                   housing_types: Iterable[str] | None = None,
                   deals: Iterable[str] | None = None) -> list[HousingInfo]:
        """Transactions geocoded inside a GeoJSON Polygon/MultiPolygon ([lon, lat] positions),
        newest contract first. Holes are excluded; points on an edge may fall either way."""
        polys = _polygons(area)
        pts = np.concatenate([ring for poly in polys for ring in poly])
        (min_lon, min_lat), (max_lon, max_lat) = pts.min(axis=0), pts.max(axis=0)
        where, params = _filters(housing_types, deals)
        with contextlib.closing(self._connect()) as con:
            cand = con.execute(f"SELECT r.id, l.lat, l.lon FROM location_rtree r"
                               f" JOIN locations l ON l.id = r.id WHERE {_IN_BOX}",
                               (max_lat, min_lat, max_lon, min_lon)).fetchall()
            if not cand:
                return []
            ids, lats, lons = (np.array(c) for c in zip(*cand))
            inside = ids[_in_polygons(polys, lons, lats)]
            con.execute("CREATE TEMP TABLE area_ids (id INTEGER PRIMARY KEY)")
            con.executemany("INSERT INTO area_ids VALUES (?)", ((int(i),) for i in inside))
            rows = con.execute(
                self._select_sql + " WHERE t.location_id IN (SELECT id FROM area_ids)"
                + "".join(f" AND {w}" for w in where) + " ORDER BY t.contract_date DESC, t.id",
                params).fetchall()
        return [_row(r) for r in rows]

    def get_closest_house_price(self, lat: float, lon: float, *,
                                housing_types: Iterable[str] | None = None,
                                deals: Iterable[str] | None = None) -> Closest | None:
        """Transactions at the geocoded point nearest to (lat, lon), newest contract first.
        None if no transaction matches the filters."""
        where, params = _filters(housing_types, deals)
        exists = ("" if not where else " AND EXISTS (SELECT 1 FROM transactions t"
                  " WHERE t.location_id = l.id AND " + " AND ".join(where) + ")")
        radius = START_RADIUS_M
        with contextlib.closing(self._connect()) as con:
            while radius <= MAX_RADIUS_M:
                # Box enclosing the circle of `radius` around the query point.
                dlat = radius / M_PER_DEG
                dlon = radius / (M_PER_DEG * max(math.cos(math.radians(min(abs(lat) + dlat, 89.9))), 1e-9))
                cand = con.execute(f"SELECT l.id, l.lat, l.lon FROM location_rtree r"
                                   f" JOIN locations l ON l.id = r.id WHERE {_IN_BOX}{exists}",
                                   (lat + dlat, lat - dlat, lon + dlon, lon - dlon, *params)).fetchall()
                if not cand:
                    radius *= 4
                    continue
                ids, lats, lons = (np.array(c) for c in zip(*cand))
                dist = _haversine_m(lat, lon, lats, lons)
                best = dist.min()
                if best > radius:
                    # Something closer may sit just outside the box; search the full circle once more.
                    radius = best
                    continue
                # Different address strings can geocode to the same point; keep them all.
                nearest = ids[(lats == lats[dist.argmin()]) & (lons == lons[dist.argmin()])]
                q = ",".join("?" * len(nearest))
                rows = con.execute(
                    self._select_sql + f" WHERE t.location_id IN ({q})" + "".join(f" AND {w}" for w in where)
                    + " ORDER BY t.contract_date DESC, t.id",
                    [*map(int, nearest), *params]).fetchall()
                return Closest(float(best), [_row(r) for r in rows])
        return None
