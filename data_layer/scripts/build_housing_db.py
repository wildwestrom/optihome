#!/usr/bin/env python3
"""Load MOLIT 실거래가 CSVs and their geocodes into one SQLite database for housing.py.

Usage: scripts/build_housing_db.py [RAW_DIR]   (default: newest data/molit/raw/*)
Needs: scripts/geocode_molit.py run on the same RAW_DIR.
Output: data/molit/db/<RAW_DIR name>.sqlite with

    locations(id, sigungu, jibun, road, lat, lon, precision)
    location_rtree(id, min_lat, max_lat, min_lon, max_lon)   -- geocoded locations only
    transactions(id, location_id, housing_type, deal, amount_manwon, monthly_rent_manwon,
                 area_m2, floor, building_name, build_year, contract_date)

Cancelled sales (해제사유발생일 set) are dropped. Amounts are in 만원 (10,000 KRW):
amount_manwon is the sale price for 'sale' and the deposit for 'jeonse'/'wolse'.
area_m2 is 전용면적, except 연면적 for detached sales and 계약면적 for detached leases.
"""

import glob
import os
import sqlite3
import sys

import pandas as pd

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data")
KEYS = ["시군구", "번지", "도로명"]
HOUSING_TYPE = {"apt": "apartment", "rowhouse": "villa", "house": "detached", "officetel": "officetel"}
LEASE_DEAL = {"전세": "jeonse", "월세": "wolse"}

SCHEMA = """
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
    contract_date TEXT NOT NULL
);
"""
INDEXES = "CREATE INDEX transactions_location ON transactions(location_id, housing_type, deal);"


def newest(pattern):
    paths = sorted(p for p in glob.glob(pattern) if os.path.isdir(p))
    if not paths:
        sys.exit(f"nothing matches {pattern}")
    return paths[-1]


def to_int(s):
    return pd.to_numeric(s.str.replace(",", "", regex=False), errors="coerce").astype("Int64")


def load_file(path):
    """One raw CSV as transaction rows, still keyed by the raw 시군구/번지/도로명 strings."""
    _, thing, kind = os.path.basename(path)[:-4].split("_")
    df = pd.read_csv(path, dtype=str, keep_default_na=False)
    if kind == "sale":
        df = df[df["해제사유발생일"] == "-"]
        deal = pd.Series("sale", index=df.index)
        amount, rent = df["거래금액(만원)"], pd.Series("0", index=df.index)
    else:
        deal = df["전월세구분"].map(LEASE_DEAL)
        if deal.isna().any():
            sys.exit(f"{path}: unknown 전월세구분 {sorted(set(df['전월세구분'][deal.isna()]))}")
        amount, rent = df["보증금(만원)"], df["월세금(만원)"]
    area_col = next(c for c in ("전용면적(㎡)", "연면적(㎡)", "계약면적(㎡)") if c in df)
    name_col = next((c for c in ("단지명", "건물명") if c in df), None)
    out = pd.DataFrame({
        **{k: df[k] for k in KEYS},
        "housing_type": HOUSING_TYPE[thing],
        "deal": deal,
        "amount_manwon": to_int(amount),
        "monthly_rent_manwon": to_int(rent),
        "area_m2": pd.to_numeric(df[area_col], errors="coerce"),
        "floor": to_int(df["층"]) if "층" in df else pd.NA,
        "building_name": df[name_col].str.strip().mask(lambda s: s == "") if name_col else None,
        "build_year": to_int(df["건축년도"]),
        "contract_date": df["계약년월"].str[:4] + "-" + df["계약년월"].str[4:6] + "-"
                         + df["계약일"].str.zfill(2),
    })
    if out.amount_manwon.isna().any() or out.monthly_rent_manwon.isna().any():
        sys.exit(f"{path}: unparseable amount")
    return out


def main():
    raw_dir = sys.argv[1] if len(sys.argv) > 1 else newest(os.path.join(ROOT, "molit", "raw", "*"))
    name = os.path.basename(os.path.normpath(raw_dir))
    geo_path = os.path.join(ROOT, "molit", "geocoded", name + ".csv")
    if not os.path.exists(geo_path):
        sys.exit(f"{geo_path} missing; run scripts/geocode_molit.py {raw_dir} first")
    print(f"transactions from {raw_dir}\ngeocodes from {geo_path}", file=sys.stderr)

    geo = pd.read_csv(geo_path, dtype=str, keep_default_na=False)
    geo["lat"] = pd.to_numeric(geo.lat, errors="coerce")
    geo["lon"] = pd.to_numeric(geo.lon, errors="coerce")
    geo["location_id"] = range(1, len(geo) + 1)

    paths = sorted(glob.glob(os.path.join(raw_dir, "*.csv")))
    if not paths:
        sys.exit(f"no CSVs in {raw_dir}")
    tx = pd.concat([load_file(p) for p in paths], ignore_index=True)
    tx = tx.merge(geo[KEYS + ["location_id"]], on=KEYS, how="left")
    if tx.location_id.isna().any():
        sys.exit(f"{tx.location_id.isna().sum()} transactions have no row in {geo_path}; re-geocode")
    tx = tx.drop(columns=KEYS)

    out_dir = os.path.join(ROOT, "molit", "db")
    os.makedirs(out_dir, exist_ok=True)
    out_path = os.path.join(out_dir, name + ".sqlite")
    part = out_path + ".part"
    if os.path.exists(part):
        os.remove(part)
    con = sqlite3.connect(part)
    con.executescript(SCHEMA)
    locs = geo.rename(columns={"location_id": "id", "시군구": "sigungu", "번지": "jibun", "도로명": "road"})
    locs[["id", "sigungu", "jibun", "road", "lat", "lon", "precision"]].to_sql(
        "locations", con, if_exists="append", index=False)
    con.execute("INSERT INTO location_rtree SELECT id, lat, lat, lon, lon FROM locations"
                " WHERE lat IS NOT NULL")
    tx.to_sql("transactions", con, if_exists="append", index=False, chunksize=100_000)
    con.executescript(INDEXES)
    con.commit()
    con.execute("VACUUM")
    con.close()
    os.replace(part, out_path)

    print(f"wrote {out_path}: {len(locs)} locations, {len(tx)} transactions", file=sys.stderr)
    print(tx.groupby(["housing_type", "deal"]).size().to_string(), file=sys.stderr)


if __name__ == "__main__":
    main()
