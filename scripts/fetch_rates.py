#!/usr/bin/env python3
"""국내 9개 증권사 발행어음 금리 수집·병합 스크립트.

동작 원칙
1) 공식 페이지를 requests로 직접 파싱할 수 있는 증권사는 직접 수집한다(actions_direct).
2) SPA/AJAX/해외 IP 차단으로 직접 수집이 불가능한 증권사는 data/official_overrides.json의
   '공식 페이지에서 직접 확인한 값'으로 보완한다(browser_override).
3) 직접 수집도 보완값도 없으면 직전 rates.json의 해당 증권사 값을 그대로 보존한다(fail-safe).
4) 금리를 추정하지 않는다. 확인되지 않은 값은 rate=null 로 남기고 note에 사유를 적는다.

출력: data/rates.json, docs/data/rates.json (GitHub Pages /docs 서빙용)
"""
from __future__ import annotations

import json
import re
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup

KST = ZoneInfo("Asia/Seoul")
ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data"
DOCS_DATA_DIR = ROOT / "docs" / "data"
RATES_FILE = DATA_DIR / "rates.json"
OVERRIDES_FILE = DATA_DIR / "official_overrides.json"

TAX_RATE = 0.154  # 이자소득세 14% + 지방소득세 1.4%
CHECKED_AT = datetime.now(KST).strftime("%Y-%m-%d")

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
HEADERS = {
    "User-Agent": USER_AGENT,
    "Accept-Language": "ko-KR,ko;q=0.9",
    "Accept": "text/html,application/json;q=0.9,*/*;q=0.8",
}

BROKERS = [
    "한국투자증권",
    "미래에셋증권",
    "NH투자증권",
    "KB증권",
    "키움증권",
    "신한투자증권",
    "하나증권",
    "삼성증권",
    "메리츠증권",
]

GROUPS = {
    "한국투자증권": "기존",
    "미래에셋증권": "기존",
    "NH투자증권": "기존",
    "KB증권": "기존",
    "키움증권": "신규",
    "신한투자증권": "신규",
    "하나증권": "신규",
    "삼성증권": "신규",
    "메리츠증권": "신규",
}

# 표에 적힌 기간 표기를 비교용 표준 기간으로 옮긴다.
TERM_MAP = {
    "수시": "수시",
    "1~365일": "수시",
    "1~31일": "수시",
    "7~30일": "1개월",
    "2~60일": "1개월",
    "1개월": "1개월",
    "30일": "1개월",
    "31~60일": "1개월",
    "61~90일": "3개월",
    "3개월": "3개월",
    "90일": "3개월",
    "91~180일": "6개월",
    "6개월": "6개월",
    "180일": "6개월",
    "181~270일": "9개월",
    "9개월": "9개월",
    "270일": "9개월",
    "271~364일": "1년",
    "181~364일": "1년",
    "365일": "1년",
    "360일": "1년",
    "1년": "1년",
    "적립식": "적립식(1년)",
    "적립형": "적립식(1년)",
}

TERM_ORDER = ["수시", "1개월", "3개월", "6개월", "9개월", "1년", "적립식(1년)"]


class CollectError(RuntimeError):
    """해당 증권사의 직접 수집이 불가능할 때."""


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def http_get(url: str, referer: str | None = None, timeout: int = 25) -> str:
    headers = dict(HEADERS)
    if referer:
        headers["Referer"] = referer
    res = requests.get(url, headers=headers, timeout=timeout)
    if res.status_code == 403:
        raise CollectError(f"HTTP 403 (해외 IP 차단 또는 접근 거부): {url}")
    res.raise_for_status()
    if not res.encoding or res.encoding.lower() == "iso-8859-1":
        res.encoding = res.apparent_encoding or "utf-8"
    return res.text


def http_json(url: str, referer: str | None = None, timeout: int = 25):
    text = http_get(url, referer=referer, timeout=timeout)
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:  # pragma: no cover - 방어용
        raise CollectError(f"JSON 파싱 실패: {exc}") from exc


def to_float(value) -> float | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).replace(",", "").replace("%", "").strip()
    if not text or text in {"-", "—", "N/A"}:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def normalize_term(raw: str) -> str:
    text = re.sub(r"\s+", "", str(raw))
    if text in TERM_MAP:
        return TERM_MAP[text]
    for key, value in TERM_MAP.items():
        if key.replace(" ", "") == text:
            return value
    return text or "기타"


