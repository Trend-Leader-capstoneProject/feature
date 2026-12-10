# Trend Leader 자동 공급 정책 개선 설계 확정안 v1.0

- 2026-11-30 KST, 사용자 v0.1 DRAFT 일괄 승인.
- dev a83e1ae, PR #142 / 7eca6ac437d048ca2ebed2266a16f9125ce85eb4.
- Level 2 설계 및 Level 1 구현 승인. 운영 프로필·권한·배포·merge 승인 아님.

## 실측 및 변경 범위

WSL 자동 공급 4건, 조회 적격 3건(Godot 2, IGDB 1), 나머지는 데모. 동일 Godot 제품 편중이지 overwrite 아님.
Explore KR RELATED_TOPICS now 7-d 6/6 성공: Top 146, Rising 138, 분야별 unique 합 268, 전역 unique 234, 여러 분야 중복 ID 20. 게시 적격 건수는 미확정. IT/GAME/ENTERTAINMENT/FOOD/FASHION/BEAUTY 각각 39/47/45/46/44/47.
24h 관련 필드 미확보, IT 7d RELATED_QUERIES 46개 unique 문자열. 원본 전체/민감 후보는 repository에 저장하지 않음.

신규 Explore scope에 한해 AP-3C DEC-08(단건), DEC-10(6h), DEC-14(INSERT-only/동일 ID SKIP), 기존 SearchApi 4개 분야/24h 정책 개정. 기존 scope의 계약과 실제 승인 상태 유지.

## 동결 결정

| ID | 결정 |
|---|---|
| EXP-01 | SearchApi google_trends RELATED_TOPICS, KR, now 7-d. cat IT=5, GAME=41, ENT=3, FOOD=71, FASHION=68, BEAUTY=44. 기존 공급원 구현 보존, 신규 기본 순환에서 제외. |
| EXP-02 | 12h Cycle A(IT/GAME/ENTERTAINMENT), B(FOOD/FASHION/BEAUTY) 교대. 분야별 약 24h; 첫 두 Cycle 전체 채움. 최초 전체 일괄 실행 제외. 기존 6h 승인/상태 변경 전 유지. |
| EXP-03 | 분야당 Collector 1 + 독립 Writer 1 조회. 정상 Cycle 최대 6 SearchApi 요청, 하루 12, 28일 336. 보강/재시도/기존 요청 제외; 운영 예산 및 잔여량 별도 확인. |
| EXP-04 | 분야별 신규/갱신 합계 최대 5, Cycle 최대 15. 서로 다른 유효 주제 분야당 5, 총 30 목표; 데모/만료/동일 제품 중복 제외. 부족 시 실제 적격 수만 공급. |
| EXP-05 | Rising 우선; 남는 슬롯 Top 최대 2건, 그 이상 보충 금지. 수치 혼합 정렬 금지. 검색 관심도·관측 기간·출처 표기, 출시 오인 방지. |
| EXP-06 | cat은 탐색 힌트, 신규 Topic DTO/parser/type classifier, 독립 근거로 활성 Child 판정. 탐색 root와 판정 root 불일치 시 해당 Cycle 제외; 교차 분배 후순위. |
| EXP-07 | 기존 비민감/성인 제한 유지. 일반 개념·모호한 유형·동일명 충돌은 fail closed. 유용한 구체 음식/제품/작품 및 검증된 유형만. GAME 기존 연령등급 정책 및 IGDB 정확 매칭 증거 필수. 기존 Wikidata exact kowiki sitelink에 영문 제목 임의 입력 금지; 신규 identity/label binding은 검증된 별도 규칙, 보강 예산 구현 전 확정. 부족하면 후보 제외. |
| EXP-08 | searchapi-explore-topic: namespace; 인코딩/해시/source_key 호환 검증. 동일 ID 한 주제, 다른 ID 동일 제목 및 기존 공급원/데모 충돌 임의 병합/덮어쓰기 금지. cat별 점수 합산 금지. |
| EXP-09 | 마지막 검증 관측 후 48h(경계 포함 비노출). 기존 IGDB 30d/Trending Now 24h/Godot 정책 유지. 노출 만료와 실제 저장/삭제 구분, 이용조건 확인. |
| EXP-10 | 신규 Explore 동일 ID/ACTIVE/동일 출처·분류·개체 재검증 시에만 source collected_at, trends.last_collected_at, 허용 관측 설명 제한 UPDATE. HIDDEN 복구 금지, 제목·분류·이미지·사용자 데이터 변경 금지. 만료 ACTIVE 재검증 시 조회 적격. 운영 권한 별도 승인. |
| EXP-11 | 분야별 최대 5개 하나의 Batch Transaction, 분야별 독립 Commit, Cycle 부분 성공 명시. Writer 분야 응답 독립 재조회 1회; ID/type/분류/적격성/관측 재검증, 불일치/소멸 후보 제외, Writer 최신 관측으로 설명 생성. 보호 잠금/철회/대상/세션/활성 분류/Journal/Commit Unknown 유지. |
| EXP-12 | Journal batch identity 분야+승인된 실행 슬롯, 기존 후보 ID와 분리. digest/attempt/보호 state 연계; 중복 슬롯/시간 롤백/부분 Commit/충돌 검증. 자동 replay 금지, 불확실 Commit 전역 HOLD. 후보 부족 및 확정된 비쓰기 실패는 분야 진단 후 정상 슬롯 진행, 429 Retry-After 준수 및 남은 요청 중단. |
| EXP-13 | 기존 API/화면 우선. 제목/자체 관측 설명/Google Trends 출처 링크/카테고리 fallback. 검증된 한국어 명칭 없으면 원문, 임의 번역·별칭 병합 금지. 수치 저장/노출은 이용 범위 확인 후. 원문 JSON/뉴스/이미지 복제 금지. 관련 기사/IGDB 이미지 기존 계약 유지, Explore 자동 이식 금지. |

