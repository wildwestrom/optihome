#!/usr/bin/env python3
"""Geocode every distinct MOLIT address against the juso.go.kr 내비게이션용DB.

Usage: scripts/geocode_molit.py [RAW_DIR]   (default: newest data/molit/raw/*)
Needs: scripts/fetch_juso_navi.sh run first (newest data/juso/navi_* is used).
Output: data/molit/geocoded/<RAW_DIR name>.csv with one row per distinct
(시군구, 번지, 도로명) found in RAW_DIR/*.csv, so it joins back on those columns:

    시군구, 번지, 도로명, lat, lon, precision

precision is the first level that matched, most to least exact:
    jibun      지번 (산 여부, 본번, 부번) in the 법정동; centroid of its buildings
    road_addr  도로명 + 건물번호 in the 시군구
    road_dong  centroid of the road's buildings inside the 읍면동 (masked 번지 like "9**")
    road       centroid of the road's buildings in the 시군구
    dong       centroid of all buildings in the 법정동 (incl. 리)
    none       no match; lat/lon empty
Coordinates are WGS84 building centers (UTM-K EPSG:5179 in the source).
"""

import glob
import os
import re
import sys

import pandas as pd
from pyproj import Transformer

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data")
NAVI_ENCODING = "cp949"

# Column indices (0-based) from the 내비게이션용DB layout guide.
BUILD_COLS = {0: "dong_code", 1: "sido", 2: "sgg", 3: "emd", 4: "road_code", 5: "road",
              6: "ug", 7: "bon", 8: "bu", 23: "x", 24: "y"}
JIBUN_COLS = {1: "sido", 2: "sgg", 3: "emd", 4: "ri", 5: "san", 6: "jbon", 7: "jbu",
              8: "road_code", 9: "ug", 10: "bon", 11: "bu", 19: "dong_code"}

JIBUN_RE = re.compile(r"^(산)?(\d+)(?:-(\d+))?$")
ROAD_RE = re.compile(r"^(.+?)\s+(?:지하\s*)?(\d+)(?:-(\d+))?$")


def newest(pattern):
    paths = sorted(p for p in glob.glob(pattern) if os.path.isdir(p))
    if not paths:
        sys.exit(f"nothing matches {pattern}")
    return paths[-1]


def read_navi(navi_dir, kind, cols):
    frames = []
    for path in sorted(glob.glob(os.path.join(navi_dir, f"match_{kind}_*.txt"))):
        frames.append(pd.read_csv(path, sep="|", header=None, usecols=list(cols), dtype=str,
                                  encoding=NAVI_ENCODING, keep_default_na=False, quoting=3))
    if not frames:
        sys.exit(f"no match_{kind}_*.txt in {navi_dir}")
    return pd.concat(frames, ignore_index=True).rename(columns=cols)


def join_names(df, cols):
    """Space-join the non-empty name parts, e.g. 시도 + 시군구 + 읍면동 + 리."""
    out = df[cols[0]]
    for c in cols[1:]:
        out = out.str.cat(df[c], sep=" ")
    return out.str.split().str.join(" ")


def load_reference(navi_dir):
    build = read_navi(navi_dir, "build", BUILD_COLS)
    build = build[(build.x != "") & (build.y != "")].copy()
    lon, lat = Transformer.from_crs(5179, 4326, always_xy=True).transform(
        build.x.astype(float).to_numpy(), build.y.astype(float).to_numpy())
    build["lon"], build["lat"] = lon, lat
    build["sgg_name"] = join_names(build, ["sido", "sgg"])
    build["emd_name"] = join_names(build, ["sido", "sgg", "emd"])
    pt = ["lat", "lon"]

    # One point per 도로명주소; several buildings (e.g. an apartment complex) average out.
    addr = build.groupby(["road_code", "ug", "bon", "bu", "dong_code"], as_index=False)[pt].mean()

    jibun = read_navi(navi_dir, "jibun", JIBUN_COLS)
    jibun["dong_name"] = join_names(jibun, ["sido", "sgg", "emd", "ri"])
    names = jibun[["dong_name", "sido", "sgg", "emd"]].drop_duplicates("dong_name")
    jibun = jibun.merge(addr, on=["road_code", "ug", "bon", "bu", "dong_code"])
    jibun["san"] = jibun.san == "1"
    jibun_pt = jibun.groupby(["dong_name", "san", "jbon", "jbu"])[pt].mean()

    return {
        "names": names.assign(sgg_name=join_names(names, ["sido", "sgg"]),
                              emd_name=join_names(names, ["sido", "sgg", "emd"]))
                      .set_index("dong_name")[["sgg_name", "emd_name"]],
        "jibun": jibun_pt,
        "road_addr": build[build.ug == "0"].groupby(["sgg_name", "road", "bon", "bu"])[pt].mean(),
        "road_dong": build.groupby(["emd_name", "road"])[pt].mean(),
        "road": build.groupby(["sgg_name", "road"])[pt].mean(),
        "dong": jibun_pt.groupby(level="dong_name").mean(),
    }