def normalize_date(raw) -> str | None:
    """'20261130', '2026.11.30', '2026/11/30', '26.11.18', '2026년 11월 18일' → 'YYYY-MM-DD'."""
    if raw is None:
        return None
    text = str(raw)
    m = re.search(r"(20\d{2})[.\-/년\s]*(\d{1,2})[.\-/월\s]*(\d{1,2})", text)
    if m:
        y, mo, d = (int(x) for x in m.groups())
        return f"{y:04d}-{mo:02d}-{d:02d}"
    m = re.search(r"\b(\d{2})[.\-/](\d{1,2})[.\-/](\d{1,2})", text)
    if m:
        y, mo, d = (int(x) for x in m.groups())
        return f"{2000 + y:04d}-{mo:02d}-{d:02d}"
    return None


def make_item(
    broker: str,
    *,
    currency: str,
    type_: str,
    term_raw: str,
    term_detail: str | None = None,
    rate,
    condition: str,
    early_redemption: str | None,
    as_of: str | None,
    source_url: str,
    credit_rating: str | None,
    credit_rating_source: str | None,
    note: str | None = None,
    calc_basis: str = "lump",
) -> dict:
    rate_value = to_float(rate)
    term = normalize_term(term_raw)
    item = {
        "broker": broker,
        "broker_group": GROUPS.get(broker),
        "credit_rating": credit_rating,
        "credit_rating_source": credit_rating_source,
        "currency": currency,
        "type": type_,
        "term": term,
        "term_detail": term_detail or term_raw,
        "rate": rate_value,
        "after_tax_rate": round(rate_value * (1 - TAX_RATE), 3) if rate_value is not None else None,
        "condition": condition,
        "early_redemption": early_redemption,
        "as_of": as_of,
        "checked_at": CHECKED_AT,
        "source_url": source_url,
        "calc_basis": calc_basis,
        "note": note,
    }
    item["id"] = re.sub(
        r"[^0-9A-Za-z가-힣]+",
        "-",
        f"{broker}-{currency}-{type_}-{term}-{item['term_detail']}",
    ).strip("-")
    return item


# --------------------------------------------------------------------------- #
# 증권사별 직접 수집
# --------------------------------------------------------------------------- #
def fetch_miraeasset() -> list[dict]:
    broker = "미래에셋증권"
    base = "https://securities.miraeasset.com"
    referer = f"{base}/mw/mks/mks3001/r02.do"
    payload = http_json(f"{base}/hks/hks3000/a15.json", referer=referer)
    if payload.get("result") != "success":
        raise CollectError("a15.json 응답 실패")

    meta = http_json(f"{base}/hks/hks3000/a16.json", referer=referer)
    rating = meta.get("evco_crd_grd_vl") or "AA"
    rating_source = f"{meta.get('co_nm', '한국신용평가')} {normalize_date(meta.get('grd_aplc_dt'))}"
    as_of = normalize_date(payload.get("inrt_aplc_bas_dt"))

    page_rate = {
        "CMA": ("수시형/CMA", "CMA 1~31일 (자동재투자)"),
        "수시형": ("수시형", "1~365일"),
        "만기형": ("약정식", None),
    }

    items: list[dict] = []
    for grid, label, currency in (
        ("grid02", "개인", "KRW"),
        ("grid04", "개인", "USD"),
        ("grid01", "법인", "KRW"),
    ):
        for row in payload.get(grid, []) or []:
            raw_type = row.get("isu_bill_itm_dl_ptn_nm", "")
            type_, detail = page_rate.get(raw_type, ("약정식", None))
            term_detail = detail or row.get("ivst_term_nm", "")
            min_buy = to_float(row.get("isu_bill_min_buy_a"))
            if currency == "USD":
                condition = f"{label} · 외화(USD)"
                if min_buy:
                    condition += f" · 최소 {min_buy:,.0f} USD"
            else:
                condition = f"{label}"
                if min_buy and min_buy >= 10000:
                    condition += f" · 최소 {min_buy:,.0f}원"
                elif min_buy:
                    condition += f" · 최소 {min_buy:,.0f}원"
            items.append(
                make_item(
                    broker,
                    currency=currency,
                    type_=type_,
                    term_raw=row.get("ivst_term_nm", ""),
                    term_detail=term_detail,
                    rate=row.get("ctrt_irt"),
                    condition=condition,
                    early_redemption=(
                        "1~90일 약정수익률의 30%, 91~364일 50% "
                        "(발행어음형 CMA·수시형은 패널티 없음)"
                    ),
                    as_of=as_of,
                    source_url=referer,
                    credit_rating=rating,
                    credit_rating_source=rating_source,
                    calc_basis="usd" if currency == "USD" else "lump",
                    note=(
                        "공식 상품안내 API(a15.json)의 고시 기준일 값이다. 이후 금리 변경은 해당 페이지 갱신분이 반영된다."
                        if grid == "grid02" and row.get("ivst_term_nm") in {"365일", "271~364일"}
                        else None
                    ),
                )
            )
    return items