## 구현 및 운영 경계

12h 정상 간격과 오류 backoff 분리; 보호 state/기존 cursor/Journal/승인 만료 보존. 슬롯/분야 상태 내구성. Collector DB 금지, 독립 Writer 최소 권한. 컬럼 단위 UPDATE 및 행 범위 검증 모두 필요; 일반 UPDATE 부여 금지. 상세 권한/동시성/source_key 검토 전 갱신 구현 확정 금지, 안전성 미확보 시 분리 후 승인. 전역 source UNIQUE 부재에 대한 Writer 직렬화 보존. 스키마/API 유지 우선, migration 필요 시 별도 Level 2. 기존 WSL 3309 및 Lightsail 운영 전환 별도 Level 3, 최대 28일 비영리 시연 조건 유지.

1. 순수 parser/type classification proposal/선택 정책 + 최소 합성 fixture. Phase 5-A에서 게시 권한을 생성하지 않는다.
2. 신규 Adapter/승인 scope/독립 재조회/identity binding/보강 예산 및 게임 등급 검증.
3. Batch/갱신/Journal/Repository/Scheduler + 기존 회귀, 격리 DB 원자성/권한/충돌/철회/429/시간 검증.
4. 별도 운영 승인 이후 두 그룹 실측 및 다음 갱신, API/Android/출처 확인. 목표 미달 기록; 부족 분야만 조정. 기존 신규 이미지/기사/Wikidata 실증 OPEN 보존.
5. PR 통합, Lightsail 및 APK 별도 승인. 신규 외부 서비스/AI 호출/불필요 PoC 제외.

## 근거

SearchApi 공식 계약 https://www.searchapi.io/docs/google-trends, https://www.searchapi.io/docs/parameters/google-trends/categories, Google 재사용 https://support.google.com/trends/answer/4365538, SearchApi https://www.searchapi.io/legal/terms. 출처 표기 안내와 제3자 권리 구분; 신규 이용범위 및 보존/삭제 검토는 운영 전 필수. 승인된 초안 v0.1 EXP-01~13 기반.

## 운영 예산 개정 — 2026-11-30 (EXP-03 초기 실증 제한)

사용자 WSL 운영 전환 승인 후 SearchApi 잔여 69 Credits 확인. 초기 WSL 실증은 최대 4개 Cycle(A/B/A/B), Cycle당 6회 선예약, 총 최대 24 SearchApi 요청. EXP-02 12h, EXP-09 48h, 독립 Writer 및 기존 승인 만료/Cooldown 유지. 보호 상태의 기존 ordinal을 선예약 카운터로 사용하며 empty/부분 성공/실패도 6회 차감(실제 소비량과 구분), 실행 전 원자적 저장, 재시작/Commit Unknown 시 자동 재실행 금지, 5번째 Cycle 및 슬롯 차단. 초기화 반복·상태 되돌리기·임의 상한 확대 금지. 잔여 45 Credits는 보고 시점의 예비분이며 실제 계정 잔여량 보장 아님. WSL과 Lightsail 동시 운영 금지, 후속 시연 예산은 별도 승인 및 계정 잔여량 확인. 기존 양 환경 Timer 중지 확인; 운영 적용 전 최신 CI/새 배포본/권한 검증 필요. 이 개정은 신규 외부 서비스·Lightsail 활성화·dev merge 승인 아님.

## 2026-12-01 공급 적격률 개선 개정 — EXP-R01~06 (사용자 일괄 승인)

