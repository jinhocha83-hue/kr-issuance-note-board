#!/usr/bin/env python3
"""data/rates.json 스키마·정합성 검사.

- 9개 증권사가 모두 결과에 있는지
- 각 항목이 필수 필드를 갖추고 기간·통화·유형 값이 정해진 집합 안에 있는지
- rate가 있으면 after_tax_rate == rate * 0.846 (±0.002) 인지
- 금리가 발행어음 현실 범위(0.5~10%)를 벗어나지 않는지
- source_url이 http(s)인지, as_of가 YYYY-MM-DD 형식인지
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RATES = ROOT / "data" / "rates.json"
DOCS_RATES = ROOT / "docs" / "data" / "rates.json"

BROKERS = [
    "한국투자증권", "미래에셋증권", "NH투자증권", "KB증권", "키움증권",
    "신한투자증권", "하나증권", "삼성증권", "메리츠증권",
]
TERMS = {"수시", "1개월", "3개월", "6개월", "9개월", "1년", "적립식(1년)"}
TYPES = {"수시형", "수시형/CMA", "약정식", "적립식", "특판"}
CURRENCIES = {"KRW", "USD"}
STATUSES = {"direct", "override", "cache", "unavailable"}
REQUIRED = [
    "broker", "credit_rating", "currency", "type", "term", "term_detail",
    "rate", "after_tax_rate", "condition", "early_redemption", "as_of",
    "checked_at", "source_url", "fetch_mode", "status",
]


def fail(msg: str, errors: list[str]) -> None:
    errors.append(msg)


def main() -> int:
    errors: list[str] = []
    if not RATES.exists():
        print(f"[FAIL] {RATES} 없음 — scripts/fetch_rates.py를 먼저 실행하세요.")
        return 1

    payload = json.loads(RATES.read_text(encoding="utf-8"))
    items = payload.get("items", [])
    if not items:
        fail("items가 비어 있음", errors)

    seen_brokers = {i.get("broker") for i in items}
    for broker in BROKERS:
        if broker not in seen_brokers:
            fail(f"증권사 누락: {broker}", errors)

    for idx, item in enumerate(items):
        where = f"items[{idx}] {item.get('broker')} {item.get('term')}"
        for field in REQUIRED:
            if field not in item:
                fail(f"{where}: 필수 필드 누락 '{field}'", errors)
        if item.get("broker") not in BROKERS:
            fail(f"{where}: 알 수 없는 증권사", errors)
        if item.get("currency") not in CURRENCIES:
            fail(f"{where}: 통화 값 이상 {item.get('currency')}", errors)
        if item.get("type") not in TYPES:
            fail(f"{where}: 유형 값 이상 {item.get('type')}", errors)
        if item.get("term") not in TERMS:
            fail(f"{where}: 기간 표준화 값 이상 {item.get('term')}", errors)
        if item.get("status") not in STATUSES:
            fail(f"{where}: status 값 이상 {item.get('status')}", errors)
        if not str(item.get("source_url", "")).startswith("https://"):
            fail(f"{where}: source_url이 https가 아님", errors)

        rate = item.get("rate")
        if rate is not None:
            if not isinstance(rate, (int, float)):
                fail(f"{where}: rate 타입 이상", errors)
            elif not (0.5 <= float(rate) <= 10.0):
                fail(f"{where}: rate 범위 이상 {rate}", errors)
            else:
                expected = round(float(rate) * 0.846, 3)
                actual = item.get("after_tax_rate")
                if actual is None or abs(float(actual) - expected) > 0.002:
                    fail(f"{where}: after_tax_rate 불일치 {actual} != {expected}", errors)

        as_of = item.get("as_of")
        if as_of is not None and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(as_of)):
            fail(f"{where}: as_of 형식 이상 {as_of}", errors)

        if item.get("type") == "적립식" and item.get("calc_basis") != "installment":
            fail(f"{where}: 적립식인데 calc_basis가 installment가 아님", errors)
        if item.get("currency") == "USD" and item.get("calc_basis") != "usd":
            fail(f"{where}: USD인데 calc_basis가 usd가 아님", errors)

    for broker in BROKERS:
        meta = payload.get("brokers", {}).get(broker, {})
        if not meta:
            fail(f"brokers 상태 누락: {broker}", errors)

    if not payload.get("updated_at") or "KST" not in str(payload.get("updated_at")):
        fail("updated_at 형식 이상", errors)

    if DOCS_RATES.exists():
        if DOCS_RATES.read_text(encoding="utf-8") != RATES.read_text(encoding="utf-8"):
            fail("docs/data/rates.json 이 data/rates.json 과 다름", errors)
    else:
        fail("docs/data/rates.json 없음", errors)

    if errors:
        print(f"[FAIL] 검사 실패 {len(errors)}건")
        for e in errors[:50]:
            print(" -", e)
        return 1

    rated = [i for i in items if i.get("rate") is not None]
    print(f"[OK] 검사 통과 — {len(items)}건(금리 {len(rated)}건), 증권사 {len(seen_brokers)}곳")
    return 0


if __name__ == "__main__":
    sys.exit(main())
