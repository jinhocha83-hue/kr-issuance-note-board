"""fetch_rates.py 파싱 헬퍼·병합 규칙 테스트."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import fetch_rates as fr  # noqa: E402


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("1~365일", "수시"),
        ("2~60일", "1개월"),
        ("61~90일", "3개월"),
        ("91~180일", "6개월"),
        ("181~270일", "9개월"),
        ("271~364일", "1년"),
        ("365일", "1년"),
        ("적립형", "적립식(1년)"),
    ],
)
def test_normalize_term(raw, expected):
    assert fr.normalize_term(raw) == expected


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("20261130", "2026-11-30"),
        ("2026.11.27", "2026-11-27"),
        ("2026/11/30 기준", "2026-11-30"),
        ("26.11.18 기준", "2026-11-18"),
        ("2026년 11월 23일 기준", "2026-11-23"),
    ],
)
def test_normalize_date(raw, expected):
    assert fr.normalize_date(raw) == expected


def test_to_float_handles_table_cells():
    assert fr.to_float("4.15%") == 4.15
    assert fr.to_float("1,000.5") == 1000.5
    assert fr.to_float("-") is None
    assert fr.to_float(None) is None


def test_make_item_computes_after_tax_and_id():
    item = fr.make_item(
        "KB증권",
        currency="KRW",
        type_="약정식",
        term_raw="365일",
        term_detail="약정식 1년(360일)",
        rate="4.00%",
        condition="개인 · 최소 100만원",
        early_redemption="약정수익률의 50%",
        as_of="2026-11-30",
        source_url="https://www.kbsec.com/go.able?linkcd=m01090000",
        credit_rating="AA+",
        credit_rating_source="한국신용평가 2026.06.01",
    )
    assert item["term"] == "1년"
    assert item["rate"] == 4.0
    assert item["after_tax_rate"] == round(4.0 * 0.846, 3)
    assert item["broker_group"] == "기존"
    assert item["id"].startswith("KB증권-KRW-약정식-1년")


def test_unknown_rate_stays_none():
    item = fr.make_item(
        "한국투자증권",
        currency="KRW",
        type_="약정식",
        term_raw="1년",
        rate=None,
        condition="확인 불가",
        early_redemption=None,
        as_of=None,
        source_url="https://securities.koreainvestment.com/",
        credit_rating=None,
        credit_rating_source=None,
    )
    assert item["rate"] is None
    assert item["after_tax_rate"] is None


def test_overrides_file_is_well_formed():
    data = json.loads((ROOT / "data" / "official_overrides.json").read_text(encoding="utf-8"))
    items = data["items"]
    assert items, "보완값이 비어 있음"
    for item in items:
        assert item["broker"] in fr.BROKERS
        assert item["currency"] in {"KRW", "USD"}
        assert item["type"] in {"수시형", "수시형/CMA", "약정식", "적립식", "특판"}
        assert item["term"] in fr.TERM_ORDER
        assert item["source_url"].startswith("https://")
        if item["rate"] is not None:
            assert 0.5 <= item["rate"] <= 10.0


def test_generated_rates_cover_all_brokers():
    payload = json.loads((ROOT / "data" / "rates.json").read_text(encoding="utf-8"))
    brokers = {i["broker"] for i in payload["items"]}
    assert brokers == set(fr.BROKERS)
    assert payload["count"] == len(payload["items"])
    for item in payload["items"]:
        if item["rate"] is not None:
            assert abs(item["after_tax_rate"] - round(item["rate"] * 0.846, 3)) < 0.002