def fetch_kb() -> list[dict]:
    broker = "KB증권"
    page_url = "https://www.kbsec.com/go.able?linkcd=m01090000"
    data = http_json(
        "https://www.kbsec.com/ndataweb/json/main/rate_manage.json", referer=page_url
    )
    html = http_get(page_url)
    soup = BeautifulSoup(html, "html.parser")
    page_text = soup.get_text(" ", strip=True)

    m = re.search(r"발행어음형은\s*발행사\s*\((AA\+?),\s*([0-9.]+)\s*([^)]+)\)", page_text)
    rating = m.group(1) if m else "AA+"
    rating_source = f"{m.group(3).strip()} {normalize_date(m.group(2))}" if m else "한국신용평가 2026.06.01"
    as_of = normalize_date(data.get("kbaK100"))

    def rate(key: str):
        return to_float(data.get(key))

    items: list[dict] = []
    rows = [
        # (개인 키, 법인 키, 표기, 표준기간, 유형)
        ("kbaK110", "kbaK120", "CMA 발행어음형", "수시", "수시형/CMA"),
        ("kbaK111", "kbaK121", "수시식", "수시", "수시형"),
        ("kbaK112", "kbaK122", "약정식 1개월(30일)", "1개월", "약정식"),
        ("kbaK113", "kbaK123", "약정식 3개월(90일)", "3개월", "약정식"),
        ("kbaK114", "kbaK124", "약정식 6개월(180일)", "6개월", "약정식"),
        ("kbaK115", "kbaK125", "약정식 9개월(270일)", "9개월", "약정식"),
        ("kbaK116", "kbaK126", "약정식 1년(360일)", "1년", "약정식"),
    ]
    for pkey, ckey, detail, term, type_ in rows:
        early = "수시식은 약정수익률과 동일" if term == "수시" else "약정수익률의 50%"
        items.append(
            make_item(
                broker,
                currency="KRW",
                type_=type_,
                term_raw=term,
                term_detail=detail,
                rate=rate(pkey),
                condition="개인 · 최소 100만원" if term != "수시" or "CMA" not in detail else "개인 · 1원 이상",
                early_redemption=early,
                as_of=as_of,
                source_url=page_url,
                credit_rating=rating,
                credit_rating_source=rating_source,
            )
        )
        if term != "수시":
            items.append(
                make_item(
                    broker,
                    currency="KRW",
                    type_=type_,
                    term_raw=term,
                    term_detail=detail,
                    rate=rate(ckey),
                    condition="법인 · 최소 100만원",
                    early_redemption=early,
                    as_of=as_of,
                    source_url=page_url,
                    credit_rating=rating,
                    credit_rating_source=rating_source,
                )
            )

    items.append(
        make_item(
            broker,
            currency="KRW",
            type_="적립식",
            term_raw="적립식",
            term_detail="KB able 적립식 발행어음 12개월",
            rate=rate("kbaK117"),
            condition="개인 · 월 10만~1,000만원",
            early_redemption="중도상환 시 수수료 부과",
            as_of=as_of,
            source_url=page_url,
            credit_rating=rating,
            credit_rating_source=rating_source,
            calc_basis="installment",
        )
    )

    stepup = [
        ("kbaK211", "Step-up(3개월) 1회차"),
        ("kbaK212", "Step-up(3개월) 2회차"),
        ("kbaK213", "Step-up(3개월) 3회차"),
        ("kbaK214", "Step-up(3개월) 4회차"),
        ("kbaK231", "Step-up(6개월) 1회차"),
        ("kbaK232", "Step-up(6개월) 2회차"),
    ]
    for key, detail in stepup:
        term = "3개월" if "3개월" in detail else "6개월"
        items.append(
            make_item(
                broker,
                currency="KRW",
                type_="약정식",
                term_raw=term,
                term_detail=detail,
                rate=rate(key),
                condition="개인 · 최소 100만원 · 최초 매수일 기준 금리로 자동 재투자(총 12개월)",
                early_redemption="약정수익률의 50%",
                as_of=as_of,
                source_url=page_url,
                credit_rating=rating,
                credit_rating_source=rating_source,
            )
        )

    for key, detail, term in (
        ("kbaK311", "외화 수시식", "수시"),
        ("kbaK312", "외화 약정식 3개월(90일)", "3개월"),
        ("kbaK313", "외화 약정식 6개월(180일)", "6개월"),
        ("kbaK314", "외화 약정식 1년(360일)", "1년"),
    ):
        items.append(
            make_item(
                broker,
                currency="USD",
                type_="수시형" if term == "수시" else "약정식",
                term_raw=term,
                term_detail=detail,
                rate=rate(key),
                condition="개인·법인 · 최소 1,000 USD (비거주자·외국인 제외)",
                early_redemption="수시식은 약정수익률과 동일 / 약정식은 50%",
                as_of=as_of,
                source_url=page_url,
                credit_rating=rating,
                credit_rating_source=rating_source,
                calc_basis="usd",
            )
        )
    return items