기존 표본 268 root-unique 중 분류 제안 51, 동일 표본 단일 A/B 낙관 상한 24(실제 게시 수 아님). 아래 결정이 기존 EXP-05~07 중 충돌하는 범위만 대체한다. 기존 운영 승인·보호 상태·예산은 자동 확대하지 않는다.

- EXP-R01 (EXP-05 개정): Rising 우선, Top은 남은 슬롯까지 보충, 분야별 전체 최대 5. 순위/점수 혼합 금지. Collector/Writer 동일 규칙. 역할당 최대 근거 시도 8, Rising 시도 6 유지.
- EXP-R02 (EXP-06/07 개정): IT/디지털 구체 기술·제품·전문 서비스, 엔터테인먼트 구체 작품, 뷰티 구체 미용 제품의 근거 기반 범위 확대. 기존 CATEGORY_MASTER child만 사용, GAME/FOOD/FASHION 적격 분류 유지.
- EXP-R03: 독립 개체·전문 산업/유형 근거 있는 기업·브랜드·플랫폼만 제한적으로 허용. 일반 기업/인물/스포츠/지역/의료/다이어트/모호 Topic 일괄 허용 금지. 확인되지 않은 QID/산업/유형 규칙은 구현하지 않는다.
- EXP-R04: 정확한 외부 ID·유일 QID·명칭·독립 분류·GAME 등급·충돌 차단, Writer 재검증/최소 권한/Journal/HOLD 유지. 기존 승인에 없는 운영 적용은 별도 승인.
- EXP-R05: 고정 단계·사유별 집계와 처리 시간만 관측, 비밀/원문/예외 원문 금지. 기존 child 결과 계약 및 미확정 Writer HOLD 유지; state/Journal schema 변경 최소화.
- EXP-R06: 기존 SearchApi 1/root/role, 6/cycle, 4 cycle/24회 선예약, Wikidata/IGDB 시도 상한, timeout, 12h/48h 유지. 기존 운영 만료·ordinal·cooldown 보존.

적격 조건·진단 보완은 집중 테스트 및 CI 후 운영 변경을 별도 승인한다. 실제 공급량 목표 30건 달성 보장 아님. 적격 부족 시 filler 금지. 현재 WSL Timer 중지 유지.


## 2026-12-02 공급 실효성 개정 — EXP-R07~10/12 (사용자 일괄 승인)

A/B 최초 실증 7/30, GAME/FOOD 0. 11/30 기존 표본 268 root-unique 중 초기 분류 제안54/미등록146. 독립 검증 및 운영 경계는 유지하고 다음 범위만 개정한다. 실제 적격률 개선 보장 아님.

- EXP-R07: FOOD 직접 P31/P279 근거에 soup Q41415, seafood dish Q11559422, jjigae Q1062483(FOOD/기타), FASHION footwear Q161928 및 outerwear Q4388799 보완. 기존 정확한 한식 이름+독립 음식 근거 규칙 보존. 모든 직접 유형 허용 및 단일 pair 요구 유지; 알 수 없는 클래스, 충돌, 사람 차단. 실시간 그래프 탐색 없음. 공개 근거 https://www.wikidata.org/wiki/Q909649 /Q190868 /Q152574 /Q161928 /Q4388799 /Q41415 /Q11559422 /Q1062483. 과거 실측 제목의 정적 근거이며 운영 재검증 결과 아님.
- EXP-R08: GAME provider video game series는 개별 게임 계약과 불일치하여 근거 시도 전 제외. 기존 개별 게임 P31/외부 ID/IGDB 등급·메타데이터 게이트 유지. Collector/Writer 공통 그룹별 검증 순서; 최종 선택은 기존 provider position 및 Rising 우선.
- EXP-R09: IT의 web site/website/web portal 유형은 독립 직접 P31이 정확히 web portal Q186165이고 추가 parent/genre/qualifier 없음, 유일 ID와 이름 일치인 경우에만 플랫폼·서비스 허용. 근거 https://www.wikidata.org/wiki/Q186165. 일반 website, 모호 Topic, 회사·인물·다분야 일괄 허용 없음. Naver/Logitech/Steam/Olive Young의 실제 통과를 보장하지 않음.
- EXP-R10: Rising과 Top 그룹 각각 구체 후보 추정 우선, 전문 기업·포털 다음, 알려진 넓은 개념 및 제목=유형 마지막. 고정 우선순위는 검증 기회 배분 힌트이며 정보 가치/개체 적격성 증명 아님. 기존 적격 일반 개념은 삭제하거나 일괄 차단하지 않음. 최종 관측 순위/점수 혼합 금지, Writer 독립 검증 유지.
- EXP-R12: 기존 분류/개체 식별/분류 근거/게임 정책 집계 유지하며 고정 세부 정수 카운터 및 상위 합계 일치 검사 추가. Runner stderr/4096-byte 제한 유지, 비밀·원문·예외 원문 금지, stdout/state/Journal/DB 계약 불변. 새 Scheduler/Runner를 동일 보호 Backend로 적용하기 전 구 진단 schema pin Helper 호환 검토.
- EXP-R11 병행 설계(운영·호출 미승인): 현재 fixed cat/q 및 source_url(root), 기존 refresh exact URL 일치 계약 때문에 세부 cat을 단순 교체하지 않는다. 별도 비게시 표본에서 분야별 관련성/구체성/분류 통과율/중복 비교 후 동일 Collector/Writer 탐색 binding, 관측 URL 및 동일 ID refresh 출처 불일치 정책, 순환·TTL·예산·권한 검토. 신규 URL UPDATE나 source_key 변경은 승인 전 금지. 기존 카테고리 https://www.searchapi.io/docs/parameters/google-trends/categories. 추가 유료 조회 및 운영 변경 없음.

