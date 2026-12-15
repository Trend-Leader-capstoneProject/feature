# Trend Leader — 통합 리소스 정리 인수인계

> 문서 버전: v1.0 | 2026-12-15 KST | CL-D01~CL-D08 사용자 승인 확정
> 제품 상태: Feature Freeze / 졸업작품 보고서 제출 완료(사용자 보고) / 운영 서비스 종료
> 현재 단계: Phase 2 READY — LOCAL-01 읽기 전용 인벤토리 조사
> 배포·공급 재실행 권한 없음. 이 문서는 상태 인덱스이며 삭제·권한 변경·GitHub 쓰기의 포괄 승인이 아니다.

## 0. 재개 정보 및 문서 메타데이터

```yaml
document_version: "1.0"
last_updated_kst: "2026-12-15"
lifecycle: PROJECT_CLOSURE
product_state: FEATURE_FROZEN
current_phase: PHASE_02
phase_01_status: COMPLETED
phase_02_status: READY
next_action: LOCAL-01
next_action_mode: READ_ONLY
remote_baseline: c160677e5c7d6f65e5f7033b8e3479ce3e79425a
open_pull_requests_at_review: 0
remote_document_status: BRANCH_PR_SUBMISSION
```

위 블록은 사람이 읽는 상태 요약이며 자동 실행 설정이 아니다. `PROJECT_CLOSURE`는 작업 생명주기 표기이며 기존 AI-Led Delivery 협업 권한을 변경하는 별도의 승인으로 해석하지 않는다.