def fetch_hana() -> list[dict]:
    broker = "하나증권"
    page_url = "https://www.hanaw.com/main/finance/drownBill/NS_010100_P1.cmd"
    sub_url = "https://www.hanaw.com/main/finance/drownBill/NS_010100_P1S1.cmd"
    html = http_get(sub_url, referer=page_url)
    soup = BeautifulSoup(html, "html.parser")
    text = soup.get_text(" ", strip=True)

    as_of = None
    m = re.search(r"기준일\s*:\s*([0-9]{4}\.[0-9]{2}\.[0-9]{2})", text)
    if m:
        as_of = normalize_date(m.group(1))

    m = re.search(r"하나증권\s*신용등급\s*:\s*(AA\+?-?0?)\s*\(([^)]*)\)", text)
    rating = m.group(1) if m else "AA"
    rating_source = None
    if m:
        src = m.group(2)
        d = normalize_date(src)
        rating_source = ("한국신용평가·한국기업평가 " + d) if d else src

    table = None
    for tb in soup.find_all("table"):
        if "수시형" in tb.get_text(" ", strip=True) and "약정형" in tb.get_text(" ", strip=True):
            table = tb
            break
    if table is None:
        raise CollectError("하나증권 원화 발행어음 금리표를 찾지 못함")

    trs = table.find_all("tr")
    terms_row = [c.get_text(" ", strip=True) for c in trs[1].find_all(["th", "td"])]
    person_row = None
    for tr in trs[2:]:
        cells = [c.get_text(" ", strip=True) for c in tr.find_all(["th", "td"])]
        if cells and cells[0].startswith("개인"):
            person_row = cells[1:]
            break
    if not person_row:
        raise CollectError("하나증권 개인 금리 행을 찾지 못함")

    term_map = {
        "1 ~ 365일": ("수시", "수시형", "1~365일 (수시형)"),
        "61 ~ 90일": ("3개월", "약정식", "61~90일"),
        "91 ~ 180일": ("6개월", "약정식", "91~180일"),
        "181 ~ 270일": ("9개월", "약정식", "181~270일"),
        "271 ~ 364일": ("1년", "약정식", "271~364일"),
        "365일": ("1년", "약정식", "365일"),
    }
    items: list[dict] = []
    for idx, raw_term in enumerate(terms_row):
        raw = re.sub(r"\s+", " ", raw_term).strip()
        if idx >= len(person_row):
            break
        rate_value = person_row[idx]
        if not re.search(r"\d", rate_value):
            continue
        if raw == "365일" and idx == len(terms_row) - 1:
            type_ = "적립식"
            term = "적립식(1년)"
            detail = "적립형 365일 (월 10만~1,000만원)"
            calc = "installment"
            early = "중도상환 시 고시 차등수익률"
        else:
            term, type_, detail = term_map.get(raw, (normalize_term(raw), "약정식", raw))
            calc = "lump"
            early = "수시형은 약정수익률과 동일 / 약정형은 매수시점 고시수익률의 50%"
        items.append(
            make_item(
                broker,
                currency="KRW",
                type_=type_,
                term_raw=term,
                term_detail=detail,
                rate=rate_value,
                condition=(
                    "개인 · 최소 100만원 (적립형 월 10만~1,000만원)"
                    if type_ == "적립식"
                    else "개인 · 최소 100만원"
                ),
                early_redemption=early,
                as_of=as_of,
                source_url=sub_url,
                credit_rating=rating,
                credit_rating_source=rating_source,
                calc_basis=calc,
            )
        )
    return items