기존 EXP-R04/R06, 4 Cycle/24회 선예약, 역할당8/Rising6/IGDB5, 6 requests/Cycle, 12h/48h, 승인 만료, DB/API/Journal 및 기존 source identity 유지. 코드/합성 시험 변경 승인과 실제 운영 적용 승인 구분.

## 2026-12-03 사용자 승인 — Level 2/L3-A 표시 보강 및 L3-B 설계 경계

EXP-08/09/10/11/13의 저장·개체·만료·독립 검증 계약을 그대로 유지한다. 사용자 승인 범위는 Frontend 최소 구현, L3-B 설계 병행, L3-C 보류이며 실제 공급/외부 호출/운영 변경은 별도 승인이다. 초기 4 Cycle/24회 선예약 소진, 마지막 사용자 보고 52 Credits. DEMO는 물리 삭제 아닌 HIDDEN 예정(대상·복구·DML 승인 별도).

- **EXP-UI-02 (Level 2)**: 기존 ETC + 정확한 6개 저장 Explore URL만 인식. 원본 제목 trim/encodeURIComponent와 기존 root cat, KR, now 7-d, ko로 사용자 클릭 시 https://trends.google.com/explore?date=now%207-d&geo=KR&cat={cat}&hl=ko&q={encodedTitle} 연결. 새 브라우저 검색이며 원본 Topic 관측의 재현/원문/수치 검증이 아님. 제목 검색어 기준·현재 최근7일·기존 관측 주제와 별개 안내, 기존 관측 출처 URL/관련 검색 유지. raw Topic ID는 hash로 저장되어 복원 불가. 빈 제목, >255 UTF-16 단위, comma/+/double quote/control/leading minus token/ID 형태/인코딩 불가 제목은 신규 버튼 제외, 기존 검색 유지. Google 공식 https://support.google.com/trends/answer/17261722 및 https://support.google.com/trends/answer/4359550 경로/terms vs topics 참고; SearchApi https://www.searchapi.io/docs/google-trends 의 q/date/Topic ID 예시 참고. URL 조합은 제안된 탐색 경로이며 실제 브라우저 적용/리디렉션은 사용자 검증 필요. 서버 API 추가 호출·앱 자체 네트워크 fetch 없음.
- **EXP-UI-03 (L3-A)**: EXP-13 공식 명칭 검증 계약을 완화하지 않는다. 12/3 실제 API의 일반 용어 7개(Semiconductor/Artificial intelligence/Jacket/Coat/Shoes/Perfume/Cosmetics)에만 정확한 원문 제목 + 위 Explore URL/cat + 단일 기존 root/child 조합 일치 시 자체 한국어 일반어 참고 표현을 별도 표시. 원문 title을 그대로 보이고 '한국어 참고:' 표시, 공식 개체명·검증된 Wikidata 한국어 label이라고 주장하지 않음. Samsung Electronics/100 Days of Deception 등 고유명사 및 미등록/애매/복합 분류 원문 유지. 검색·링크·썸네일·DB·정규화·중복 판정은 원문 사용. 외부 번역 API/AI/저장/범용 자동 번역 없음. 사전 추가는 명시적으로 검토 후.
- **L3-B (설계 제안, 구현/운영 미승인)**: 기존 Level1 검색 fallback 보존. 우선 사람이 검토한 실제 직접 참고 기사 최대1건/Explore trend를 별도 batch로 검토하는 방안과 신규 query 기반 자동 뉴스 수집 비교. 기존 Trending Now news_token은 Explore에 없으므로 재사용 불가; 별도 원천·권리 근거/관련성 검증 없이 자동 노출 금지. 기존 trend_related_articles 스키마 최대2/URL key/순서/UTC 시각 및 URL allowlist/기존 기사 API를 우선 재사용 검토. 기존 title NULL·공개 직접 HTTPS 링크·발행사·발행시각만, 기사 48h 및 부모 Explore 48h 이내, 현재 source 관측시각과 기사 collected_at의 의미를 혼동하지 말 것(기존 exact equality는 legacy 계약); source identity/현재 observation binding 및 독립 재검증, refresh 시 기존 링크 무효화/재검토, 권리/만료/rollback/최소 권한·증거/실패시 fallback을 별도 확정해야 함. 직접 기사 자체가 검색 상승 원인이라는 표시 금지. 초기 MVP는 자동 수집·본문·이미지·기사 제목 저장·AI 요약·기존 기사 gate 확대·backfill·공급 예산 변경 없음. 현재 PR은 직접 기사 기능을 구현하지 않음. L3-C는 카테고리 fallback과 기존 IGDB/Godot 표시 유지.

