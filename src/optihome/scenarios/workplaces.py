"""Seoul workplace index builder (from Juso data) and hybrid weighted sampler."""

from __future__ import annotations

import json
import random
from collections.abc import Collection, Sequence
from pathlib import Path

from optihome.scenarios.models import Workplace, WorkplaceSource

DEFAULT_JUSO_SEOUL_PATH: Path = Path("data_layer/data/juso/navi_202610/match_build_seoul.txt")
DEFAULT_WORKPLACE_CACHE_PATH: Path = Path(".cache/seoul_workplaces.jsonl")

DEFAULT_WORKPLACE_BUILDING_TYPES: frozenset[str] = frozenset(
    {
        "업무시설",
        "근린생활시설",
        "교육및복지시설",
        "의료시설",
        "유통시설",
        "공장/창고시설",
        "문화/관광/레저시설",
        "공공용시설",
    }
)

SEOUL_JOB_HUB_GUS: frozenset[str] = frozenset(
    {
        "강남구",
        "서초구",
        "영등포구",
        "중구",
        "종로구",
        "성동구",
        "마포구",
        "구로구",
        "금천구",
        "강서구",
        "송파구",
        "용산구",
    }
)

SEOUL_LANDMARKS: tuple[Workplace, ...] = (
    Workplace("강남역", "서울특별시 강남구 강남대로 396", "강남구", "역삼동", "강남역", "지하철역", WorkplaceSource.LANDMARK),
    Workplace("역삼역", "서울특별시 강남구 테헤란로 156", "강남구", "역삼동", "역삼역", "지하철역", WorkplaceSource.LANDMARK),
    Workplace("선릉역", "서울특별시 강남구 테헤란로 340", "강남구", "삼성동", "선릉역", "지하철역", WorkplaceSource.LANDMARK),
    Workplace("삼성역 코엑스", "서울특별시 강남구 영동대로 513", "강남구", "삼성동", "코엑스", "업무시설", WorkplaceSource.LANDMARK),
    Workplace("강남파이낸스센터", "서울특별시 강남구 테헤란로 152", "강남구", "역삼동", "강남파이낸스센터", "업무시설", WorkplaceSource.LANDMARK),
    Workplace("신사역", "서울특별시 강남구 도산대로 102", "강남구", "신사동", "신사역", "지하철역", WorkplaceSource.LANDMARK),
    Workplace("압구정역", "서울특별시 강남구 압구정로 172", "강남구", "신사동", "압구정역", "지하철역", WorkplaceSource.LANDMARK),
    Workplace("서초역", "서울특별시 서초구 서초대로 233", "서초구", "서초동", "서초역", "지하철역", WorkplaceSource.LANDMARK),
    Workplace("교대역", "서울특별시 서초구 서초대로 294", "서초구", "서초동", "교대역", "지하철역", WorkplaceSource.LANDMARK),
    Workplace("양재역", "서울특별시 서초구 남부순환로 2585", "서초구", "서초동", "양재역", "지하철역", WorkplaceSource.LANDMARK),
    Workplace("여의도 IFC", "서울특별시 영등포구 국제금융로 10", "영등포구", "여의도동", "서울국제금융센터", "업무시설", WorkplaceSource.LANDMARK),
    Workplace("여의도 파크원", "서울특별시 영등포구 여의대로 108", "영등포구", "여의도동", "파크원", "업무시설", WorkplaceSource.LANDMARK),
    Workplace("여의도역", "서울특별시 영등포구 의사당대로 101", "영등포구", "여의도동", "여의도역", "지하철역", WorkplaceSource.LANDMARK),
    Workplace("영등포역", "서울특별시 영등포구 경인로 846", "영등포구", "영등포동", "영등포역", "지하철역", WorkplaceSource.LANDMARK),
    Workplace("광화문역", "서울특별시 종로구 세종대로 172", "종로구", "세종로", "광화문역", "지하철역", WorkplaceSource.LANDMARK),
    Workplace("종각역", "서울특별시 종로구 종로 55", "종로구", "종로1가", "종각역", "지하철역", WorkplaceSource.LANDMARK),
    Workplace("안국역", "서울특별시 종로구 율곡로 53", "종로구", "재동", "안국역", "지하철역", WorkplaceSource.LANDMARK),
    Workplace("을지로입구역", "서울특별시 중구 을지로 42", "중구", "을지로1가", "을지로입구역", "지하철역", WorkplaceSource.LANDMARK),
    Workplace("시청역", "서울특별시 중구 세종대로 101", "중구", "태평로2가", "시청역", "지하철역", WorkplaceSource.LANDMARK),
    Workplace("서울역", "서울특별시 용산구 한강대로 405", "용산구", "동자동", "서울역", "지하철역", WorkplaceSource.LANDMARK),
    Workplace("용산역", "서울특별시 용산구 한강대로23길 55", "용산구", "한강로3가", "용산역", "지하철역", WorkplaceSource.LANDMARK),
    Workplace("신용산역 아모레퍼시픽", "서울특별시 용산구 한강대로 100", "용산구", "한강로2가", "아모레퍼시픽본사", "업무시설", WorkplaceSource.LANDMARK),
    Workplace("성수역", "서울특별시 성동구 아차산로 100", "성동구", "성수동2가", "성수역", "지하철역", WorkplaceSource.LANDMARK),
    Workplace("서울숲역", "서울특별시 성동구 왕십리로 77", "성동구", "성수동1가", "서울숲역", "지하철역", WorkplaceSource.LANDMARK),
    Workplace("왕십리역", "서울특별시 성동구 왕십리광장로 17", "성동구", "행당동", "왕십리역", "지하철역", WorkplaceSource.LANDMARK),
    Workplace("상암 DMC", "서울특별시 마포구 월드컵북로 396", "마포구", "상암동", "누리꿈스퀘어", "업무시설", WorkplaceSource.LANDMARK),
    Workplace("공덕역", "서울특별시 마포구 마포대로 92", "마포구", "도화동", "공덕역", "지하철역", WorkplaceSource.LANDMARK),
    Workplace("홍대입구역", "서울특별시 마포구 양화로 160", "마포구", "동교동", "홍대입구역", "지하철역", WorkplaceSource.LANDMARK),
    Workplace("합정역", "서울특별시 마포구 양화로 55", "마포구", "서교동", "합정역", "지하철역", WorkplaceSource.LANDMARK),
    Workplace("마곡나루역", "서울특별시 강서구 마곡중앙로 135", "강서구", "마곡동", "마곡나루역", "지하철역", WorkplaceSource.LANDMARK),
    Workplace("LG사이언스파크", "서울특별시 강서구 마곡중앙10로 30", "강서구", "마곡동", "LG사이언스파크", "업무시설", WorkplaceSource.LANDMARK),
    Workplace("가산디지털단지역", "서울특별시 금천구 벚꽃로 309", "금천구", "가산동", "가산디지털단지역", "지하철역", WorkplaceSource.LANDMARK),
    Workplace("구로디지털단지역", "서울특별시 구로구 도림천로 477", "구로구", "구로동", "구로디지털단지역", "지하철역", WorkplaceSource.LANDMARK),
    Workplace("잠실역 롯데월드타워", "서울특별시 송파구 올림픽로 300", "송파구", "신천동", "롯데월드타워", "업무시설", WorkplaceSource.LANDMARK),
    Workplace("문정역 법조단지", "서울특별시 송파구 법원로 114", "송파구", "문정동", "문정법조단지", "업무시설", WorkplaceSource.LANDMARK),
    Workplace("서울아산병원", "서울특별시 송파구 올림픽로43길 88", "송파구", "풍납동", "서울아산병원", "의료시설", WorkplaceSource.LANDMARK),
    Workplace("신촌 세브란스병원", "서울특별시 서대문구 연세로 50-1", "서대문구", "신촌동", "세브란스병원", "의료시설", WorkplaceSource.LANDMARK),
    Workplace("세종대학교", "서울특별시 광진구 능동로 209", "광진구", "군자동", "세종대학교", "교육및복지시설", WorkplaceSource.LANDMARK),
    Workplace("건대입구역", "서울특별시 광진구 아차산로 243", "광진구", "화양동", "건대입구역", "지하철역", WorkplaceSource.LANDMARK),
    Workplace("서울대입구역", "서울특별시 관악구 남부순환로 1822", "관악구", "봉천동", "서울대입구역", "지하철역", WorkplaceSource.LANDMARK),
    Workplace("노원역", "서울특별시 노원구 상계로 69", "노원구", "상계동", "노원역", "지하철역", WorkplaceSource.LANDMARK),
    Workplace("청량리역", "서울특별시 동대문구 왕산로 214", "동대문구", "전농동", "청량리역", "지하철역", WorkplaceSource.LANDMARK),
)