- 저장소: [Trend-Leader-capstoneProject/feature](https://github.com/Trend-Leader-capstoneProject/feature)
- 원격 기준점: 2026-12-15 설계 검토 시 `dev` HEAD `c160677e5c7d6f65e5f7033b8e3479ce3e79425a`, PR #155 README 최신화 merge, 열린 PR 0개. 이 값은 당시 조회 결과이며 재개 시 최신 상태를 확인한다.
- 기존 Current Work 최신 개발 항목: 2026-12-10 FINAL-DATA-06. 기존 문서 상단과 과거 공급 계획은 종료 전 시점의 기록이다.
- v1.0 최초 생성 범위: 다운로드용 MD만 생성. 이후 12/15 사용자의 원격 반영 승인에 따라 문서 브랜치 `docs/project-closure-handoff` 및 dev 대상 PR에 제출하는 범위로 갱신한다. dev/main 직접 변경·PR Merge·로컬 삭제·운영 접근은 별도 승인 전 금지.
- 다음 작업: LOCAL-01. Windows/WSL/Docker/Git의 대상 및 상태를 읽기 전용으로 식별. 삭제 명령은 아직 실행하지 않는다.

## 1. 목적 및 적용 범위

개발 종료 이후 프로젝트 자산의 보존, 불필요한 리소스·자격증명 회수, 잔여 위험 및 비용 확인, 채팅 간 인수인계의 연속성을 단일 문서로 관리한다. Phase별 상세 증거는 참조하고 동일한 기록을 여러 곳에서 독립적으로 갱신하지 않는다.

비목표: 신규 제품 기능, 인프라 재구축, 공급 재실행, 모든 과거 기록 재작성, Secret 원문 보관, 서버 전체 백업, 회고 본문 작성. 제품 재개나 정책 변경은 별도 결정이다.

### 1.1 기준 문서 및 저장 위치

| 문서 | 책임 | 위치/현재 상태 |
|---|---|---|
| Trend_Leader_AI_Development_Guidelines.md | 공통 승인·검증·보안·협업 규칙 | 기존 `docs/prompt/` 및 프로젝트 소스 |
| Trend_Leader_GitHub_Write_Safety_Policy.md | 원격 쓰기 안전 기준 | 기존 `docs/prompt/` 및 프로젝트 소스 |
| [Trend_Leader_Current_Work.md](https://github.com/Trend-Leader-capstoneProject/feature/blob/dev/docs/prompt/Trend_Leader_Current_Work.md) | 개발 종료 상태 및 종료 문서 진입점 | 기존 원격 문서, 이번 PR에서 종료 진입점 최소 추가 |
| Trend_Leader_Resource_Cleanup_Handoff.md | 종료 작업의 단일 상태 인덱스 | `docs/prompt/Trend_Leader_Resource_Cleanup_Handoff.md` |
| Trend_Leader_Lightsail_Shutdown_2026-12-14.md | INFRA-02 시점의 상세 증거 | [상세 증거](../operations/project-closure/Trend_Leader_Lightsail_Shutdown_2026-12-14.md), 원본 보존 |
| Trend_Leader_Project_Retrospective.md | 회고 및 포트폴리오 근거 | Phase 5 예정, `docs/operations/project-closure/` 제안 |

기존 `docs/operations/trend-publication/`은 변경하지 않는다. 이번 문서 PR은 종료 상세 증거와 인수인계 문서를 함께 보존한다. 회고 파일은 Phase 5 예정이며 아직 생성하지 않는다. PR 통합 전에는 dev의 진입점이 갱신된 것으로 간주하지 않는다. 기존 기록을 최신 상태로 덮어쓰지 않고 시점 차이를 명시한다.

## 2. 확정 결정 및 불변조건

### 2.1 사용자 승인 결정 (2026-12-15)

| ID | 확정 내용 |
|---|---|
| CL-D01 | 종료 전용 통합 인수인계 문서 분리; Current Work는 종료 문서 진입점으로 최소 갱신 |
| CL-D02 | 상세 증거 분리; 12/14 Lightsail Shutdown MD는 역사적 증거로 그대로 보존 |
| CL-D03 | Phase 1~5 로드맵 적용; 삭제 전 필요한 자료 확보, Phase 4는 최종 통합 보존 |
| CL-D04 | 작업 상태, 리소스 처리 결과, 증거 유형 분리; 보존 방침과 실제 결과도 구분 |
| CL-D05 | 기존 승인·보안·데이터 무결성·검증 기준 유지 |
| CL-D06 | 완료 Phase와 잔여 FOLLOW 과제 분리 |
| CL-D07 | 서비스 전체 생명주기 관리 경험을 최종 회고에 포함 |
| CL-D08 | 최상단 현재 Phase/Next Action을 기준으로 재개, 완료 증거 중복 생성 금지 |

별도 승인: 12/14 Lightsail 내부 운영 원본을 신규 전체 스냅샷/DB 덤프 없이 인스턴스 삭제로 폐기하는 방침 승인 및 실행 완료. 이 승인은 Windows·WSL·다른 서버·원격 저장소 삭제로 확장되지 않는다. 12/15 최초 문서 생성 승인에서는 원격 반영이 제외되었으나, 이후 사용자 요청으로 종료 문서의 브랜치/PR 반영을 승인하였다. 통합 브랜치 직접 변경 및 최종 Merge는 승인 범위에 포함하지 않는다.

### 2.2 불변조건

| ID | 규칙 |
|---|---|
| CL-INV-01 | Feature Freeze와 개발 종료 결정 유지 |
| CL-INV-02 | 기존 서버 재구축, 공급 재실행, 추가 외부 공급 요청 및 재배포 금지. 과거 승인·예산·Journal을 현재 실행 권한으로 사용 금지 |
| CL-INV-03 | Secret, 토큰, 개인키, 비밀번호·해시, JWT, 실제 개인정보·민감 원본을 문서/로그/GitHub에 남기지 않음 |
| CL-INV-04 | 다른 프로젝트, 공유 Docker/WSL/개발 도구 및 공용 계정에 대한 영향 방지 |
| CL-INV-05 | 보존 대상 존재·열람·필요시 해시 및 복구 가능성 검증 전 영구 삭제 금지 |
| CL-INV-06 | 실제 검증, 사용자 보고, 추론, 미확인을 구분하고 시점 명시 |
| CL-INV-07 | 외부 데이터 이용 기간·권리·귀속 조건 준수; TTL 숨김을 물리 삭제로 간주하지 않음 |
| CL-INV-08 | Git History, 팀원 변경, 로컬 전용 작업, 개발·검증 증거 보존 |
| CL-INV-09 | 가이드라인 2.4.1 Level 2/3 및 GitHub Write Safety Policy 준수; 영구 삭제/권한 변경/통합 승인 별도 |
| CL-INV-10 | 완료된 작업 반복 금지; 현재 작업 안전에 필요한 최소 재확인만 수행 |

기존 기능별 확정안과 상세 가이드라인이 충돌하면 더 구체적인 확정안을 우선하며 충돌을 먼저 보고한다. 실제 상태와 목표 상태는 구분한다. 기존 운영 허용 기한(재평가 종료 또는 2026-12-15 23:59 KST 중 이른 시점)은 종료 후 실행 허가가 아니다. 12/10 최종 수동 반입의 전체 24건은 미확정이며 재반입 금지; 종료 문서에서 이를 성공 실적으로 승격하지 않는다.

## 3. 전체 종료 로드맵

| Phase | 작업 | 상태 | 완료 기준 / 다음 행동 |
|---|---|---|---|
| 1 | 클라우드 인프라 | COMPLETED | 12/14~15 운영 종료, 확인된 리소스 회수, 현시점 비용 확인; FOLLOW 잔여 |
| 2 | 로컬 개발 환경 | READY | LOCAL-01부터; 대상 식별, 보존 선행, 승인 범위만 삭제 및 최종 검증 |
| 3 | GitHub 및 개발 문서 | PENDING | 종료 문서/README 정합성, 브랜치·권한·아카이브 정책 결정 및 검증 |
| 4 | 프로젝트 아카이빙 | PENDING | APK·제출본·설계·증거 통합 및 열람/무결성/권리 검증 |
| 5 | 회고 및 포트폴리오 | PENDING | 실제 성과·한계 및 전체 생명주기 경험을 근거와 함께 정리 |

Phase 1 완료는 모든 비용의 월말 확정 또는 모든 로컬 복사본의 삭제를 의미하지 않는다. Phase 4까지 보존 작업을 미루지 않는다. Phase 2~5의 세부 대상·삭제 범위는 실제 인벤토리 확인 후 확정한다.

## 4. 리소스 인벤토리 및 상태 모델

### 4.1 상태 정의

- 작업 상태: `PENDING`(시작 전), `READY`(시작 가능), `IN_PROGRESS`(진행 중), `BLOCKED`(선행 조건/권한/증거 부족), `COMPLETED`(범위별 완료 기준 충족), `NOT_REQUIRED`(확인 결과 조치 불필요).
- 리소스 처리 결과: `RETAINED`(의도적 유지), `STOPPED`(중지), `DISABLED`(기능 차단), `REVOKED`(폐기된 자격증명), `DELETED`(삭제), `NOT_PRESENT`(확인 범위에 없음), `UNVERIFIED`(미확인).
- 증거 유형: `CONSOLE_EVIDENCE`(사용자 화면), `USER_EXECUTION`(사용자 명령 출력), `USER_CONFIRMED`(사용자 확인 보고), `REMOTE_READ`(AI 원격 조회), `INFERRED`(근거 기반 추론), `UNVERIFIED`(증거 없음).

처리 방침은 결과가 아니다. 예를 들어 Keystore 보존 방침에 동의했더라도 실제 존재/복구 가능성은 확인 전까지 UNVERIFIED이다. NOT_PRESENT는 해당 조회 범위에 한정한다. 완료 작업에 후속 과제가 있어도 당시 완료 증거를 소급 변경하지 않는다. 단 새로운 증거로 완료 기준 자체가 충족되지 않았음이 드러나면 정정한다.

### 4.2 클라우드 리소스 (최종 관측 2026-12-14~15 KST)

| ID | 리소스 | 방침 | 결과 | 증거 유형 | 잔여/비고 |
|---|---|---|---|---|---|
| RES-01 | Lightsail `trend-leader-prod` (서울) | 폐기 | DELETED | CONSOLE_EVIDENCE | 인스턴스 없음 화면 |
| RES-02 | `trend-leader-prod-ip` | 반환 | DELETED | USER_CONFIRMED | 최종 목록 별도 화면 미제공 |
| RES-03 | Lightsail Docker 14개/Volume 6개 및 내부 DB 3개 | 폐기 | DELETED | INFERRED | 인스턴스 내 저장소로 함께 폐기 판단; 외부 복사본 제외 |
| RES-04 | 자동/수동 스냅샷 | 생성 안 함 | NOT_PRESENT | USER_CONFIRMED | 자동 비활성, 수동 없음 |
| RES-05 | 관리형 컨테이너/DB, 버킷·추가 디스크, LB/CDN | 없음 확인 | NOT_PRESENT | CONSOLE_EVIDENCE | 조사 당시 화면 범위 |
| RES-06 | Lightsail DNS Zone | 없음 확인 | NOT_PRESENT | CONSOLE_EVIDENCE | 표시된 목록 범위; 도메인 등록 목록은 조회 제한 |
| RES-07 | AWS 등록 도메인 목록 | 미사용 여부 확인 | UNVERIFIED | CONSOLE_EVIDENCE | Free Tier ListDomainsCommand AccessDenied; 실제 사용 도메인은 DuckDNS |
| RES-08 | DuckDNS 시연용 서브도메인(폐기 주소 비공개) | 연결 해제 및 폐기 | DELETED | USER_CONFIRMED | A/AAAA 제거는 USER_EXECUTION, 서브도메인 삭제는 사용자 보고 |
| RES-09 | Lightsail Tailscale 장치 | 폐기 | DELETED | CONSOLE_EVIDENCE | 기존 서버 장치 제거; Windows 개인 장치 유지 |
| RES-10 | Lightsail 서울 기본 SSH Key | 폐기 | DELETED | CONSOLE_EVIDENCE | 기본 키 0개 |
| RES-11 | IAM `trendleader-operator` | 폐기 | DELETED | CONSOLE_EVIDENCE | IAM 사용자 0, Access Key 없음 사용자 확인 |
| RES-12 | IAM `trendleader-operators` | 폐기 | DELETED | CONSOLE_EVIDENCE | IAM 그룹 0 |
| RES-13 | IAM `TrendLeaderLightsailOperatorPolicy` | 폐기 | DELETED | USER_CONFIRMED | 전용 정책 삭제 보고; 잔여 정책 1개/Role 3개 용도 미검증 |
| RES-14 | AWS Root 계정/MFA | 유지 | RETAINED | USER_CONFIRMED | MFA 활성, Root Access Key 없음 |
| RES-15 | 잔여 AWS IAM Role/Policy | 변경하지 않음 | RETAINED | CONSOLE_EVIDENCE | 용도 미확인, 무조건 삭제하지 않음 |

### 4.3 외부 서비스 및 권한 (최종 관측 2026-12-14~15 KST)

| ID | 리소스 | 방침 | 결과 | 증거 유형 | 잔여/비고 |
|---|---|---|---|---|---|
| RES-16 | SearchApi Default Key | 유지 | RETAINED | USER_CONFIRMED | 여전히 유효; FOLLOW-02 |
| RES-17 | OpenAI `trend-leader-local-dev` | 폐기 | REVOKED | CONSOLE_EVIDENCE | 로컬 복사본은 별도 제거 |
| RES-18 | GitHub GHCR read/write Classic PAT 2개 | 폐기 | REVOKED | USER_CONFIRMED | 12/16 만료 예정 토큰 삭제; 삭제 후 목록 화면 |
| RES-19 | Fine-grained PAT | 없음 확인 | NOT_PRESENT | CONSOLE_EVIDENCE | Classic `use login`은 2025-12-25 만료, 삭제 여부 미확인/프로젝트 범위 외 |
| RES-20 | GitHub Actions Secrets | 없음 확인 | NOT_PRESENT | USER_CONFIRMED | Repository/Environment/Organization 확인 보고 범위 |
| RES-21 | `exhibition-release` Environment / `EXHIBITION_RELEASE_ENABLED=false` | 유지 | RETAINED | CONSOLE_EVIDENCE | dev/main 코드의 true 검사 REMOTE_READ |
| RES-22 | Exhibition API release Workflow | 차단 | DISABLED | CONSOLE_EVIDENCE | 수동 비활성화 표시; YAML 보존 |
| RES-23 | CI 및 Exhibition CD checks | 유지 | UNVERIFIED | REMOTE_READ | YAML 조회 및 유지 방침; 실제 활성 상태/기록 보존 검증 |
| RES-24 | Twitch `Trend Leader` Application | 폐기 | DELETED | CONSOLE_EVIDENCE | 등록 Application 0; 개별 기존 Access Token 무효화 미검증 |
| RES-25 | EAS preview `EXPO_PUBLIC_API_BASE_URL` | 폐기 | DELETED | USER_CONFIRMED | 이미 빌드된 APK에는 주소 잔존 |
| RES-26 | Expo Access Tokens | 없음 확인 | NOT_PRESENT | USER_CONFIRMED | 계정 토큰 확인 |
| RES-27 | Expo Project, Build History, Android Keystore, APK | 보존 | UNVERIFIED | UNVERIFIED | 실제 장기 보존/복구 및 APK 위치 FOLLOW-06 |
| RES-28 | Tailscale Auth Keys/API Access Tokens | 없음 확인 | NOT_PRESENT | CONSOLE_EVIDENCE | 두 목록 모두 없음 |
| RES-29 | DuckDNS 계정 공용 Token | 유지 | RETAINED | USER_CONFIRMED | 여전히 유효; FOLLOW-03 |
| RES-30 | GHCR 기존 이미지/Actions 기록 | 보존 | UNVERIFIED | UNVERIFIED | 배포 당시 증거 있음; 현재 보존·보존 기간 FOLLOW-09 |
| RES-31 | 기타 공급원(예: TMDB, 공공데이터 API) | 실제 발급 여부 조사 | UNVERIFIED | UNVERIFIED | 과거 탐색 이력은 실제 계정/키 발급 증거가 아님; FOLLOW-10 |

### 4.4 로컬 리소스 (미조사)

Windows 프로젝트 및 다운로드 경로, Git 브랜치/Worktree/로컬 전용 Commit, WSL 배포판과 보호 Runtime/승인/Journal, Docker 컨테이너·이미지·네트워크·Volume, `.env`/PEM/토큰, 외부 응답·DB·백업, APK·최종 제출물 및 임시 파일 모두 `UNVERIFIED`. 과거 경로/명령 기록은 식별 후보이며 현재 존재·삭제 여부로 간주하지 않는다. LOCAL-01에서 실제 인벤토리를 작성한다.

## 5. 보존 및 폐기 정책

| 분류 | 정책 | 사전 검증 |
|---|---|---|
| 소스/설계/스키마/마이그레이션 | 보존 | 원격·로컬 고유 변경 및 최신 버전 식별 |
| APK/서명 자산/제출본/발표 자료 | 보존 | 실제 파일 위치·열람·해시, 서명 키는 보호된 보관 방식 |
| CI/CD/운영 검증 기록 | 비민감 증거만 보존 | 테스트 범위·날짜·SHA·출처 구분, 원본 로그 비밀정보 검토 |
| 외부 데이터 분석 | 허용된 비민감 집계만 보존 | 권리·기간·출처·재식별 가능성 검토 |
| 시연용 회원/프로필/DB/외부 콘텐츠 | 승인 범위 폐기 | 저장 위치·복사본·백업·cache 식별; 원본을 보존 근거로 복제하지 않음 |
| 운영 승인·롤백·Runtime | 불필요 실행본 폐기 | 필요한 비민감 증거 선별; 과거 승인은 실행 권한 없음 |
| 자격증명 | 전용 권한 폐기, 공용 권한은 기존 결정 유지 | 사용처 확인; 로컬 복사본만 제거하는 것과 원격 revoke 구분 |
| 빌드/패키지 캐시, 임시 환경 | 재생성 가능 및 전용 범위만 폐기 | 공유 사용 여부 및 재현 필요성 확인 |

IGDB 저장은 기존 운영 계약상의 최대 30일 및 더 이른 평가/이용 종료 또는 더 엄격한 조건을 따른다. SearchApi TTL 숨김은 물리 삭제가 아니다. 수동 시연 콘텐츠는 자동 TTL이 없으므로 별도 복사본 확인이 필요하다. 신규 외부 콘텐츠의 포괄 재배포 허가는 확인되지 않았다. 실제 라이선스/계약은 관련 원문 기준으로 확인하며 이 문서는 새로운 권리를 부여하지 않는다.

금지: 전역 Docker prune, 무승인 `down -v`, WSL unregister, 미검증 `git clean/reset --hard`, 브랜치·파일 영구 삭제, Git History 재작성, 전체 홈 디렉터리/전체 자격증명 저장소 삭제. 대상 특정 및 별도 승인 전 실행하지 않는다. 비밀값을 출력하거나 채팅에 붙여넣지 않는다.

## 6. Phase 1 — 클라우드 인프라 종료 기록

기간: 2026-12-14~15 KST. 상태: COMPLETED (확인된 프로젝트 범위의 종료 및 현시점 비용 검증). 직접 SSH·콘솔 조작은 사용자가 수행했으며 AI는 제공 증거와 원격 문서를 대조했다.

| ID | 결과 | 상태 | 증거 |
|---|---|---|---|
| INFRA-01 | Lightsail/서버 인벤토리 조사, DNS 등록 조회 제한 기록 | COMPLETED | E01, E02 |
| INFRA-02 | 실행 컨테이너 8→0, 전체14 exited/Restart=no, 자동 공급·Caddy·API·DB 중지 | COMPLETED | E01 |
| INFRA-03 | 신규 전체 백업 없이 선별 증거 보존/서버 원본 폐기 승인 및 적용 | COMPLETED | E01, E02 |
| INFRA-04 | 인스턴스와 고정 IP 회수 | COMPLETED | E02 |
| INFRA-05 | DuckDNS 및 Tailscale 서버 장치 제거 | COMPLETED | E03 |
| INFRA-06 | 외부 자격증명 10개 정리 항목 처리(공용 유지 포함) | COMPLETED | E04, E05, E06, E07 |
| INFRA-07 | AWS 예상 청구액 및 외부 서비스 구독 확인 | COMPLETED | E08; 월말 확정 FOLLOW-01 |

### 6.1 핵심 운영 증거 (E01)

상세 원본: [Trend_Leader_Lightsail_Shutdown_2026-12-14.md](../operations/project-closure/Trend_Leader_Lightsail_Shutdown_2026-12-14.md) (12/14 INFRA-02 직후 작성, 승인 전 상태를 의도적으로 보존).

- 원본 SHA-256: `d005a9fc2d6e2f8cd557192929606ea1110fea137b3be873d37de19e6b631ebe` (문서 생성 시 실제 파일 바이트 계산).
- 종료 전 실행 중 8개(Caddy1/API3/Nginx1/DB3), 정상 종료 직후 ExitCode 0. MariaDB 3개 OOMKilled=false. 전체 14개는 기존 종료 컨테이너 6개를 포함하며 최종 Restart=no, exited. 삭제 직전 Volume 6개 유지 확인.
- 자동 공급 timer inactive/disabled, service 기존 failed(MainPID/ControlPID 0), DB socket inactive/disabled, DB proxy inactive(MainPID 0). 기존 failed 기록을 재실행하거나 초기화하지 않았다.
- Caddy 종료 뒤 TCP 80/443 및 UDP 443 리스너 없음; 최종 서버 리스너는 SSH/Ubuntu 기본 서비스/Tailscale만 관측. 수동 프로세스 전수조사/외부 접속 실측은 미수행.
- 제품 commit `0ee1cefae6b775a8181885296de5dca60d0f6b8e`, Auth/Reader 실제 ImageID 및 RepoDigest `sha256:24ddb0dc25bb8680df993ae06dd70e7c820485946b9aeec5d078e6b80825aeb7`. 호스트 ImageID는 manifest digest 관측값이며 config digest와 구분.
- [Release run 47068667961](https://github.com/Trend-Leader-capstoneProject/feature/actions/runs/47068667961), [CD 개발 기록](https://github.com/Trend-Leader-capstoneProject/feature/blob/dev/tools/exhibition_cd/README.md).
- Lightsail 해당 Journal `PRAGMA quick_check=ok`, attempts 2건/COMMITTED 2/STARTED·ROLLED_BACK·COMMIT_UNKNOWN 0. 전체 기간 공급 실적/저장 트렌드 수가 아니다. 원본 Journal 미복사.

### 6.2 후속 종료 증거 인덱스

| 증거 ID | 관측일 KST | 근거 및 범위 |
|---|---|---|
| E02 | 12/14 | 사용자 폐기 승인, 스냅샷 자동 비활성·수동 없음 보고, Lightsail 삭제 확인 및 인스턴스 없음 화면, 고정 IP 삭제 보고 |
| E03 | 12/14 | DuckDNS clear=true 응답 OK; A/AAAA 조회 DNS 이름 없음; 서브도메인 및 Static IP 삭제 보고; Tailscale Machines에서 서버 장치 제거 화면 |
| E04 | 12/14~15 | SearchApi 대시보드 no active plan/40 credits 및 Default Key 유지 결정; OpenAI 전용 Key Revoked 화면 및 Billing |
| E05 | 12/14~15 | 12/16 만료 예정 GHCR PAT 2개 삭제 보고, 삭제 후 Classic/Fine-grained 목록; Secrets 없음 보고, 환경변수 false 화면, Release 수동 비활성화 화면; dev/main YAML 조회 |
| E06 | 12/15 | Twitch Application 0, Lightsail 기본 SSH Key 0, IAM 사용자/그룹 0 및 전용 고객 정책 삭제 보고, Operator Access Key 없음·Root MFA 활성/Access Key 없음 보고 |
| E07 | 12/15 | Expo preview 환경변수 삭제·Access Tokens 없음 보고, Free plan 화면; Tailscale Auth Keys/API Access Tokens 없음 화면; DuckDNS Token 유지 보고 |
| E08 | 12/15 | AWS 11·12월 USD 0.00 보고 및 예상 총합계 USD 0.00 화면, Tailscale Personal Free 화면; 아래 비용표 |

E02~E08은 이 종료 채팅의 사용자 제공 화면/출력/보고를 정리한 것이다. 스크린샷 원본을 원격 저장소에 업로드하지 않았고 별도 파일 복제/해시 확보도 하지 않았다. 향후 증거가 필요하면 개인정보·계정 식별자·Secret을 제거한 사본만 선별 보존한다. 원본 파일이 실제로 아카이빙되었다고 단정하지 않는다.

### 6.3 비용 상태 (2026-12-15 확인 기준)

| 서비스 | 관측 결과 | 판단/한계 |
|---|---|---|
| AWS | 11월/12월 USD 0.00, 화면 결제 건수 0 | 11월 사용자 보고, 12월 예상액; 월말 확정은 FOLLOW-01. 계정 전체 미래 비용 0 보장 아님 |
| SearchApi | No active plan, 무료 Credits 40, 갱신일 없음 | 유료 해지 불필요, 공용 Key 유효 |
| OpenAI API | Pay as you go, USD 4.76, Auto-reload OFF, 2027-01-01 만료 예정 | 잔액 보존 방침, 추가 충전 불필요; 실제 향후 청구 보장 아님 |
| Expo/EAS | Free, $0/month | 구독 해지 불필요 |
| Tailscale | Personal plan Free | 구독 해지 불필요; 유료 Add-ons 및 청구서 별도 전수 검증은 하지 않음 |
| GitHub/GHCR | 기존 이미지·기록 보존 방침 | 계정 실제 Billing/저장량 미조회, 서비스 정책 및 보존 기간 재확인 필요 |
| Twitch/DuckDNS | 전용 App/서브도메인 삭제 | 계정 유지; 별도 청구 발생 증거 없음 |

비용 확인 범위는 당시 화면 및 사용자 보고에 한정한다. AWS의 등록 도메인 목록 조회 제한과 계정 전체 미사용 리소스 부재를 동일시하지 않는다. FOLLOW-01/09/11에서 잔여 불확실성을 관리한다.

## 7. Phase 2 — 로컬 개발 환경 정리

현재 상태: READY. 다음 작업 LOCAL-01, READ_ONLY. Windows PowerShell과 WSL Bash 명령을 혼용하지 않는다. 실제 경로·Docker context·WSL 배포판은 확인 후 사용한다.

| ID | 상태 | 작업 및 완료 기준 |
|---|---|---|
| LOCAL-01 | READY | Windows/WSL/Git/Docker 인벤토리, 정확한 대상·사용처·크기·보존 후보 식별. Secret 값 출력 없이 위치/이름만 확인 |
| LOCAL-02 | PENDING | 자동 공급 Timer/Service/Socket/Proxy, 수동 프로세스, Cron 및 Windows 예약 작업 확인. 실행 중이면 Writer/미확정 트랜잭션 여부 확인 후 범위별 중지 및 검증 |
| LOCAL-03 | PENDING | 미커밋/미추적 변경, 로컬 전용 Commit, Worktree, APK/제출본/검증 증거의 실제 위치·보존·열람 검증 |
| LOCAL-04 | PENDING | 프로젝트 PEM, `.env`, PAT, OpenAI/IGDB/기타 토큰 및 공용 SearchApi/DuckDNS 복사본 식별. 공유 계정/시스템 접근 정보는 유지 |
| LOCAL-05 | PENDING | MariaDB 및 Volume, 원본 공급 응답(149/176행 보관본 포함), 수동 데이터, 백업 및 캐시의 사용권/보존 대상 대조 후 승인 범위 폐기 |
| LOCAL-06 | PENDING | 프로젝트 전용 가상환경, 빌드 캐시, 임시 helper·rollback·Docker 리소스만 정리. 재현에 필요한 설정 보존 |
| LOCAL-07 | PENDING | 삭제 전후 목록 대조, 잔여 프로세스/자격증명/데이터·보존 파일 점검 및 증거 기록 |

### 7.1 LOCAL-01 재개 시 최소 조사 범위

| 환경 | 조사 대상 | 안전 경계 |
|---|---|---|
| Windows | 현재 작업 디렉터리, 프로젝트 경로, Downloads 및 별도 산출물 폴더, PEM/환경변수 위치, 예약 작업 | 파일명·존재 여부 중심, 값 및 개인 파일 내용 전수 출력 금지 |
| Git | branch/HEAD/status, worktree 목록, 로컬·원격 차이 및 미추적 파일 후보 | checkout/reset/clean/stash/drop/branch 삭제 금지; 사용자 변경 유지 |
| WSL | 배포판 목록 및 상태, 프로젝트 Runtime/Service/Timer/Journal/승인 경로 후보 | 기존 WSL 승인 철회 유지, 실행/공급 재시작 금지; 배포판 자체 삭제 금지 |
| Docker | context, 컨테이너·이미지·Volume·네트워크와 Compose 프로젝트 라벨 | 다른 프로젝트 식별, 전역 prune 금지; inspect 전체 출력에 Secret 포함 가능하므로 허용 필드만 |
| 산출물 | APK, 제출 PDF, 발표 자료, 증거 파일, 백업 후보 | 삭제 전 실제 열람 및 안전한 보존 위치 확인 |

우선 환경 인벤토리만 수집하고 실제 삭제 명령은 대상 목록 및 보존 검증 후 제안한다. WSL 기존 초기 4 cycle/24 선예약과 Journal10 등 역사적 증거를 실제 현 상태로 간주하지 않는다. 자동 공급 중지 및 폐기 과정에서 상태 초기화/공급 재호출/Writer 재실행은 금지한다.

Phase 2 완료 기준: 프로젝트 전용 종료 대상의 처리 결과가 식별되고, 보존 대상 확보 및 검증, 의도하지 않은 공용 리소스 변경 없음, 잔여 위험이 FOLLOW로 연결되어야 한다. 보존 자료의 최종 통합은 Phase 4에서 수행한다.

## 8. Phase 3 — GitHub 및 개발 문서 정리 (계획)

| ID | 상태 | 작업 및 완료 기준 |
|---|---|---|
| REPO-01 | PENDING | 최신 dev/main HEAD, 열린 PR, 원격·로컬 브랜치 및 Worktree 통합 상태 확인 |
| REPO-02 | IN_PROGRESS | 사용자 원격 반영 승인, 문서 브랜치/PR 제출 범위; 원격 결과·통합 여부 검증 후 완료 |
| REPO-03 | IN_PROGRESS | 이번 문서 PR에서 Current Work 최상단 종료 안내 및 상대 링크 최소 추가; 통합 확인 잔여 |
| REPO-04 | PENDING | README 운영 종료/기능 동결 표기 및 링크 정합성 확인 |
| REPO-05 | PENDING | GHCR/Release/Actions 검증 기록 보존 기간 및 필요 증거 확보; 프로젝트 전용 접근 권한 잔여 확인 |
| REPO-06 | PENDING | 브랜치 정리/저장소 Archive 여부 별도 결정, 최종 diff·PR·반영 상태 검증 |

현재 저장소 Archive, 브랜치 삭제, 파일 삭제, Force Push, 직접 dev/main 변경 및 Merge는 승인되지 않았다. GitHub 반영 승인 시 planning SHA → 최소 patch → 쓰기 직전 최신 SHA/context → 최종 diff 검증을 따른다. 종료 문서 진입점은 두 신규 파일과 동일한 문서 PR에서 원자적으로 갱신하며, dev 통합 여부는 실제 PR 상태로 확인한다. 이미 완료한 개발 검증은 반복하지 않으며 필요 시 현재 변경에 해당하는 검증만 수행한다.

## 9. Phase 4 — 프로젝트 아카이빙 (계획)

| ID | 상태 | 작업 및 완료 기준 |
|---|---|---|
| ARCHIVE-01 | PENDING | 최종 APK의 실제 파일, 빌드/제품 SHA 및 서명 자산 보존 상태 식별 |
| ARCHIVE-02 | PENDING | 최종 제출 보고서/PDF/발표 자료 원본 및 제출 버전 확인 |
| ARCHIVE-03 | PENDING | 설계·ERD·API 명세·아키텍처 및 코드 기준점 통합 |
| ARCHIVE-04 | PENDING | CI/CD/운영/분석 증거 선별, 민감정보 및 외부 데이터 권리 검토 |
| ARCHIVE-05 | PENDING | 아카이브 인덱스, 파일 열람/해시/버전 정합성 및 안전한 보관 경로 확인 |

APK는 시연 종료 산출물로만 보존한다. 기존 DuckDNS 주소가 다시 등록될 수 있으므로 해당 APK로 실제 로그인·회원가입·토큰 전송을 하지 않도록 안내한다. 팀원 공지 여부는 확인 필요. 새로운 APK 빌드나 운영 재개는 이 단계의 요구사항이 아니다. Keystore/개인키는 일반 공개 산출물과 분리한다.

## 10. Phase 5 — 프로젝트 회고 및 포트폴리오 (계획)

| ID | 상태 | 작업 및 완료 기준 |
|---|---|---|
| RETRO-01 | PENDING | 문제 정의, 요구사항/MVP, 설계 및 아키텍처의 의도·대안·트레이드오프 |
| RETRO-02 | PENDING | 구현·계약·테스트·실기기 검증, 트렌드 파이프라인의 독립 검증/Writer/Journal/HOLD |
| RETRO-03 | PENDING | AI-Led Delivery 협업의 성과, 판단 한계, 설계 소유권, 사용자/AI 실제 수행 구분 |
| RETRO-04 | PENDING | 서비스 전체 생명주기: 배포, 운영, 최소 권한, 비용 통제, 정상 종료, 데이터 보존/폐기, 자격증명 회수 |
| RETRO-05 | PENDING | 실제 성과와 목표 미달·시행착오·과도한 복잡성·기술 부채를 구분하고 포트폴리오 정리 |

회고 문서는 별도 생성한다. 자동 공급과 수동 시연 콘텐츠를 분리하고, 최종 저장량 등 미확정 수치를 성공으로 포장하지 않는다. INFRA-02 종료 검증과 IAM/네트워크/비용 정리 경험은 근거를 첨부해 RETRO-04에 반영한다. 포트폴리오 공개 전 개인정보, 권한 설정의 민감 식별자, 외부 콘텐츠 재배포 권리를 검토한다.

## 11. 잔여 위험 및 후속 검증

| ID | 상태 | 항목 | 시점/완료 기준 |
|---|---|---|---|
| FOLLOW-01 | PENDING | AWS 12월 확정 청구서 및 잔여 비용 | 2027년 1월, 확정 청구 확인 및 예상치와 비교 |
| FOLLOW-02 | PENDING | SearchApi Default Key 로컬 복사본 | Phase 2, 다른 사용처 보존하며 프로젝트 복사본만 제거 |
| FOLLOW-03 | PENDING | DuckDNS 공용 Token 로컬 복사본 | Phase 2, 계정 유지 결정 보존; 교체는 별도 결정 |
| FOLLOW-04 | PENDING | Lightsail PEM, 폐기된 PAT/OpenAI/IGDB 등 자격증명 복사본 | Phase 2, 위치 및 삭제 확인. Twitch 개별 토큰 무효화 미검증; 필요 시 별도 폐기 검토 |
| FOLLOW-05 | PENDING | WSL/Windows 외부 데이터 및 백업 | Phase 2, 149/176행 보관본·운영 DB·임시 원본 등 실제 범위 식별 및 승인 후 폐기 |
| FOLLOW-06 | PENDING | APK 및 Keystore 실제 보존 확인 | Phase 2 삭제 전 확보, Phase 4 최종 열람/정합성 확인 |
| FOLLOW-07 | IN_PROGRESS | 종료 기록 GitHub 반영 | 12/15 승인에 따른 문서 PR 제출, 원격 diff/링크 및 최종 통합 확인 잔여 |
| FOLLOW-08 | PENDING | 구 APK의 폐기 주소 접속 위험 | 즉시 사용 금지 안내, Phase 4 아카이브 주의 표시 및 팀원 공지 여부 확인 |
| FOLLOW-09 | PENDING | GHCR 이미지/Actions/EAS 빌드 기록 보존 및 비용 | Phase 3~4, 실제 존재·보존 기간·계정 청구 확인; 필요 증거 조기 확보 |
| FOLLOW-10 | PENDING | 기타 공급원 전용 Key/계정 발급 여부 | Phase 2 인벤토리로 식별 후 실제 발급된 경우만 별도 회수 |
| FOLLOW-11 | PENDING | AWS 등록 도메인 조회 제한, 기타 구독/리소스 비용 범위 | FOLLOW-01 및 Phase 3 비용 확인 시 필요한 최소 확인. 계정 업그레이드·공용 권한 변경 없이 확인 가능한 범위만; Tailscale 유료 Add-ons/청구서 포함 |

FOLLOW-09~11은 기존 설계의 미확인 위험을 독립 추적하기 위해 v1.0 작성 시 추가한 관리 항목이며 신규 삭제 승인이나 재운영 계획이 아니다. 공용 Key 유지 선택은 사용자 결정을 반영한다. 유출 의심 또는 예상치 못한 소비가 발견되면 별도 범위로 교체/회수 검토. 회수된 원격 권한과 남아 있는 로컬 복사본은 구분한다.

## 12. 재개 규칙 및 변경 이력

### 12.1 재개 규칙

1. 신규 채팅/기존 작업 재개 시 개발 가이드라인, GitHub Write Safety Policy, 최신 Current Work와 dev HEAD 및 열린 PR을 확인한다. 구 문서가 제출 준비나 공급을 안내하더라도 이후 사용자가 확정한 종료 결정을 유지하고 시점 차이를 보고한다.
2. 통합 문서 최신본을 확인한다. 아직 원격 미반영인 경우 이 다운로드 파일의 최신 버전을 프로젝트 소스로 제공하거나 첨부하여 재개한다. 원격 반영 이후에는 실제 원격 최신본을 기준으로 한다. 여러 사본이 충돌하면 승인된 버전·변경 시점·실제 증거를 대조한다.
3. 최상단 Phase/Next Action 및 해당 작업의 완료 기준, FOLLOW, 금지 범위를 읽는다. 현재 다음 작업은 LOCAL-01 READ_ONLY이다.
4. 필요한 실제 환경만 읽기 전용으로 확인한다. 미확인 사항은 추측으로 완료 처리하지 않는다. AI가 실행할 수 없는 로컬/계정 접근은 사용자 확인을 요청한다.
5. 보존 대상 선확보, 삭제 대상·의존성 확인, 권한 및 승인 범위 검증 후 진행한다. 실제 영구 삭제 또는 권한 변경은 별도 명시 승인. 12/15 후속 원격 반영 승인은 이번 문서 브랜치/PR에만 적용하며 이후 쓰기 및 삭제를 포괄 승인하지 않는다.
6. 결과는 날짜·대상·실제 증거·미검증 사항·잔여 위험과 함께 갱신한다. 다음 작업 및 상태를 상단에 반영하고 기존 역사적 증거는 덮어쓰지 않는다. 필요 시 별도 증거 문서 참조. 완료된 단계의 재수행은 안전상 필수 또는 새로운 증거가 있을 때만 한다.

### 12.2 재개 메시지 예시 (필요한 경우만 사용)

> Trend Leader 프로젝트 종료 작업을 재개합니다. 첨부한 Trend_Leader_Resource_Cleanup_Handoff.md 최신본과 기존 개발 가이드라인을 기준으로 현재 상태를 확인해 주세요. Phase 1 완료 및 Feature Freeze를 유지하고 LOCAL-01 읽기 전용 인벤토리부터 진행합니다. 삭제·권한 변경·GitHub 원격 반영은 별도 승인 전 수행하지 말아 주세요.

### 12.3 변경 기록

| 버전 | 날짜 KST | 변경 및 승인 |
|---|---|---|
| v0.1 (설계 채팅) | 2026-12-15 | CL-D01~08, 문서 구조 및 Phase/상태 모델 제안 |
| v1.0 | 2026-12-15 | 사용자 CL-D01~08 전체 승인. Phase 1 종료 증거 및 FOLLOW 반영, LOCAL-01 READY. 최초 생성 시 원격 반영 제외. 추가 미확인 위험 FOLLOW-09~11 명시 |
| v1.0 원격 제출본 | 2026-12-15 | 후속 원격 반영 승인; 신규 문서 2종과 Current Work 진입점만 PR 범위에 포함. 공개 저장소용 폐기 DuckDNS 호스트명 일반화, 링크·반영 상태 최소 갱신. Merge 미승인. |

문서 갱신은 최소 변경을 기본으로 한다. 중요한 정책 변경은 이전/신규 결정, 이유, 영향, 검증 및 승인 근거를 기록한다. 상태 변경과 실제 삭제/운영 승인 여부는 구분한다. 기존 Shutdown MD는 원본 SHA-256과 함께 역사적 증거로 보존한다.

---

**현재 인수인계 결론:** Phase 1 COMPLETED, Phase 2 READY. 다음 실행은 LOCAL-01 읽기 전용 조사이며, 별도 승인 전에는 로컬 삭제·원격 쓰기·공급 실행을 하지 않는다. 프로젝트 종료 전체는 아직 진행 중이다.