## 2026-12-03 사용자 승인 — EXP-R14/R15 (Level 2 및 구현)

R13 및 R16 보류. R11 Pilot 1 6회 요청 중 5회 정상/FOOD child 응답 검증 실패; 세부 cat 운영 전환 미승인. 기존 EXP-R01/04/06 및 R10 중 아래의 선별·FOOD 명칭/근거 범위만 구체화한다.

- **EXP-R14**: FOOD의 유일한 exact P646/P2671 역검색 이후 같은 QID 상세 요청에만 `sitelinks`와 `sitefilter=kowiki|enwiki` 추가. 기존 exact label/alias 우선, 실패 시 같은 개체의 올바른 ko/en Wikipedia site와 NFC/casefold/공백 정규화한 정확 title만 보조 이름 근거; malformed/불일치/미확인 제외, 외부 ID·유일성·분류 gate 유지. 보조 근거를 proof digest에 반영. 요청 수 후보당 최대2/역할당 최대16 유지. 백김치 Q1073156의 직접 P279 kimchi Q141898 근거에 한해 FOOD/기타 mapping 보강(직접 P279만, class 자체·P31-only·qualified·미등록/충돌 근거 차단), 기존 한식 예외 보존. 이름 추측/유사도/추가 그래프·HTTP 없음. 김치부침개 jeon 등 추가 class 미확정. https://www.wikidata.org/wiki/Q1073156 /Q141898, https://www.mediawiki.org/wiki/API:Presenting_Wikidata_knowledge.
- **EXP-R15 A안**: 기존 Rising 우선, Top 보충, 후보당 실제 provider position/score 불변. 동일 그룹에서 명시적 개별 게임/작품/전문 기업·포털 유형 우선, 나머지 기존 제안 다음, 알려진 일반 개념·품목/제목=유형 마지막. 공통 순수 heuristic을 evidence_order 및 select_for_review 회원 선택에 적용하되 반환 순서는 기존 Rising→Top 및 원래 position으로 유지. 이미 적격인 일반 주제 fallback 허용, heuristic은 구체성 증명·인기순위가 아님. 기존 8 attempts/Rising6/eligible5/IGDB5, 동일 ID·제목·entity 충돌 차단 및 Writer fresh preview 교집합 재검증 유지. Top-first 교차 그룹 정책 미채택. DTO/envelope/projection/DB/TTL/권한·Journal 변경 없음.
- 실제 공급량 및 사용자 정보 가치 향상은 미검증. 기존 4 Cycle/24 선예약 소진, Pilot1 별도 6/6 시도 소진, 운영 승인·Timer 중지 유지. 이 승인은 제품 코드/합성 테스트/CI 및 기능 브랜치 반영에 한정; 신규 외부 공급 호출/운영 DB·예산·배포·dev merge 금지.

## 2026-12-06 사용자 승인 — EXP-R18/R19 통합 Final Design Review