SHINHAN_TERM_BY_DAYS = {
    "90": ("3개월", "90일"),
    "180": ("6개월", "180일"),
    "270": ("9개월", "270일"),
    "365": ("1년", "365일"),
}


def fetch_shinhan() -> list[dict]:
    """신한투자증권 발행어음 가이드(580304).

    페이지 본문(정적 HTML)은 낡은 고시 표(2026.02.02 기준)를 담고 있어 화면 표값을 쓸 수 없다.
    페이지가 실제로 그리는 값은 580304V01/data.do(공식 JSON)에서 오므로 여기서 읽는다.
    """
    broker = "신한투자증권"
    page_url = "https://www.shinhansec.com/siw/wealth-management/bond-rp/580304/view.do"
    api_url = "https://www.shinhansec.com/siw/wealth-management/bond-rp/580304V01/data.do"

    headers = dict(HEADERS)
    headers.update(
        {
            "Referer": page_url,
            "Accept": "application/json, text/javascript, */*; q=0.01",
            "X-Requested-With": "XMLHttpRequest",
            "Content-Type": "application/json;charset=UTF-8",
        }
    )
    res = requests.post(api_url, headers=headers, json={}, timeout=25)
    if res.status_code == 403:
        raise CollectError(f"HTTP 403 (해외 IP 차단 또는 접근 거부): {api_url}")
    res.raise_for_status()
    try:
        rows = (res.json().get("body") or {}).get("list01") or []
    except ValueError as exc:
        raise CollectError(f"신한투자증권 data.do JSON 파싱 실패: {exc}") from exc
    if not rows:
        raise CollectError("신한투자증권 data.do에 금리 행이 없음")

    # 신용등급은 본문에서 읽는다(없으면 비워 둔다 — 추정하지 않음).
    rating = None
    rating_source = None
    try:
        text = BeautifulSoup(http_get(page_url), "html.parser").get_text(" ", strip=True)
        m = re.search(r"신한투자증권\((AA0?),\s*([0-9.]+),\s*([^)]+)\)", text)
        if m:
            rating = m.group(1)
            rating_source = f"{m.group(3)} {normalize_date(m.group(2))}"
    except Exception:  # noqa: BLE001 - 등급은 부가정보라 수집 실패를 넘긴다
        pass

    # 표 기준일 = 각 상품 적용일자 중 최신(2026-11-30). 상품별 적용일자는 note에 남긴다.
    applied = {}
    for row in rows:
        date = normalize_date(row.get("적용일자"))
        if not date:
            continue
        key = "수시" if str(row.get("발행어음대분류코드")) == "1" else str(row.get("만기일수"))
        applied[key] = date
    page_as_of = max(applied.values()) if applied else None
    if not page_as_of:
        raise CollectError("신한투자증권 적용일자를 읽지 못함")

    items: list[dict] = []
    for row in rows:
        rate_value = to_float(row.get("발행어음개인약정이율"))
        if not rate_value:
            continue
        if str(row.get("발행어음대분류코드")) == "1":
            term, type_, detail = "수시", "수시형", "수시형 (365일 운용)"
            product_date = applied.get("수시")
        else:
            days = str(row.get("만기일수"))
            if days not in SHINHAN_TERM_BY_DAYS:
                continue
            term, detail = SHINHAN_TERM_BY_DAYS[days]
            type_ = "약정식"
            product_date = applied.get(days)
        items.append(
            make_item(
                broker,
                currency="KRW",
                type_=type_,
                term_raw=term,
                term_detail=detail,
                rate=rate_value,
                condition="개인 · 최소 100만원 (1원 단위)",
                early_redemption=("수시형은 약정이율과 동일 / 약정형은 약정이율의 50%"),
                as_of=page_as_of,
                source_url=page_url,
                credit_rating=rating,
                credit_rating_source=rating_source,
                note=(
                    f"공식 data.do(580304V01) 수집 · 상품 적용일자 {product_date}"
                    if product_date
                    else "공식 data.do(580304V01) 수집"
                ),
            )
        )
    return items


