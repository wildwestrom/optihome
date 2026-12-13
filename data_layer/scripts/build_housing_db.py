#!/usr/bin/env python3
"""Load MOLIT 실거래가 CSVs and their geocodes into one SQLite database for housing.py.

Usage: scripts/build_housing_db.py [RAW_DIR]   (default: newest data/molit/raw/*)
Needs: scripts/geocode_molit.py run on the same RAW_DIR.
Output: data/molit/db/<RAW_DIR name>.sqlite, written by housing.write_db (schema lives there).

Cancelled sales (해제사유발생일 set) are dropped. area_m2 is 전용면적, except
연면적 for detached sales and 계약면적 for detached leases.
"""

import glob
import os
import sys

import pandas as pd

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from housing import DB_DIR, Deal, HousingType, write_db

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data")
KEYS = ["시군구", "번지", "도로명"]
# Raw file names (see scripts/fetch_molit.sh) to housing vocabulary.
HOUSING_TYPE = {"apt": HousingType.APARTMENT, "rowhouse": HousingType.VILLA,
                "house": HousingType.DETACHED, "officetel": HousingType.OFFICETEL}
LEASE_DEAL = {"전세": Deal.JEONSE, "월세": Deal.WOLSE}


def newest(pattern):
    paths = sorted(p for p in glob.glob(pattern) if os.path.isdir(p))
    if not paths:
        sys.exit(f"nothing matches {pattern}")
    return paths[-1]


def to_int(s):
    return pd.to_numeric(s.str.replace(",", "", regex=False), errors="coerce").astype("Int64")


def parse_lease_months(s: pd.Series) -> pd.Series:
    """Parse MOLIT ``계약기간`` (``YYYYMM~YYYYMM``) into non-negative month spans (``end - start``)."""
    parts = s.str.strip().str.extract(r"^(\d{4})(\d{2})~(\d{4})(\d{2})$")
    sy = pd.to_numeric(parts[0], errors="coerce")
    sm = pd.to_numeric(parts[1], errors="coerce")
    ey = pd.to_numeric(parts[2], errors="coerce")
    em = pd.to_numeric(parts[3], errors="coerce")
    valid = sm.between(1, 12) & em.between(1, 12)
    diff = (ey - sy) * 12 + (em - sm)
    return diff.where(valid & (diff >= 0)).astype("Int64")


def load_file(path):
    """One raw CSV as transaction rows, still keyed by the raw 시군구/번지/도로명 strings."""
    _, thing, kind = os.path.basename(path)[:-4].split("_")
    df = pd.read_csv(path, dtype=str, keep_default_na=False)
    if kind == "sale":
        df = df[df["해제사유발생일"] == "-"]
        deal = pd.Series(Deal.SALE, index=df.index)
        amount, rent = df["거래금액(만원)"], pd.Series("0", index=df.index)
        lease_months = pd.Series(pd.NA, index=df.index, dtype="Int64")
    else:
        deal = df["전월세구분"].map(LEASE_DEAL)
        if deal.isna().any():
            sys.exit(f"{path}: unknown 전월세구분 {sorted(set(df['전월세구분'][deal.isna()]))}")
        amount, rent = df["보증금(만원)"], df["월세금(만원)"]
        lease_months = (
            parse_lease_months(df["계약기간"])
            if "계약기간" in df
            else pd.Series(pd.NA, index=df.index, dtype="Int64")
        )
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
        "lease_months": lease_months,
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

    locs = geo.rename(columns={"location_id": "id", "시군구": "sigungu", "번지": "jibun", "도로명": "road"})
    os.makedirs(DB_DIR, exist_ok=True)
    out_path = os.path.join(DB_DIR, name + ".sqlite")
    write_db(out_path, locs, tx)

    print(f"wrote {out_path}: {len(locs)} locations, {len(tx)} transactions", file=sys.stderr)
    print(tx.groupby(["housing_type", "deal"]).size().to_string(), file=sys.stderr)


if __name__ == "__main__":
    main()