R18-A 승인(PR #151 통합) 유지. R18-B는 기존 공급원 내 안전한 Wikidata 대체 binding 미확보로 구현 없이 종료; R18-C는 실제 GAME 공급 부족 및 Explore 종료 확인 후에만 별도 승인으로 검토(FR-R18-A01/A04 필수 해결). R17 진단 및 B-3 판단은 별도 운영 승인. 신규 공급원/범용 Collector/Coordinator/병렬 공급/Cache·Batch/AI 분석/대규모 Schema·API 변경 제외.

- **F01~F05:** SearchApi 중심, R15 동일 그룹 내 구체 후보 우선·Rising 우선·일반 fallback·Wikidata 독립 검증 및 기존 요청 상한 유지. IGDB 독립 Visits는 별도 신호 및 조건부 운영, Godot 특정 릴리스 보존. 관측 신호·대상·콘텐츠 맥락·유행 원인 분리.
- **F06/F08 — R19 최소 Frontend (구현 승인):** 기존 getExploreKoreanGloss의 정확한 원문 제목/ETC+6 cat URL/단일 root·child 일치 7개 조합만 일반 검색 관심 주제 안내(이 관측만으로 구체 인기 대상 미확인) 추가; 미등록/불일치/복합/기타 출처 추론 금지. 기존 원문·한국어 참고·관측 요약·검색어·링크·이미지·기사 gate 보존. TrendCard last_collected_at 표현은 '최근 수집'(Local Time/invalid fallback 유지). LatestTrendScreen index+1 번호는 '목록 n'으로 명확화, 맞춤 목록 순번 미표시 유지; 이전 화면 확정안의 #n/최근 업데이트 문구만 이 승인으로 대체하며 정렬/페이지/필터/번호 계산 계약 불변. API/DB/공급/권한/새 의존성 변경 없음.
- **F07:** L3-B 적격 실제 직접 콘텐츠 확보 전 구현 보류. 기존 비게시 평가 적격0; 단순 키워드·일반 주제와 개별 제품 기사 연결 금지. 대상·분야·시각·권리·독립 재검증·source/observation binding·refresh·48h·최소권한 확정 전 저장/노출 금지. 기존 legacy 기사 gate 및 검색 fallback 유지.
- **F09/F10:** Q1 일반 / Q2 구체 대상 / Q3 구체 대상+검증된 맥락 정성 평가(신규 필드 아님, Q4 인과 설명 제외). 과거 WSL Explore 신규9 중 Q1 7/Q2 2(22.2%)는 기준선, 현재 데이터 아님. 시연 시점 실제 유효·고유 비DEMO 데이터 6개 분야 각1(6), 권장 각2(12); Explore Q2+ 권장50%, Q3 권장1건(필수 아님). Explore 비율에 IGDB/Godot/DEMO 혼합 금지, 전체 분야 충족은 별도 합산. 기존30 목표 미달 기록 보존. 기존 Level2/L3-A Acceptance 반복 구현 불필요, 최종 APK/Android에서 대상·신호·구체성·출처/링크·시각/순번·fallback·이미지·긴 문구·빈 상태·전체/맞춤 및 핵심 인증/관심사 흐름·API 일치·DEMO 구분·만료/HIDDEN 비노출 확인. N/A와 실패 구분, 실제 품질 미달 별도 보고.
- **F11/F12:** 기존 권리/예산/48h TTL 및 공급원별 정책/독립 Writer/Journal/HOLD/GRANT/승인 경계 유지. 공급 부족을 허위 데이터·검증 완화로 보충하지 않는다. 2차 시연 완료 중심 Feature Freeze, 신규 기능 확장 제외. 이번 승인 범위는 설계·최소 Frontend/회귀 테스트·기능 브랜치 PR; 실제 외부 검사/공급·DML·배포·dev merge 별도 승인. R19 안내 자체를 실제 데이터 구체성 개선 완료로 판정하지 않는다.

## 2026-12-03 사용자 승인 — Lightsail 후속 공급 보호 계약 (EXP-BUD-01)

기존 WSL 초기 4 Cycle/24회 선예약 종료 및 Journal 10 COMMITTED 보존. 사용자 실측 잔여46, 최종 시연 Lightsail, 날짜 미확정. 신규 후속 A/B 2 Cycle 최대12회만 코드/합성 시험 승인. 실제 공급·DB·권한·Timer·배포·merge 미승인. R13/R16/R11 운영 전환 및 L3-B 직접 링크 구현 보류.

- 기존 `SEARCHAPI_KR_EXPLORE_TOPICS_V1` profile schema/digest/상한4 유지. 새 `SEARCHAPI_KR_EXPLORE_FOLLOWUP_V1`은 Explore 전용 Lightsail profile의 명시적 `followup_budget` 필수: budget_id, start_ordinal=4, max_ordinal=6, requests_per_cycle=6, WSL terminal evidence ref 및 not_before(최소1796305148, 12/3 22:39:08 KST). 동일 target, 현지 Journal device/inode/id, 권리·기간·역할 승인 필수. 기존 만료 상한 12/15 23:59 KST 유지. WSL 상태/DB/Journal 복사 금지.
- Lightsail의 기존 legacy state/Journal 유지, Explore state가 없는 경우에만 명시적 `initialize-followup` 및 보호된 일회성 issuance marker(승인 digest/target/anchor/budget) 선영속화 후 v2 state 생성. marker/기존 state/활성 slot/미확정 Journal/기존 Explore batch 충돌 차단; 중간 실패/누락 자동 복구·재발급 금지. 초기 논리 ordinal4는 WSL 소비 baseline이지 신규 승인 소진 아님. 실행 전 양 호스트 중지/WSL 철회, 현지 DB/grant/Journal/정확한 배포본·계정 잔여와 증거 확인 별도 운영 승인.
- Scheduler 공통 cap과 Slot 검증(5=A, 6=B), 요청 전 슬롯별 exclusive reservation marker 및 ordinal/pending 영속화, marker/state 역행·누락 불일치 시 HOLD(빈 결과도 재발급 금지), 실패/빈 결과/429 포함 6회 소비, 누적 예약36, 7차 차단. legacy cooldown 및 WSL floor 중 늦은 값, 12h 간격/48h TTL/기존 Writer 재검증/Journal/DB/API 유지. `check`는 공급 없는 실행 전 검사(실제 systemd/Helper 연결 별도). 보호 lock/marker는 호스트 단위, 신뢰 관리자에 의한 전체 파일 롤백 및 전역 분산 atomic 보장 아님. 기존 state 초기화/예산 환급/양 호스트 동시 공급 금지.

## EXP-R20 — 독립 검색 관심도 공급 개정 (2026-12-06 사용자 승인)

R17-05/06 모두 Collector REVERSE_LOOKUP 첫 HTTP에서 WIKIDATA_MAXLAG/HOLD_NO_SUPPLY(exit 2), Writer·SearchApi·Slot6·DML 미실행. 동일 probe 반복 중단. 2026-12-06 Lightsail READ_ONLY_INVENTORY 08:24:25 UTC: 저장/노출 3, GAME 2/IT_DIGITAL 1, Explore 0, 나머지 4 Root 0. 조회 가능과 최신·적격 구분. R18-B 기존 Explore binding 대체 미확보 사실 유지. R20은 다른 관측 계약이며 기존 Explore 검증을 완화하지 않는다.

- R20-D01~D08: 기존 Hybrid/Contextual V1/Wikidata/Explore 결과와 권한 보존. 신규 버전/Scope의 KR 활성 Trending Now 검색어 문맥 분류. 미등록 토큰 자체는 탈락 이유 아님; 명시 유형, 복수 이름/모델 토큰 및 검색 목적, 공급원 힌트 일치, 위험 문맥·중의성·충돌·근거 부족 분리. 무근거 순수 고유명사 및 임의 기타 배정 금지. FOOD/FASHION/BEAUTY/ENTERTAINMENT/IT_DIGITAL, 실제 활성 Category Master 확인 필수. 실제 개체/출시/인기도 원인으로 과장 금지.
- R20-D09~D15: 신규 Scope 한정 Root당 최대 1/전체 5, Collector 1 + 독립 Writer 1 Trending HTTP, Writer preview 교집합만. 후보별 독립 Transaction/Journal; 정상 개별 불일치 제외, 전역 응답/승인/권한/Commit Unknown 등 무결성 오류 중단. 부분 성공 포함 재실행·환급 금지. 비게시 1회(최대2) + 실제 최대5 cycle(최대10), 신규 최대12 요청 예산 보호 설계 승인(실제 실행 미승인), 기존 Slot6 6회 별도 보존, 마지막 Dashboard 45 재확인 필요. 6h 최소 간격, 자동 재시도/병렬/무제한 fallback 금지. 기존 TTL(Interest 24h/Explore 48h/IGDB 공급원 정책)/10분 preview 유지.
- 구체적 검색 문맥 우선, 일반 적격 fallback 허용, 근거 없이 인기 순위 생성 금지. 기존 searchapi-interest identity/INSERT-only 유지. 교차 공급원 중복과 HIDDEN/만료/충돌 보호, FR-R18-A01/A04 실제 격리 MariaDB 검증 필수. Explore 종료 및 양 State/예약/Journal/승인/Cooldown/WSL 철회 확인 전 Profile/GRANT 전환 금지. IGDB 조건부 순차 재사용; Godot 보존, 신규 GitHub 저장소 확장 보류. R18/R19 Feature Freeze의 신규 Scope/Batch/예산 보호 범위만 개정, 신규 AI/DB schema/API/범용 수집기/큐/캐시/공급원 확장 제외.
- R20-04-A1 직접 문맥 순수 분류; A2 keywords 파싱/관계/충돌 비게시; A3 근거 수준/선택 통합. K1/K2 구현 및 비교 평가, K2 운영 반영은 실제 표본 검증 후, K3 keywords만으로 신규 적격 승격은 별도 승인 전 금지. 동일 SearchApi 관측의 keywords는 독립 개체 근거 아님. 누락/비정상 optional keywords로 기존 정상 직접 문맥 차단 금지, 명백한 연결 충돌은 후보 HOLD. 기존 요청 상한 유지. R20-EVIDENCE 별도 채팅/작업 트랙: 기존 Resolver 계약 재사용, 순수 고유명사/개체 동일성은 승인된 독립 근거 확보 후에만 게시; TMDB/KOBIS 이용조건 HOLD, CJ ENM 제외, 신규 Source Preflight/권리/예산 별도. 본체 선행 차단 조건 아님.
- R20-04-B~F 다섯 Root 연결/Batch/별도 예약/안전 전환/회귀 및 격리 DB. R20-05 별도 승인 실증. 6 Root 각1 권장2의 실제 유효·고유 비DEMO 목표, Explore Q2+ 평가 및 기존30 미달 이력/최종 APK acceptance 유지. 구현·기능 브랜치/테스트 승인; 외부 검사/실제 공급·DML·운영 변경/배포/GRANT/dev merge는 별도 승인. 기존 정책의 충돌 부분만 본 개정 우선.


## EXP-R20-R1 — 공급 가용성 및 적격성 개정 (2026-12-08 사용자 확정)

- R1-D01: 실제 ordinal 1 Probe EMPTY(149 raw/0 eligible, 1 HTTP/2 reserved, Dashboard 44) 기록을 보존한다. 기존 R20-D09~D15의 첫 Probe 1회 고정 및 확정 EMPTY/NO_MATCH/RATE_LIMITED 이후 영구 HOLD만 개정한다. 기존 6 cycles/12 reservations, 6h 및 Retry-After 중 늦은 시간, 각 새 ordinal 별 별도 명시 승인, no-refund/no-replay/자동 재시도 금지, 기존 Slot6/시연예비12 보존. 첫 성공 Probe 전에는 다음 ordinal도 probe, 성공 후 supply. 따라서 첫 EMPTY 뒤 ordinal2 probe 성공 시 최대4 supply cycle. 새 예산 발급/원장 초기화 금지.
- R1-D02: append-only 기존 marker/anchor/issue/seal/staged approval/transition/Journal 지문 보존. 기존 확정 EMPTY 또는 RATE_LIMITED finish는 새 reader에서 IDLE 및 probe_complete=false로 해석할 수 있다. 명시 HOLD/미확정 pending/부분 결과·권한·무결성 오류는 기존 보호 유지. 모든 후보가 정상 독립 검증에서 NOT_CONFIRMED일 때 새 NO_MATCH 확정 finish, 다른 오류를 NO_MATCH로 변환 금지. 공급 완료 후에는 기존 probe_complete 유지. 기존 ordinal 재실행/예약 환급 금지. 신규 marker를 구버전 런타임에서 실행하지 않으며 실제 호환/전환은 별도 운영 승인.
- R1-D03: 기존 보호 초기 probe profile digest를 모든 후속 probe에 유지하고, 관리자 gate는 원장 기반 next_mode 및 실제 ordinal에 실행 승인을 결합한다. role slot의 ordinal1=probe 전용 가정 제거(ordinal1 supply 금지는 유지), role-local profile/operation/PID/UID/GID/lock/manifest 검증 유지. 독립 Writer 1회, Collector 1회, 후보 없음 Writer 생략, DML/Journal 계약 유지. 실제 공급 전 성공 Probe 필수.
- R1-D04: K1 안전한 NFC/대소문자/공백 정규화 exact Catalog 일치(동일 분류·유일 의미, 서로 다른 pair 충돌은 제외), 검증된 유형 표기 변형만 허용, 등록되지 않은 category tag와 명시 범위 외 및 복합 태그, 직접 분류 reason/method/Root 집계를 분리. 범위/활성/TTL/30 승인 pair/독립 검증/권리/게시 근거 보호 유지. 원본 검색어·keywords·토큰 외부 전송 금지. 직접 적격 후보의 명백한 연결 충돌 veto를 K1에도 적용하고 K2 비교 유지, optional keyword 누락 자체는 기존 정상 후보의 탈락 사유 아님. K3 또는 Root/기타 추정 승격 금지. 신규 provider/resolver/권리 변경 미승인, EVIDENCE E04 HOLD 유지.
- R1-D05: 사용자 확정 범위는 FROZEN 개정, 구현 및 격리·CI 회귀 검증, 기능 브랜치 반영에 한정. 기존 OPS-05~07 반복 대신 변경된 runtime/ledger 호환성 집중. 실제 dev merge/운영 배포/새 실행 승인/ordinal2 요청/DML은 별도 승인. 실제 최초 보고 suffix 일부 미제공 및 14 pending 후보 원문 미확보, 공급량 개선은 다음 승인된 probe에서 관측. 이전 EXP-R20과 충돌하는 위 항목만 본 개정 우선.