def fetch_samsung() -> list[dict]:
    broker = "삼성증권"
    page_url = "https://onestopsamsungpop.co.kr/event/issued-note/"
    html = http_get(page_url)
    text = BeautifulSoup(html, "html.parser").get_text(" ", strip=True)

    m = re.search(r"(\d{2})\.(\d{1,2})\.(\d{1,2})\s*기준", text)
    as_of = f"20{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}" if m else None

    m = re.search(r"삼성증권,\s*(AA\+?),\s*([0-9.]+)\.?\s*(NICE|한국기업평가|한국신용평가)", text)
    rating = m.group(1) if m else "AA+"
    rating_source = f"{m.group(3)} {normalize_date(m.group(2))}" if m else None

    items: list[dict] = []
    rows = re.findall(r'"label":"([^"]+)","value":"([^"]+)"', html)
    for label, value in rows:
        value_clean = value.replace("\\n", " ").replace("\n", " ")
        rm = re.search(r"(\d+~\d+일물)\s*(\d+\.\d+)%", value_clean)
        if not rm:
            continue
        span, rate_value = rm.group(1), rm.group(2)
        limit = re.search(r"\(인당\s*([^)]+)\)", value_clean)
        term = "3개월" if span.startswith("2~") else "6개월"
        items.append(
            make_item(
                broker,
                currency="KRW",
                type_="특판",
                term_raw=term,
                term_detail=span + (" (최장 90일)" if span.startswith("2~") else ""),
                rate=rate_value,
                condition=f"{label} · " + (limit.group(1) if limit else "한도 별도"),
                early_redemption="약정수익률의 50%",
                as_of=as_of,
                source_url=page_url,
                credit_rating=rating,
                credit_rating_source=rating_source,
                note="2026년 12월 말까지 가입 가능, 한도 소진 시 마감. 일반(수시·약정·적립) 수익률은 mPOP 앱에서만 고시된다.",
            )
        )
    if not items:
        raise CollectError("삼성증권 특판 금리표를 찾지 못함")
    return items


def fetch_meritz() -> list[dict]:
    broker = "메리츠증권"
    page_url = "https://moumevent.com/issuednote"
    html = http_get(page_url)
    text = BeautifulSoup(html, "html.parser").get_text(" ", strip=True)

    m = re.search(r"(\d{2})년\s*(\d{1,2})월\s*(\d{1,2})일\s*기준", text)
    as_of = f"20{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}" if m else None

    m = re.search(r"신용등급\s*(AA\+?),\s*([0-9.]+)\s*기준,\s*([가-힣]+)", text)
    rating = m.group(1) if m else "AA"
    rating_source = f"{m.group(3)} {normalize_date(m.group(2))}" if m else None

    m = re.search(r"연\s*(\d\.\d)%", text)
    if not m:
        raise CollectError("메리츠증권 특판 금리를 찾지 못함")
    rate_value = m.group(1)

    return [
        make_item(
            broker,
            currency="KRW",
            type_="특판",
            term_raw="1년",
            term_detail="365일",
            rate=rate_value,
            condition="MOUM 최초 계좌 개설 신규 고객 · 1인 100만~300만원 · 총 100억원 한도",
            early_redemption="1~180일 매수시점 고시수익률의 20%, 181~364일 50%",
            as_of=as_of,
            source_url=page_url,
            credit_rating=rating,
            credit_rating_source=rating_source,
            note="가입기간 2026.11.23~한도 소진 시. 일반 수시·약정 수익률은 당사 홈페이지 발행어음 소개에 고시되며(해외 IP 차단으로 보완값 병합), 이 특판은 MOUM 이벤트 페이지 고시다.",
        )
    ]


def fetch_kis() -> list[dict]:
    # 한국투자증권은 해외 IP 접속을 차단한다(403 '해외 접속 제한 안내').
    http_get("https://securities.koreainvestment.com/main/banking/product/TFBAK300000.jsp")
    raise CollectError("한국투자증권 응답에 금리표가 없음")


def fetch_kiwoom() -> list[dict]:
    # 키움증권은 일반 발행어음 금리표를 웹에 고시하지 않는다(앱 전용).
    html = http_get("https://www.kiwoom.com/mobwm/main")
    if "발행어음" not in html:
        raise CollectError("키움증권 웹에서 발행어음 금리표를 찾지 못함(앱 전용)")
    raise CollectError("키움증권 금리표는 앱(영웅문S#)에서만 제공됨")


