#!/usr/bin/env bash
# Download the latest monthly 내비게이션용DB (전체분) from business.juso.go.kr and
# extract it. It maps every 지번 and 도로명주소 to building center/entrance
# coordinates (GRS80 UTM-K) and is what scripts/geocode_molit.py geocodes against.
#
# Usage: scripts/fetch_juso_navi.sh
# Output: data/juso/navi_YYYYMM/match_{build,jibun}_<시도>.txt (cp949, '|'-separated)
# An already extracted month is skipped.
set -euo pipefail

BASE=https://business.juso.go.kr
OUT=$(dirname "$0")/../data/juso
UA="Mozilla/5.0"
mkdir -p "$OUT"

# Latest 전체분 file of 내비게이션용DB (rtlDtaDtlSn=28): this year, else last year.
meta=$(for y in $(date +%Y) $(( $(date +%Y) - 1 )); do
  curl -s -A "$UA" -H 'Content-Type: application/json' -X POST "$BASE/api/jst/selectAttrbDBDwldList" \
    -d "{\"rtlDtaDtlSn\":\"28\",\"year\":\"$y\",\"month\":\"01\",\"expand\":\"Y\"}"
  echo
done | python3 -c '
import json, sys
files = [f for line in sys.stdin if line.strip()
         for f in json.loads(line)["results"]["allMonthFileList"] if f["isExist"] == "Y"]
f = max(files, key=lambda f: f["crtrYm"])
print(f["crtrYm"], f["fileTypeNm"], f["ctpvClsfCd"], f["fileSn"], f["atflNo"], f["tmprFileNm"], f["fileNm"])')
read -r ym type ctprvn fileSn atflNo realName fileName <<< "$meta"

dest="$OUT/navi_$ym"
if [[ -d $dest ]]; then echo "skip $dest (exists)"; exit 0; fi

archive="$OUT/$realName"
curl -sfG -A "$UA" -o "$archive.part" "$BASE/api/jst/download" \
  --data-urlencode "reqType=$type" --data-urlencode "ctprvnCd=$ctprvn" --data-urlencode "stdde=$ym" \
  --data-urlencode "fileName=$fileName" --data-urlencode "realFileName=$realName" \
  --data-urlencode "intFileNo=$fileSn" --data-urlencode "intNum=$atflNo" --data-urlencode "regYmd=${ym:0:4}"
mv "$archive.part" "$archive"
7z x -y -o"$dest.part" "$archive" 'match_build_*.txt' 'match_jibun_*.txt' > /dev/null
mv "$dest.part" "$dest"
rm -f "$archive"
echo "ok $dest"