def _format_road_address(
    sido: str,
    gu: str,
    road: str,
    main_no: str,
    sub_no: str,
) -> str:
    number = f"{main_no}-{sub_no}" if sub_no and sub_no != "0" else main_no
    parts = [p for p in (sido, gu, road, number) if p]
    return " ".join(parts)


def build_workplace_index(
    juso_file: Path = DEFAULT_JUSO_SEOUL_PATH,
    *,
    allowed_building_types: Collection[str] = DEFAULT_WORKPLACE_BUILDING_TYPES,
    max_records: int | None = None,
) -> tuple[Workplace, ...]:
    """Parse ``match_build_seoul.txt`` and return deduplicated Seoul workplace records."""
    allowed = frozenset(allowed_building_types)
    seen_addresses: set[str] = set()
    workplaces: list[Workplace] = []

    with juso_file.open("r", encoding="cp949", errors="replace") as handle:
        for line in handle:
            parts = line.rstrip("\r\n").split("|")
            if len(parts) < 15:
                continue
            sido = parts[1].strip()
            gu = parts[2].strip()
            dong = parts[3].strip()
            road = parts[5].strip()
            main_no = parts[7].strip()
            sub_no = parts[8].strip()
            building_name = parts[11].strip()
            building_type = parts[12].strip()

            if building_type not in allowed:
                continue
            if not (sido and gu and road and main_no):
                continue

            road_address = _format_road_address(sido, gu, road, main_no, sub_no)
            if road_address in seen_addresses:
                continue
            seen_addresses.add(road_address)

            workplaces.append(
                Workplace(
                    query=road_address,
                    road_address=road_address,
                    gu=gu,
                    dong=dong,
                    building_name=building_name,
                    building_type=building_type,
                    source=WorkplaceSource.JUSO,
                )
            )
            if max_records is not None and len(workplaces) >= max_records:
                break

    return tuple(workplaces)


