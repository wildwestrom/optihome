#!/usr/bin/env bash
# Download MOLIT 실거래가 CSVs from rt.molit.go.kr (자료제공 page), one file per
# 시도 × 물건 × 거래구분, converted to UTF-8 with the disclaimer block stripped.
#
# Usage: scripts/fetch_molit.sh [FROM_DATE] [TO_DATE]   (YYYY-MM-DD, max 1 year apart)
# Existing files are skipped, so the script can be re-run after a failure.
set -euo pipefail

FROM=${1:-2025-11-01}
TO=${2:-2026-10-31}
BASE=https://rt.molit.go.kr
OUT=$(dirname "$0")/../data/molit/raw/${FROM}_${TO}
UA="Mozilla/5.0"
mkdir -p "$OUT"
JAR=$(mktemp)
trap 'rm -f "$JAR"' EXIT

# 물건 codes: A 아파트, B 연립다세대, C 단독다가구, D 오피스텔
declare -A THING=([A]=apt [B]=rowhouse [C]=house [D]=officetel)
# 거래구분: 1 매매, 2 전월세
declare -A DEAL=([1]=sale [2]=lease)

curl -s -c "$JAR" -A "$UA" "$BASE/pt/xls/xls.do?mobileAt=" -o /dev/null
sidos=$(curl -s -b "$JAR" -A "$UA" -X POST "$BASE/data/sido.do" \
  | python3 -c 'import json,sys; [print(s["signguCode"], s["ctprvnNm"]) for s in json.load(sys.stdin)]')

while read -r sido sidoNm; do
  for t in A B C D; do
    for d in 1 2; do
      f="$OUT/${sido}_${THING[$t]}_${DEAL[$d]}.csv"
      [[ -s $f ]] && continue
      form=(--data-urlencode "srhThingNo=$t" --data-urlencode "srhDelngSecd=$d"
        --data-urlencode "srhAddrGbn=2" --data-urlencode "srhLfstsSecd=1"
        --data-urlencode "sidoNm=$sidoNm" --data-urlencode "srhSidoCd=$sido"
        --data-urlencode "srhFromDt=$FROM" --data-urlencode "srhToDt=$TO"
        --data-urlencode "mobileAt=")
      for k in sggNm emdNm loadNm areaNm hsmpNm; do form+=(--data-urlencode "$k=전체"); done
      for k in srhNewRonSecd srhSggCd srhEmdCd srhRoadNm srhLoadCd srhHsmpCd srhArea srhLrArea srhFromAmount srhToAmount; do
        form+=(--data-urlencode "$k=")
      done

      check=$(curl -s -b "$JAR" -A "$UA" -e "$BASE/pt/xls/xls.do" "${form[@]}" "$BASE/pt/xls/ptXlsDownDataCheck.do")
      if [[ $check != *'"cnt"'* ]]; then echo "ERROR $f: $check" >&2; exit 1; fi
      cnt=$(python3 -c 'import json,sys; print(json.loads(sys.argv[1])["cnt"])' "$check")
      if [[ $cnt == 0 ]]; then echo "skip $f (0 rows)"; : > "$f.empty"; continue; fi

      tmp=$(mktemp)
      curl -s -b "$JAR" -A "$UA" -e "$BASE/pt/xls/xls.do" "${form[@]}" -o "$tmp" "$BASE/pt/xls/ptXlsCSVDown.do"
      # Header row starts with "NO"; everything above it is the disclaimer block.
      if ! iconv -f cp949 -t utf-8 "$tmp" | sed -n '/^"NO",/,$p' > "$f.part" || [[ ! -s $f.part ]]; then
        echo "ERROR $f: unexpected response" >&2; head -c 500 "$tmp" >&2; rm -f "$tmp" "$f.part"; exit 1
      fi
      rm -f "$tmp"
      mv "$f.part" "$f"
      echo "ok $f expected=$cnt got=$(( $(wc -l < "$f") - 1 ))"
      sleep 3
    done
  done
done <<< "$sidos"