def load_addresses(raw_dir):
    frames = []
    for path in sorted(glob.glob(os.path.join(raw_dir, "*.csv"))):
        df = pd.read_csv(path, usecols=lambda c: c in ("시군구", "번지", "도로명"), dtype=str,
                         keep_default_na=False)
        frames.append(df.reindex(columns=["시군구", "번지", "도로명"], fill_value=""))
    if not frames:
        sys.exit(f"no CSVs in {raw_dir}")
    return pd.concat(frames, ignore_index=True).drop_duplicates(ignore_index=True)


def lookup(index, keys):
    """Points for each key tuple in `keys` (DataFrame), NaN where the index lacks it."""
    return index.reindex(pd.MultiIndex.from_frame(keys) if keys.shape[1] > 1
                         else keys.iloc[:, 0]).reset_index(drop=True)


def geocode(addrs, ref):
    a = addrs.copy()
    # Collapse whitespace; MOLIT writes "평사리 (坪沙)" where the DB has "평사리(坪沙)".
    a["dong_name"] = a["시군구"].str.split().str.join(" ").str.replace(" (", "(", regex=False)
    names = ref["names"].reindex(a.dong_name).reset_index(drop=True)
    # Unknown 법정동 name: assume the last token is the 읍면동 and everything before is the 시군구.
    fallback_sgg = a.dong_name.str.rsplit(" ", n=1).str[0]
    a["sgg_name"] = names.sgg_name.fillna(fallback_sgg)
    a["emd_name"] = names.emd_name.fillna(a.dong_name)

    j = a["번지"].str.strip().str.extract(JIBUN_RE)
    a["san"] = j[0].notna()
    a["jbon"], a["jbu"] = j[1].str.lstrip("0"), j[2].fillna("0").str.lstrip("0")
    a.loc[a.jbon == "", "jbon"] = "0"
    a.loc[a.jbu == "", "jbu"] = "0"

    road = a["도로명"].str.strip()
    r = road.str.extract(ROAD_RE)
    a["road"] = r[0].fillna(road)
    a["bon"], a["bu"] = r[1], r[2].fillna("0")

    a["lat"] = float("nan")
    a["lon"] = float("nan")
    a["precision"] = "none"
    levels = [
        ("jibun", ["dong_name", "san", "jbon", "jbu"], j[1].notna()),
        ("road_addr", ["sgg_name", "road", "bon", "bu"], r[1].notna()),
        ("road_dong", ["emd_name", "road"], a.road != ""),
        ("road", ["sgg_name", "road"], a.road != ""),
        ("dong", ["dong_name"], pd.Series(True, index=a.index)),
    ]
    for level, keys, usable in levels:
        todo = a.index[(a.precision == "none") & usable]
        if todo.empty:
            continue
        pts = lookup(ref[level], a.loc[todo, keys])
        hit = pts.lat.notna().to_numpy()
        idx = todo[hit]
        a.loc[idx, "lat"] = pts.lat.to_numpy()[hit]
        a.loc[idx, "lon"] = pts.lon.to_numpy()[hit]
        a.loc[idx, "precision"] = level
    return a[["시군구", "번지", "도로명", "lat", "lon", "precision"]]


def main():
    raw_dir = sys.argv[1] if len(sys.argv) > 1 else newest(os.path.join(ROOT, "molit", "raw", "*"))
    navi_dir = newest(os.path.join(ROOT, "juso", "navi_*"))
    print(f"addresses from {raw_dir}\nreference {navi_dir}", file=sys.stderr)

    addrs = load_addresses(raw_dir)
    ref = load_reference(navi_dir)
    out = geocode(addrs, ref)

    out_dir = os.path.join(ROOT, "molit", "geocoded")
    os.makedirs(out_dir, exist_ok=True)
    out_path = os.path.join(out_dir, os.path.basename(os.path.normpath(raw_dir)) + ".csv")
    out.to_csv(out_path + ".part", index=False, float_format="%.7f")
    os.replace(out_path + ".part", out_path)

    counts = out.precision.value_counts()
    print(f"wrote {out_path}: {len(out)} distinct addresses", file=sys.stderr)
    for level in ["jibun", "road_addr", "road_dong", "road", "dong", "none"]:
        n = counts.get(level, 0)
        print(f"  {level:<10}{n:>8}  {n / len(out):6.1%}", file=sys.stderr)


if __name__ == "__main__":
    main()