def _workplace_to_dict(wp: Workplace) -> dict[str, str]:
    return {
        "query": wp.query,
        "road_address": wp.road_address,
        "gu": wp.gu,
        "dong": wp.dong,
        "building_name": wp.building_name,
        "building_type": wp.building_type,
        "source": wp.source.value,
    }


def _workplace_from_dict(data: dict[str, str]) -> Workplace:
    return Workplace(
        query=data["query"],
        road_address=data["road_address"],
        gu=data["gu"],
        dong=data["dong"],
        building_name=data["building_name"],
        building_type=data["building_type"],
        source=WorkplaceSource(data["source"]),
    )


def load_or_build_workplace_index(
    *,
    juso_file: Path = DEFAULT_JUSO_SEOUL_PATH,
    cache_path: Path = DEFAULT_WORKPLACE_CACHE_PATH,
    allowed_building_types: Collection[str] = DEFAULT_WORKPLACE_BUILDING_TYPES,
    force_rebuild: bool = False,
) -> tuple[Workplace, ...]:
    """Load cached Seoul workplaces or build and persist the index from Juso data."""
    if not force_rebuild and cache_path.exists():
        loaded: list[Workplace] = []
        with cache_path.open("r", encoding="utf-8") as handle:
            for line in handle:
                stripped = line.strip()
                if not stripped:
                    continue
                loaded.append(_workplace_from_dict(json.loads(stripped)))
        if loaded:
            return tuple(loaded)

    workplaces = build_workplace_index(
        juso_file,
        allowed_building_types=allowed_building_types,
    )
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    with cache_path.open("w", encoding="utf-8") as handle:
        for wp in workplaces:
            handle.write(json.dumps(_workplace_to_dict(wp), ensure_ascii=False) + "\n")
    return workplaces


class WorkplacePool:
    """Hybrid deterministic sampler combining Juso Seoul addresses and curated landmarks."""

    def __init__(
        self,
        *,
        juso_workplaces: Sequence[Workplace] = (),
        landmarks: Sequence[Workplace] = SEOUL_LANDMARKS,
        juso_ratio: float = 0.65,
        hub_weight: float = 0.65,
    ) -> None:
        self._landmarks: tuple[Workplace, ...] = tuple(landmarks)
        self._hub_juso: tuple[Workplace, ...] = tuple(
            w for w in juso_workplaces if w.gu in SEOUL_JOB_HUB_GUS
        )
        self._other_juso: tuple[Workplace, ...] = tuple(
            w for w in juso_workplaces if w.gu not in SEOUL_JOB_HUB_GUS
        )
        self._juso_ratio = juso_ratio
        self._hub_weight = hub_weight

    @classmethod
    def from_default_sources(
        cls,
        *,
        juso_file: Path = DEFAULT_JUSO_SEOUL_PATH,
        cache_path: Path = DEFAULT_WORKPLACE_CACHE_PATH,
    ) -> WorkplacePool:
        """Create a pool backed by cached/parsed Juso data (or landmarks-only if unavailable)."""
        juso: tuple[Workplace, ...] = ()
        if cache_path.exists() or juso_file.exists():
            juso = load_or_build_workplace_index(
                juso_file=juso_file,
                cache_path=cache_path,
            )
        return cls(juso_workplaces=juso)

    @property
    def has_juso(self) -> bool:
        """Return whether Juso workplace records are loaded."""
        return bool(self._hub_juso or self._other_juso)

    def _sample_juso(self, rng: random.Random) -> Workplace:
        if self._hub_juso and self._other_juso:
            bucket = self._hub_juso if rng.random() < self._hub_weight else self._other_juso
        elif self._hub_juso:
            bucket = self._hub_juso
        elif self._other_juso:
            bucket = self._other_juso
        else:
            return rng.choice(self._landmarks)
        return rng.choice(bucket)

    def sample(
        self,
        rng: random.Random,
        *,
        prefer_source: WorkplaceSource | None = None,
        exclude_queries: Collection[str] = (),
    ) -> Workplace:
        """Sample a single Seoul workplace deterministically using ``rng``."""
        excluded = frozenset(exclude_queries)
        for _ in range(16):
            if prefer_source is WorkplaceSource.JUSO and self.has_juso:
                candidate = self._sample_juso(rng)
            elif prefer_source is WorkplaceSource.LANDMARK or not self.has_juso:
                candidate = rng.choice(self._landmarks)
            else:
                use_juso = rng.random() < self._juso_ratio
                candidate = self._sample_juso(rng) if use_juso else rng.choice(self._landmarks)
            if candidate.query not in excluded:
                return candidate
        return candidate