def fetch_nh() -> list[dict]:
    # NH투자증권 금리표는 commonTr.json(H5264) AJAX로 내려오며, 스크립트 호출에는 빈 응답을 준다.
    raise CollectError("NH투자증권 금리표는 AJAX(commonTr.json) 전용 — requests 호출 시 빈 응답")


FETCHERS = {
    "한국투자증권": fetch_kis,
    "미래에셋증권": fetch_miraeasset,
    "NH투자증권": fetch_nh,
    "KB증권": fetch_kb,
    "키움증권": fetch_kiwoom,
    "신한투자증권": fetch_shinhan,
    "하나증권": fetch_hana,
    "삼성증권": fetch_samsung,
    "메리츠증권": fetch_meritz,
}

MODE = {
    "한국투자증권": "browser_override",
    "미래에셋증권": "actions_direct",
    "NH투자증권": "browser_override",
    "KB증권": "actions_direct",
    "키움증권": "browser_override",
    "신한투자증권": "actions_direct",
    "하나증권": "actions_direct",
    "삼성증권": "actions_direct",
    "메리츠증권": "actions_direct",
}


# --------------------------------------------------------------------------- #
# merge / output
# --------------------------------------------------------------------------- #
def load_json(path: Path, default):
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            print(f"[WARN] {path} JSON 파싱 실패 — 기본값 사용", file=sys.stderr)
    return default


def collect() -> tuple[list[dict], dict]:
    previous = load_json(RATES_FILE, {"items": []}).get("items", [])
    overrides = load_json(OVERRIDES_FILE, {"items": []}).get("items", [])

    items: list[dict] = []
    status: dict[str, dict] = {}

    for broker in BROKERS:
        fetcher = FETCHERS[broker]
        try:
            fetched = fetcher()
            if not fetched:
                raise CollectError("수집 결과 없음")
            for item in fetched:
                item.setdefault("fetch_mode", MODE[broker])
                item["status"] = "direct"
                item["status_label"] = "직접 수집"

            # 직접 수집이 성공한 증권사라도, 그 페이지에 없는 항목(예: 일반 금리표)은
            # merge=append 보완값으로 함께 붙인다. 값이 겹치면 직접 수집을 우선한다.
            seen_ids = {i.get("id") for i in fetched}
            appended: list[dict] = []
            for raw in overrides:
                if raw.get("broker") != broker or raw.get("merge") != "append":
                    continue
                item = dict(raw)
                item.pop("merge", None)
                item["fetch_mode"] = "browser_override"
                item["status"] = "override"
                item["status_label"] = "보완값(공식 확인)"
                item["checked_at"] = CHECKED_AT
                item.setdefault("after_tax_rate", None)
                if item.get("rate") is not None:
                    item["after_tax_rate"] = round(float(item["rate"]) * (1 - TAX_RATE), 3)
                item["id"] = re.sub(
                    r"[^0-9A-Za-z가-힣]+",
                    "-",
                    f"{item['broker']}-{item['currency']}-{item['type']}-{item['term']}-{item.get('term_detail', '')}",
                ).strip("-")
                if item["id"] in seen_ids:
                    continue
                seen_ids.add(item["id"])
                appended.append(item)
            fetched.extend(appended)
            items.extend(fetched)
            status[broker] = {
                "status": "mixed" if appended else "direct",
                "label": "직접 수집" if not appended else "직접 수집 + 보완값",
                "fetch_mode": MODE[broker],
                "message": (
                    None
                    if not appended
                    else f"직접 수집 {len(fetched) - len(appended)}건 + 보완값 {len(appended)}건"
                ),
                "item_count": len(fetched),
                "as_of": max((i["as_of"] for i in fetched if i.get("as_of")), default=None),
            }
            print(
                f"[OK] {broker}: {len(fetched) - len(appended)}건 직접 수집"
                + (f" + 보완값 {len(appended)}건" if appended else "")
            )
        except Exception as exc:  # noqa: BLE001 - 어떤 실패든 보완/캐시로 넘긴다
            override_items = [dict(i) for i in overrides if i.get("broker") == broker]
            if override_items:
                for item in override_items:
                    item["fetch_mode"] = "browser_override"
                    item["status"] = "override"
                    item["status_label"] = "보완값(공식 확인)"
                    item["checked_at"] = CHECKED_AT
                    item.setdefault("after_tax_rate", None)
                    if item.get("rate") is not None:
                        item["after_tax_rate"] = round(float(item["rate"]) * (1 - TAX_RATE), 3)
                    item["id"] = re.sub(
                        r"[^0-9A-Za-z가-힣]+",
                        "-",
                        f"{item['broker']}-{item['currency']}-{item['type']}-{item['term']}-{item.get('term_detail', '')}",
                    ).strip("-")
                items.extend(override_items)
                status[broker] = {
                    "status": "override",
                    "label": "보완값(공식 확인)",
                    "fetch_mode": "browser_override",
                    "message": str(exc),
                    "item_count": len(override_items),
                    "as_of": max(
                        (i["as_of"] for i in override_items if i.get("as_of")), default=None
                    ),
                }
                print(f"[OVERRIDE] {broker}: {exc} -> 보완값 {len(override_items)}건")
                continue

            cached = [dict(i) for i in previous if i.get("broker") == broker]
            if cached:
                for item in cached:
                    item["status"] = "cache"
                    item["status_label"] = "직전 값 유지"
                    item["fetch_mode"] = "cache"
                items.extend(cached)
                status[broker] = {
                    "status": "cache",
                    "label": "직전 값 유지",
                    "fetch_mode": "cache",
                    "message": str(exc),
                    "item_count": len(cached),
                    "as_of": max((i["as_of"] for i in cached if i.get("as_of")), default=None),
                }
                print(f"[CACHE] {broker}: {exc} -> 직전 값 {len(cached)}건 유지")
                continue

            status[broker] = {
                "status": "unavailable",
                "label": "확인 불가",
                "fetch_mode": MODE[broker],
                "message": str(exc),
                "item_count": 0,
                "as_of": None,
            }
            print(f"[MISS] {broker}: {exc} -> 확인 불가")

    return items, status


