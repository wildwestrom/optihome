"""Housing database adapter backed by ``data_layer/housing.py``."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from housing import HousingDB, HousingInfo
from housing import Precision as DataPrecision

from optihome.domain import Deal, HousingType, Precision, Transaction


def _stable_location_id(sigungu: str, jibun: str, road: str) -> int:
    """Compute a deterministic positive integer ID from the natural location key."""
    digest = hashlib.blake2b(
        f"{sigungu}\0{jibun}\0{road}".encode(),
        digest_size=7,
    ).digest()
    return int.from_bytes(digest, "big")


def _to_domain_transaction(info: HousingInfo) -> Transaction | None:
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
    )


class HousingDBRepository:
    """``HousingRepository`` backed by ``data_layer.housing.HousingDB``."""

    def __init__(self, db_path: str | Path | None = None) -> None:
        self._db = HousingDB(str(db_path) if db_path is not None else None)

    def query_transactions_in_area(
        self,
        area_geojson: Mapping[str, Any],
        *,
        housing_types: Sequence[HousingType] | None = None,
        deals: Sequence[Deal] | None = None,
    ) -> list[Transaction]:
        """Return geocoded transactions inside a GeoJSON Polygon/MultiPolygon."""
        ht_arg = None if housing_types is None else [ht.value for ht in housing_types]
        deal_arg = None if deals is None else [d.value for d in deals]
        rows = self._db.get_prices(area_geojson, housing_types=ht_arg, deals=deal_arg)
        out: list[Transaction] = []
        for row in rows:
            tx = _to_domain_transaction(row)
            if tx is not None:
                out.append(tx)
        return out
