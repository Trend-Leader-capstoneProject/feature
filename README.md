<div align="center">

# Trend Leader

**관심사 기반 개인화 트렌드 큐레이션 앱**

여러 플랫폼의 트렌드 정보를 선별하여 사용자의 관심 분야에 맞는 최신 수집 목록과 출처를 제공하는 Android 중심 졸업작품입니다.

![FastAPI](https://img.shields.io/badge/FastAPI-Backend-009688)
![React Native](https://img.shields.io/badge/React_Native-Frontend-61DAFB)
![Expo](https://img.shields.io/badge/Expo-57-3DDC84)
![Python](https://img.shields.io/badge/Python-3.12-3776AB)
![TypeScript](https://img.shields.io/badge/TypeScript-Frontend-3178C6)
![MariaDB](https://img.shields.io/badge/MariaDB-Database-4479A1)

[설계 저장소](https://github.com/Trend-Leader-capstoneProject/design) · [2학기 산출물 (작성본)](https://github.com/Trend-Leader-capstoneProject/design/blob/a29397af78bef3347358cf6d13b7ba049fd602ac/output/README.md) · [CI 실행 결과](https://github.com/Trend-Leader-capstoneProject/feature/actions)

</div>

> 구현 기준: 2026-12-08 KST, dev `d5d3fb0b6d936740f7ee767e5ee49205698f931c`. 현재 배포본 및 최종 실기기 검증 상태와 구분합니다. 비상업 대학 졸업작품 시연 전용이며 운영 권한이나 사용 범위를 확대하지 않습니다.

## 1. 프로젝트 개요 및 기능

| 영역 | 현재 구현 |
| --- | --- |
| 인증 | 일반 가입·로그인, ID/닉네임 확인, Access/Refresh Token 및 서버 세션, 로그아웃 |
| 관심사 | 최초 선택, 조회, 수정, 활성 카테고리 조회 |
| 트렌드 | 공개 전체 목록, 관심사 기반 맞춤 목록, 카테고리 필터, Cursor Pagination, 출처 연결, 조건부 이미지/관련 기사 표시 |
| 계정 | 내 정보, 닉네임·사진 관리, 비밀번호 변경, 사전 확인 후 탈퇴 |
| 설정 | 테마, 앱 정보, 도움말·문의 |
| 공급 | 외부 데이터 수집, 독립 Writer 검증·저장, 게시 및 권한 제어 |
| 배포 | CI, 승인 기반 API Release/CD, Lightsail HTTPS, EAS 내부 APK |

현재 사용자 흐름: 회원가입/로그인 → 관심사 선택 또는 복원 → 맞춤 목록 조회 → 관심사 변경 및 목록 자동 갱신 → 출처 연결. 공개 최신 목록은 비로그인으로 접근 가능하며 실제 인기 순위를 보장하지 않습니다.

**미구현/후속 범위:** Google 로그인, 독립 트렌드 상세/AI 요약·유행 이유 분석, 북마크, 검색 및 검색 이력은 현재 서비스 API로 제공하지 않습니다. 커뮤니티는 현 MVP 제외 범위이며 내 글/댓글 목록은 내부 Placeholder입니다. 기획상의 목표와 실제 구현을 구분합니다.

## 2. 기술 스택 및 시스템 구조

| 계층 | 기술 |
| --- | --- |
| 모바일 | React Native 0.86.2, Expo ~57.0.15, React 19.2.3, TypeScript ~6.0.3 |
| Frontend | React Navigation, Axios, TanStack Query, SecureStore |
| Backend | Python 3.12, FastAPI, Uvicorn, Pydantic, SQLAlchemy 2.0, Alembic, PyMySQL, pwdlib[argon2], JWT |
| DB | MariaDB (CI 12.3.2; 일반 Compose 기본 tag는 latest) |
| 인프라 | Docker/Compose, AWS Lightsail, Caddy, GitHub Actions, GHCR, EAS |
| 테스트 | Ruff, pytest, Jest, TypeScript, 격리 Linux/MariaDB 검증 |

정확한 의존성은 [package.json](frontend/package.json), [Dockerfile](backend/Dockerfile), [requirements.txt](backend/requirements.txt), [requirements-dev.txt](backend/requirements-dev.txt)를 기준으로 합니다. Frontend는 Lockfile을 사용하고 Backend는 일부 범위 지정 의존성을 사용합니다.

![전체 시스템 개략도](https://raw.githubusercontent.com/Trend-Leader-capstoneProject/design/a29397af78bef3347358cf6d13b7ba049fd602ac/output/01-development-environment/architecture/02_System_Architecture.svg)

[아키텍처 설명 및 검증 범위](https://github.com/Trend-Leader-capstoneProject/design/blob/a29397af78bef3347358cf6d13b7ba049fd602ac/output/01-development-environment/architecture/02_Architecture_Description.md)

Android → HTTPS Caddy → FastAPI Auth/Reader → MariaDB. Auth/Reader는 동일 Backend의 역할별 실행 및 권한 분리이며 독립 마이크로서비스로 과장하지 않습니다. 프로필 사진은 별도 영속 저장소를 사용합니다. 공급은 Collector → Independent Writer → DB 경로로 분리하고 독립 재검증, 승인, 호출 제한, Journal을 적용합니다.

R20은 PR #153으로 dev 통합되었으나 운영 준비 PR #154는 Draft입니다. 마지막 확인 API 배포는 Release #2 (`0ee1cefa`), 12/6 APK 조회 이력은 전체 Android Acceptance와 별개입니다. 마지막 확인 공급 Timer는 disabled이며 R20 실제 운영 전환·공급은 미승인입니다. 최신 상태는 [현재 작업 인수인계](docs/prompt/Trend_Leader_Current_Work.md)를 확인합니다.

## 3. 저장소 및 프로젝트 구조

| 저장소 | 역할 |
| --- | --- |
| [feature](https://github.com/Trend-Leader-capstoneProject/feature) | 실행 코드, Migration, 테스트, 기능별 설계 및 운영 도구 |
| [design](https://github.com/Trend-Leader-capstoneProject/design) | ERD, IA, Figma, 발표 및 제출 산출물 |

~~~text
feature/
├── backend/
│   ├── app/              # API, Service, Repository, Model, Schema, 공급 코드
│   ├── alembic/          # Migration
│   ├── scripts/          # Seed 및 별도 승인 실행 도구
│   └── tests/            # 단위·통합·격리 검증
├── frontend/
│   ├── src/              # app / features / shared
│   ├── __test__/         # Frontend 테스트
│   └── eas.json          # exhibition APK
├── docs/                 # 설계, 가이드, 인수인계 및 운영 기록
├── tools/                # 검증·배포 도구
├── .github/workflows/    # CI / Release / CD check
└── docker-compose*.yml   # 개발·테스트·Check 환경
~~~

Backend: Router → Service → Repository → DB. Frontend: Screen → Hook → API Function → API Client. [기능별 확정안](docs/designs-feature), [Frontend 설계](docs/frontend-design), [AGENTS.md](AGENTS.md)를 참조합니다.

## 4. 개발 시작 (Windows PowerShell)

### 4.1 준비

Git, Docker Desktop(Linux Engine) 및 Compose, Python 3.12, Node.js `>=22.13.0 <23`, npm, VS Code, 호환 Android 기기/Expo Go 또는 Development Client가 필요합니다.

~~~powershell
git status -sb
git log -1 --oneline
docker compose version
python --version
node --version
npm --version
~~~

신규 환경은 [개발 환경 가이드 (12/8)](https://github.com/Trend-Leader-capstoneProject/design/blob/a29397af78bef3347358cf6d13b7ba049fd602ac/output/01-development-environment/01_Development_Environment_Guide_20261208.md) 및 [로컬/Lightsail 가이드](docs/onboarding/Trend_Leader_Local_and_Lightsail_Environment_Guide.md)를 먼저 확인합니다. [Windows 온보딩 v1.0](docs/onboarding/Trend_Leader_Windows_Developer_Onboarding_Guide_v1.0.md)은 초기 환경 참고용이며 이전 Migration 예시는 최신 전용 연결 계약이 우선합니다.

### 4.2 신규 환경파일 및 DB

루트에서 기존 파일이 없을 때만 복사합니다. 실제 비밀번호·Secret을 커밋하지 않으며 팀이 승인한 대상과 값을 먼저 설정합니다.

~~~powershell
if (-not (Test-Path .env.compose)) { Copy-Item .env.compose.example .env.compose }
if (-not (Test-Path backend/.env)) { Copy-Item backend/.env.example backend/.env }
if (-not (Test-Path frontend/.env)) { Copy-Item frontend/.env.example frontend/.env }
~~~

값 준비 후 **신규 DB는 DB만 먼저 시작**합니다.

~~~powershell
docker compose --env-file .env.compose config --quiet
docker compose --env-file .env.compose up -d db
docker compose --env-file .env.compose ps
~~~

Docker API→DB는 db:3306, 호스트 DB는 DB_EXTERNAL_PORT 사용. 일반 DB는 named volume 및 loopback 바인딩이며 3309는 기존 개인 개발 환경 예시입니다. 런타임 DATABASE_URL이 의도하지 않은 주소를 우선하지 않도록 확인합니다.

**Migration·Seed·권한:** Alembic은 일반 backend/.env 및 DB_*와 독립된 MIGRATION_DB_HOST, MIGRATION_DB_PORT, MIGRATION_DB_NAME, MIGRATION_DB_USER, MIGRATION_DB_PASSWORD_FILE(보호된 절대경로)을 사용합니다. 현재 코드상 최종 Revision은 d3a9f27c6b41입니다. 실제 대상·권한·Revision을 확인한 승인된 신규 개발 DB/변경에서만 [최신 가이드](https://github.com/Trend-Leader-capstoneProject/design/blob/a29397af78bef3347358cf6d13b7ba049fd602ac/output/01-development-environment/01_Development_Environment_Guide_20261208.md)를 따릅니다. Category Seed는 별도 실행, Demo Seed는 별도 승인 대상입니다. API 계정은 Compose가 자동 생성하지 않으므로 승인된 최소 권한 프로비저닝이 완료되기 전 Backend를 시작하지 않습니다. 운영 DB에 로컬 절차를 적용하지 않습니다.

### 4.3 준비된 환경의 일상 실행

DB·스키마·API 계정 준비가 완료된 경우에만 루트에서:

~~~powershell
docker compose --env-file .env.compose up -d
docker compose --env-file .env.compose ps
Invoke-RestMethod http://localhost:8000/api/health/ready
~~~

Host Uvicorn 방식은 최신 환경 가이드를 참고하고 Docker API와 같은 포트에 동시에 실행하지 않습니다. API 포트 변경 시 접속 주소도 조정합니다.

- Swagger: http://localhost:8000/docs
- OpenAPI: http://localhost:8000/openapi.json
- Health/Readiness: /api/health, /api/health/ready
- 정상 종료(Volume 보존): `docker compose --env-file .env.compose down`

전체 Compose 치환 설정 및 비밀값은 공유하지 않습니다. Volume 삭제·운영 데이터 변경은 일반 실행 절차에 포함하지 않습니다.

### 4.4 Frontend

frontend/에서:

~~~powershell
npm ci
npm run typecheck
npm run start:clear
~~~

설치된 Development Client는 `npm run start:dev-client`를 선택합니다. Expo Go SDK 호환 및 기기/PC LAN·방화벽·API 포트를 확인합니다. package-lock.json은 유지하고 의존성 변경은 별도로 검토합니다.

개발 모드는 Expo hostUri와 EXPO_PUBLIC_API_PORT/PREFIX 우선, hostUri가 없으면 EXPO_PUBLIC_API_BASE_URL 사용. 배포 모드는 승인된 HTTPS Base URL(/api 포함)이 필수이며 EXPO_PUBLIC_*에 서버 Secret을 넣지 않습니다.

## 5. 현재 서비스 API

기본 /api prefix 기준으로 등록된 서비스 Route 22개 및 상태 확인 3개입니다. 역할별 배포에서 모든 경로를 동일하게 제공한다는 의미는 아닙니다.

| 영역 | Method / Endpoint | 기능 |
| --- | --- | --- |
| 인증 | `POST /api/auth/signup` | 회원가입 |
| 인증 | `GET /api/auth/check-login-id` | ID 중복 확인 |
| 인증 | `GET /api/auth/check-nickname` | 가입 닉네임 확인 |
| 인증 | `POST /api/auth/login` | 로그인 |
| 인증 | `GET /api/auth/session` | 세션 확인 |
| 인증 | `POST /api/auth/refresh` | 토큰 갱신 |
| 인증 | `POST /api/auth/logout` | 세션 종료 |
| 계정 | `GET /api/users/me` | 내 정보 |
| 계정 | `GET /api/users/me/check-nickname` | 본인 닉네임 확인 |
| 계정 | `PATCH /api/users/me/nickname` | 닉네임 변경 |
| 계정 | `PUT /api/users/me/profile-image` | 사진 저장 |
| 계정 | `DELETE /api/users/me/profile-image` | 기본 사진 복구 |
| 계정 | `GET /api/users/{user_id}/profile-image/{image_id}` | 보호 사진 조회 |
| 계정 | `PUT /api/users/me/password` | 비밀번호 변경 |
| 계정 | `POST /api/users/me/withdrawal/verify-password` | 탈퇴 사전 확인 |
| 계정 | `POST /api/users/me/withdrawal` | 회원 탈퇴 |
| 관심사 | `GET /api/categories` | 카테고리 |
| 관심사 | `POST /api/users/me/interests` | 최초 저장 |
| 관심사 | `GET /api/users/me/interests` | 조회 |
| 관심사 | `PUT /api/users/me/interests` | 수정 |
| 트렌드 | `GET /api/trends` | 공개 최신 목록 |
| 트렌드 | `GET /api/trends/personalized` | 맞춤 목록 |

상태 확인: `GET /`, `GET /api/health`, `GET /api/health/ready`. 보호 사진은 바이너리 응답입니다. 상세 요청·응답은 [Router](backend/app/api/routes), 기능별 확정안과 해당 환경의 OpenAPI가 기준입니다. DB 스키마는 [Alembic versions](backend/alembic/versions) 및 [ORM Model](backend/app/models)을 확인합니다(세션·Refresh Token·사진 정리 Job·관련 기사 등). 초기 기획 ERD의 모든 후보 기능이 구현되었다는 뜻이 아닙니다.

## 6. 테스트 및 CI/CD

일반 개발 DB와 테스트 DB를 분리합니다. 테스트 3307 / Check 3308은 tmpfs이며 CI는 별도 임시 MariaDB를 사용합니다. 승인된 대상과 계정, TEST_DATABASE_URL, TEST_MIGRATION_ALLOWED_* 및 DEMO_SEED_ALLOWED_*를 독립 확인한 경우에만 DB 연동 테스트를 실행합니다. 운영 DB 또는 기존 데이터에 회귀 테스트를 실행하지 않습니다.

backend/의 준비된 가상환경에서 (CI 일반 회귀 범위):

~~~powershell
python -m ruff check .
python -m pytest -q --ignore=tests/responses_web_search --ignore=tests/responses_web_search_s1 --ignore=tests/l2_lock
~~~

frontend/에서:

~~~powershell
npm run typecheck
npm test -- --runInBand
~~~

S0/S1 독립 실행 및 CI 전용 R20 Linux/DB smoke는 [CI workflow](.github/workflows/ci.yml)를 따릅니다. 운영에서 복제하지 않습니다. 기존 dev [CI 47744324297](https://github.com/Trend-Leader-capstoneProject/feature/actions/runs/47744324297) 세 Job 성공은 해당 코드 SHA의 증거이며 README 변경 이후의 CI 또는 최종 APK 결과가 아닙니다.

배포는 [Release workflow](.github/workflows/exhibition-release.yml), [CD check workflow](.github/workflows/exhibition-cd-check.yml), [CD 구현 및 검증](tools/exhibition_cd/README.md)의 승인 절차를 따릅니다. CI 통과만으로 운영 배포·Migration·공급 실행이 승인되지 않습니다. 모바일은 [eas.json](frontend/eas.json)의 exhibition 내부 APK 프로필을 사용합니다.

## 7. 협업 및 상세 문서

main(안정 기준), dev(개발 통합), 기능별 작업 Branch → PR/검증 → 사용자 승인 후 통합. Commit 형식은 `[type/domain] 작업 내용` 또는 `[type] 작업 내용`. [Notion Git/협업 Workflow](https://www.notion.so/3d5251660b4a81feac64c6c453e8cec2) 및 [AGENTS.md](AGENTS.md)를 따릅니다.

| 문서 | 역할 |
| --- | --- |
| [현재 작업 인수인계](docs/prompt/Trend_Leader_Current_Work.md) | 최신 검증·미완료·다음 작업 |
| [기능별 확정안](docs/designs-feature) | 승인된 기능 계약 |
| [개발 환경 가이드](https://github.com/Trend-Leader-capstoneProject/design/blob/a29397af78bef3347358cf6d13b7ba049fd602ac/output/01-development-environment/01_Development_Environment_Guide_20261208.md) | 제출용 개발·테스트·운영 환경 |
| [로컬/Lightsail 가이드](docs/onboarding/Trend_Leader_Local_and_Lightsail_Environment_Guide.md) | 설정 및 Migration 상세 (당시 Revision 예시 확인) |
| [Windows 온보딩 v1.0](docs/onboarding/Trend_Leader_Windows_Developer_Onboarding_Guide_v1.0.md) | 초기 설정 참고 (최신 Migration 계약 우선) |
| [CI 초기 가이드](docs/onboarding/Trend_Leader_CI_CD_Guide.md) | 11/23 CI-only 기록; CD는 최신 Workflow/인수인계 우선 |
| [2학기 산출물 인덱스](https://github.com/Trend-Leader-capstoneProject/design/blob/a29397af78bef3347358cf6d13b7ba049fd602ac/output/README.md) | 작성본 고정 스냅샷, [design PR #1](https://github.com/Trend-Leader-capstoneProject/design/pull/1)에서 갱신 |

개편 전의 상세 README는 [고정 revision](https://github.com/Trend-Leader-capstoneProject/feature/blob/d5d3fb0b6d936740f7ee767e5ee49205698f931c/README.md)에서 보존합니다. 이전 실행 예시를 현행 명령으로 사용하지 않습니다. 이 README는 상세 계약을 복제하지 않는 프로젝트 진입 문서입니다.

## License

본 프로젝트는 강남대학교 컴퓨터공학부 졸업작품 팀 프로젝트로 진행 중입니다.
라이선스 정책은 추후 팀 내부 협의 후 결정합니다.
