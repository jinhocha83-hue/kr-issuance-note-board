# 국내 9개 증권사 발행어음 금리 비교 보드

국내 발행어음 사업자 9곳(한국투자·미래에셋·NH투자·KB·키움·신한투자·하나·삼성·메리츠)의
공식 고시 금리를 모아 **세전/세후(15.4%) 금리와 예상 세후 이자**를 비교하는 GitHub Pages 보드입니다.

- 보드: `docs/index.html` (GitHub Pages `/docs` 서빙)
- 데이터: `docs/data/rates.json` — 화면은 `data/rates.json` 상대경로로 읽습니다.
- 수집: `scripts/fetch_rates.py` — GitHub Actions에서 매일 09:30 KST 실행
- 검사: `scripts/validate_data.py`, 테스트: `tests/test_fetch.py`

## 데이터 원칙 (중요)

1. **추정 금지.** 값은 각 증권사 공식 페이지에서 직접 확인한 것만 넣습니다.
2. 확인이 안 되는 값은 `rate: null`로 두고 `note`에 사유를 적습니다. 블로그·기사 수치로 채우지 않습니다.
3. 수집 우선순위
   - ① `actions_direct` — Actions(requests+BeautifulSoup)에서 공식 페이지/JSON 직접 파싱
   - ② `browser_override` — 직접 수집이 막힌 곳은 `data/official_overrides.json`의 **공식 확인값**으로 보완
   - ③ `cache` — 둘 다 없으면 직전 `rates.json`의 해당 증권사 값을 그대로 보존(fail-safe)
   - ④ `unavailable` — 아무것도 없으면 "확인 불가"로 표시(금리 추정 없음)

## 증권사별 수집 방식 (2026-12-02 확인)

| 증권사 | 방식 | 근거 페이지 | 비고 |
|---|---|---|---|
| 한국투자증권 | `browser_override` | securities.koreainvestment.com | **해외 IP 차단(403)**. 국내 회선/Actions 모두 불가 → 보완값. 신용등급도 공식 페이지 미확인 |
| 미래에셋증권 | `actions_direct` | 상품안내 `a15.json`·`a16.json` | 원화 개인/법인·외화(USD) + 기준일·신용등급 |
| NH투자증권 | `browser_override` | `m.nhsec.com` 발행어음 상세 | 금리표가 `commonTr.json`(H5264) AJAX 전용 → 보완값(2026-12-01 고시) |
| KB증권 | `actions_direct` | `rate_manage.json`(kbaK***) | 원화·Step-up·적립식·외화 전부 |
| 키움증권 | `browser_override` | kiwoom.com | 일반 금리표를 웹에 고시하지 않음(앱 전용) → 금리 미확인 표기 |
| 신한투자증권 | `actions_direct` | 발행어음 가이드 `580304V01/data.do` | 본문 정적 HTML은 2026.02.02 기준 낡은 표라 페이지가 실제로 그리는 공식 JSON에서 수집(2026-11-30 기준) |
| 하나증권 | `actions_direct` | `NS_010100_P1S1.cmd` | 원화 수시·약정·적립 (2026-11-27) |
| 삼성증권 | `actions_direct` | 발행어음 이벤트 페이지 | **특판만 공개**(2~90일 5.5%, 91~180일 4.0%, 2026-11-18 기준) |
| 메리츠증권 | `actions_direct` | `moumevent.com/issuednote` | **특판만 공개**(1년 5.9%, 2026-11-23 기준) |

## 수집 스키마

```json
{
  "broker": "KB증권",
  "broker_group": "기존",
  "credit_rating": "AA+",
  "credit_rating_source": "한국신용평가 2026-06-01",
  "currency": "KRW",
  "type": "약정식",
  "term": "1년",
  "term_detail": "약정식 1년(360일)",
  "rate": 4.0,
  "after_tax_rate": 3.384,
  "condition": "개인 · 최소 100만원",
  "early_redemption": "약정수익률의 50%",
  "as_of": "2026-11-30",
  "checked_at": "2026-12-02",
  "source_url": "https://www.kbsec.com/go.able?linkcd=m01090000",
  "fetch_mode": "actions_direct",
  "status": "direct",
  "calc_basis": "lump",
  "note": null
}
```

- `term`은 `수시 / 1개월 / 3개월 / 6개월 / 9개월 / 1년 / 적립식(1년)`으로 표준화하고 원문 구간은 `term_detail`에 둡니다.
- `after_tax_rate = round(rate × 0.846, 3)` (이자소득세 14% + 지방소득세 1.4%).
- `calc_basis`: `lump`(일시납 원화) / `installment`(적립식, 월 납입) / `usd`(외화).
- `status`: `direct` / `override` / `cache` / `unavailable` — 화면 배지로 구분합니다.

## 로컬 실행

```bash
pip install -r requirements.txt
python scripts/fetch_rates.py      # data/rates.json, docs/data/rates.json 생성
python scripts/validate_data.py    # 스키마·정합성 검사
python -m pytest -q tests          # 단위 테스트
python -m http.server 8000 -d docs # http://localhost:8000
```

## GitHub Pages

저장소 Settings → Pages → Source: `Deploy from a branch` → Branch `main` / folder `/docs`.

## 자동 갱신

`.github/workflows/daily_update.yml`이 매일 09:30 KST(`cron: '30 0 * * *'`)에
`fetch_rates.py` → `validate_data.py`를 실행하고, 바뀐 `data/rates.json`·`docs/data/rates.json`을 커밋합니다.
수동 실행은 Actions 탭의 `Run workflow`.

> Pickle의 GitHub 앱은 `workflows` 쓰기 권한이 없어 이 파일은 푸시되지 않습니다.
> 저장소 웹 화면에서 `Add file → Create new file`로 `.github/workflows/daily_update.yml`을 직접 만들어 주세요.

## 알려진 한계

- **한국투자증권**: 홈페이지가 "해외에서 이용하실 수 없습니다"로 해외 IP를 차단합니다. 국내 회선에서 확인한 값을
  `official_overrides.json`에 넣어야 하며, 2026-12-02 기준으로는 공식 확인 전이라 금리를 비워 두었습니다.
- **키움증권**: 일반 발행어음 금리를 웹에 고시하지 않아 앱(영웅문S#) 없이는 확인이 어렵습니다.
- **신한투자증권**: 공식 가이드 표가 2026-02-02자로 멈춰 있어 실제 적용 금리와 차이가 있을 수 있습니다.
- **삼성·메리츠**: 공개 페이지에는 특판만 있고 일반 수익률은 앱에서만 확인됩니다.
- 발행어음은 예금자보호 대상이 아니며, 이 보드는 투자 권유가 아닙니다.
