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
