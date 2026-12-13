"""Housing database adapter backed by ``data_layer/housing.py``."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from housing import HousingDB, HousingInfo
from housing import Precision as DataPrecision

from optihome.domain import Deal, HousingType, Precision, Transaction
from optihome.ports import HousingQueryResult

_SUPPORTED_HOUSING_TYPE_VALUES: tuple[str, ...] = tuple(ht.value for ht in HousingType)
_SUPPORTED_HOUSING_TYPE_SET: frozenset[str] = frozenset(_SUPPORTED_HOUSING_TYPE_VALUES)


def _stable_location_id(sigungu: str, jibun: str, road: str) -> int:
    """Compute a deterministic positive integer ID from the natural location key."""
    digest = hashlib.blake2b(
        f"{sigungu}\0{jibun}\0{road}".encode(),
        digest_size=7,
    ).digest()
    return int.from_bytes(digest, "big")


def _to_domain_transaction(info: HousingInfo) -> Transaction | None:
    if info.housing_type.value not in _SUPPORTED_HOUSING_TYPE_SET:
        return None
    if info.location.precision == DataPrecision.NONE:
        return None
    loc = info.location
    return Transaction(
        housing_type=HousingType(info.housing_type.value),
        deal=Deal(info.deal.value),
        amount_manwon=int(info.amount_manwon),
        monthly_rent_manwon=int(info.monthly_rent_manwon),
        floor_space=float(info.area_m2) if info.area_m2 is not None else None,
        location_id=_stable_location_id(loc.sigungu, loc.jibun, loc.road),
        precision=Precision(loc.precision.value),
        lat=float(loc.lat),
        lon=float(loc.lon),
        sigungu=loc.sigungu,
        jibun=loc.jibun,
        road=loc.road,
        building_name=info.building_name,
        contract_date=info.contract_date,
        lease_months=int(info.lease_months) if info.lease_months is not None else None,
        peer_median_effective_240=(
            int(info.peer_median_effective_240)
            if info.peer_median_effective_240 is not None
            else None
        ),
    )


class HousingDBRepository:
    """``HousingRepository`` backed by ``data_layer.housing.HousingDB``."""

    def __init__(self, db_path: str | Path | None = None) -> None:
        self._db = HousingDB(str(db_path) if db_path is not None else None)

    def query_transactions_with_diagnostics(
        self,
        area_geojson: Mapping[str, Any],
        *,
        housing_types: Sequence[HousingType] | None = None,
        deals: Sequence[Deal] | None = None,
    ) -> HousingQueryResult:
        """Return geocoded transactions inside a polygon with raw and ``data_layer`` ``none`` counts.

        Unsupported housing types (such as legacy ``detached`` MOLIT rows) are excluded at the
        query boundary before entering the domain model.
        """
        ht_arg = (
            list(_SUPPORTED_HOUSING_TYPE_VALUES)
            if housing_types is None
            else [ht.value for ht in housing_types]
        )
        deal_arg = None if deals is None else [d.value for d in deals]
        rows = self._db.get_prices(area_geojson, housing_types=ht_arg, deals=deal_arg)
        out: list[Transaction] = []
        raw_record_count = 0
        excluded_precision_none = 0
        for row in rows:
            if row.housing_type.value not in _SUPPORTED_HOUSING_TYPE_SET:
                continue
            raw_record_count += 1
            tx = _to_domain_transaction(row)
            if tx is None:
                excluded_precision_none += 1
            else:
                out.append(tx)
        return HousingQueryResult(
            transactions=out,
            raw_record_count=raw_record_count,
            excluded_precision_none=excluded_precision_none,
        )

    def query_transactions_in_area(
        self,
        area_geojson: Mapping[str, Any],
        *,
        housing_types: Sequence[HousingType] | None = None,
        deals: Sequence[Deal] | None = None,
    ) -> list[Transaction]:
        """Return geocoded transactions inside a GeoJSON Polygon/MultiPolygon."""
        return self.query_transactions_with_diagnostics(
            area_geojson,
            housing_types=housing_types,
            deals=deals,
        ).transactions
