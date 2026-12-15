# Trend Leader — Lightsail 운영 종료 확인 기록

- 기준일: 2026-12-14 (KST)
- 상태: INFRA-02 완료 / INFRA-03 데이터 폐기 승인 대기
- 증거 범위: 사용자가 제공한 AWS 콘솔 화면 및 Lightsail SSH 명령 출력, GitHub 기존 배포 기록 대조. AI 직접 SSH 실행 또는 외부 네트워크 실측은 아님.
- 대상: `trend-leader-prod` (서울), `trend-leader-prod-ip`.

## 1. 종료 검증

| 항목 | 결과 |
|---|---|
| 전체 Docker 컨테이너 | 14개, 전부 exited, Restart=no |
| 기존 실행 컨테이너 | 8개 → 0개; Caddy 1, API 3, Nginx 1, MariaDB 3의 종료 직후 ExitCode=0 |
| MariaDB | exhibition / isolated test / bootstrap 3개 모두 ExitCode=0, OOMKilled=false |
| Docker Volume | 6개 유지, 삭제 미수행 |
| 자동 공급 timer | inactive/dead, disabled |
| 자동 공급 service | 기존 failed 상태 유지; 종료 직후 확인 MainPID=0, ControlPID=0 |
| 자동 공급 DB socket | inactive/dead, disabled |
| 자동 공급 DB proxy service | inactive/dead; 종료 직후 확인 MainPID=0 |
| 공개 HTTP/HTTPS | Caddy 중지 후 ss 출력에 TCP 80, TCP/UDP 443 리스너 없음 |
| 최종 리스너 | SSH, Ubuntu 기본 네트워크 서비스 및 Tailscale만 관측 |

별도 수동 프로세스 전수 조사 및 외부 접속 실패 실측은 수행하지 않음. Tailscale 장치 연결 및 AWS 리소스는 유지 상태.

## 2. 최종 배포 식별 증거

- 제품 commit: `0ee1cefae6b775a8181885296de5dca60d0f6b8e`
- Auth / Reader 컨테이너의 실제 ImageID 및 GHCR RepoDigest: `sha256:24ddb0dc25bb8680df993ae06dd70e7c820485946b9aeec5d078e6b80825aeb7`
- 기존 CD 문서의 배포 manifest digest와 일치. 이 호스트의 ImageID는 manifest digest로 관측되었으며 이미지 config digest와 구분한다.
- [Release run 47068667961](https://github.com/Trend-Leader-capstoneProject/feature/actions/runs/47068667961)
- [CD 기존 기록](https://github.com/Trend-Leader-capstoneProject/feature/blob/dev/tools/exhibition_cd/README.md)

## 3. Journal 확인

`/var/lib/trend-leader/auto-supply/journal.sqlite3`에 대해 읽기 전용 조회: `PRAGMA quick_check` 결과 `ok`, attempts 전체 2, COMMITTED 2, STARTED/ROLLED_BACK/COMMIT_UNKNOWN 0. 해당 Journal의 집계일 뿐 전체 개발 실적이나 트렌드 저장 건수의 증거는 아님. 원본 Journal 미복사.

## 4. 보존·폐기 계획 (승인 전)

- 보존 권장: GitHub 코드/설계/마이그레이션, 비민감 검증 증거, APK 및 졸업작품 제출물. APK와 제출물의 실제 장기 보관 위치는 별도 확인 필요.
- 폐기 권장: 인스턴스 내부 시연용/초기/테스트 DB 원본, 회원 및 이미지 데이터, 외부 공급 데이터, 롤백 환경, 승인·자격증명·운영 파일. 전체 서버 스냅샷이나 DB 덤프 신규 생성하지 않음.
- AWS 콘솔에서 별도 컨테이너 서비스, 관리형 DB, 추가 스토리지, 스냅샷 목록상 미발견. 인스턴스별 자동 스냅샷 확인 필요. DNS Zone 미발견, 도메인 등록 목록 조회 제한.
- 로컬 WSL/Windows 및 기존 공급원 응답·백업, 외부 DNS, Tailscale 장치, 외부 API 키/구독, GitHub 패키지·자격증명은 이번 서버 종료로 정리되지 않음. 별도 처리 및 검증 필요.
- 이 기록은 데이터 폐기 승인이나 AWS 리소스 삭제 증거가 아니다. GitHub 원격 변경 없음.