def sort_items(items: list[dict]) -> list[dict]:
    def key(item):
        rate = item.get("rate")
        term_idx = TERM_ORDER.index(item["term"]) if item.get("term") in TERM_ORDER else 99
        return (
            0 if rate is not None else 1,
            -(rate or 0),
            BROKERS.index(item["broker"]) if item.get("broker") in BROKERS else 99,
            term_idx,
        )

    return sorted(items, key=key)


def build_payload(items: list[dict], status: dict) -> dict:
    now = datetime.now(KST)
    rated = [i for i in items if i.get("rate") is not None]
    as_of_values = sorted(i["as_of"] for i in rated if i.get("as_of"))

    return {
        "updated_at": now.strftime("%Y-%m-%d %H:%M KST"),
        "checked_at": CHECKED_AT,
        "tax_rate": TAX_RATE,
        "count": len(items),
        "rated_count": len(rated),
        "as_of_min": as_of_values[0] if as_of_values else None,
        "as_of_max": as_of_values[-1] if as_of_values else None,
        "brokers": status,
        "broker_order": BROKERS,
        "term_order": TERM_ORDER,
        "items": items,
    }


def main() -> int:
    items, status = collect()
    payload = build_payload(sort_items(items), status)

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    DOCS_DATA_DIR.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    RATES_FILE.write_text(text + "\n", encoding="utf-8")
    (DOCS_DATA_DIR / "rates.json").write_text(text + "\n", encoding="utf-8")

    direct = [b for b, v in status.items() if v["status"] == "direct"]
    override = [b for b, v in status.items() if v["status"] == "override"]
    mixed = [b for b, v in status.items() if v["status"] == "mixed"]
    cache = [b for b, v in status.items() if v["status"] == "cache"]
    missing = [b for b, v in status.items() if v["status"] == "unavailable"]

    print("-" * 60)
    print(f"총 {payload['count']}건 (금리 확인 {payload['rated_count']}건) → {RATES_FILE}")
    print(f"직접 수집 {len(direct)}곳: {', '.join(direct) or '-'}")
    print(f"보완값 {len(override)}곳: {', '.join(override) or '-'}")
    print(f"직접+보완 {len(mixed)}곳: {', '.join(mixed) or '-'}")
    print(f"직전 값 유지 {len(cache)}곳: {', '.join(cache) or '-'}")
    print(f"확인 불가 {len(missing)}곳: {', '.join(missing) or '-'}")
    print(f"기준일 범위: {payload['as_of_min']} ~ {payload['as_of_max']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
