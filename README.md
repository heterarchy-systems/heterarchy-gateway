# Heterarchy Gateway

Forge와 Orchestration의 HTTP 계약을 검증·전달하고 조회 결과를 조합하는 Gateway입니다. 도메인 상태와 Git 작업은 각 backend가 담당합니다.

## 실행

CPython **3.14.7t free-threaded**와 **uv**를 사용합니다.

로컬 Compose는 Broker와 PostgreSQL을 실행합니다. Gateway는 Mac 사용자 계정에서 실행하며, 설치된 Codex와 Antigravity CLI의 로그인으로 할당량을 조회합니다.

`module_setting_envs/`의 `*_settings.env.example`을 `.example` 없는 이름으로 복사하고 실행 환경에 맞게 설정합니다. PostgreSQL은 Compose가 게시한 `127.0.0.1:5433`과 기존 DB 자격증명을 사용합니다. 환경변수가 설정 파일보다 우선합니다. [설정 안내](module_setting_envs/README.md)

| 설정 | 로컬 실행 예시 |
| --- | --- |
| `GATEWAY_FORGE_BASE_URL` | `http://127.0.0.1:8797/api/v1` |
| `GATEWAY_ORCHESTRATION_BASE_URL` | `http://127.0.0.1:8798` |

```sh
docker compose up -d postgres broker
uv sync --locked --python 3.14.7t
uv run --locked --python 3.14.7t alembic upgrade head
make run
```

Gateway는 `http://127.0.0.1:7979`에서 실행됩니다. 로컬 CLI 기능을 쓰는 데스크톱 개발 실행은 `HETERARCHY_GATEWAY_URL=http://127.0.0.1:7979`를 사용합니다. launchd로 Gateway를 이미 실행 중이면 해당 서비스를 사용합니다.

## API

| 기능 | 경로 |
| --- | --- |
| Forge Workspace·Activity·DAG·DAG Run | `/forges` |
| Orchestration Profile·Autonomy·DAG Run·브리지·SSE | `/orchestrations` |
| DAG Run·DAG 조합 조회 | `/mixed` |
| 상태 확인 | `/health/live` · `/health/ready` · `/health/heartbeat` |
| 응답 계약 조회·검증 | `/diagnostics/contracts` |

요청·응답 스키마와 전체 경로는 실행 중인 앱에서 확인합니다. [API 문서](http://127.0.0.1:7979/docs) · [OpenAPI](http://127.0.0.1:7979/openapi.json)

Gateway는 기본적으로 `~/.heterarchy/runtime/logs`에서 Forge와 Orchestration 로그를 읽습니다. Orchestration 로그 파일명은 `GATEWAY_ORCHESTRATION_LOG_FILENAME`으로 지정할 수 있습니다. `GATEWAY_RUNTIME_LOG_FILE`을 지정하면 Page에서도 Gateway 로그를 조회할 수 있습니다.

- Forge·Orchestration API에는 해당 backend의 `Authorization`을 전달합니다.
- Mixed API에는 `X-Forge-Authorization`과 `X-Orchestration-Authorization`을 모두 전달합니다.
- JSON 필드는 모두 필수이며 nullable 필드에도 명시적 `null`을 전달합니다. GET의 선택 query는 생략할 수 있습니다.
- SSE 재개에는 `Last-Event-ID`를 사용합니다.

## 검증

```sh
make hooks   # 저장소를 받은 뒤 한 번: pre-commit 훅(커밋·푸시)을 설치합니다
make check   # 로컬 전체 관문
```

- `make ci`: 런타임·Ruff·Pyrefly·회귀 테스트. GitHub CI가 실행하는 것과 같습니다.
- `make harness-gate`: 비공개 하네스 `.agents/python_bff_harness/`의 무결성, 가드레일, 하네스 대조 테스트(`tests/harness/`).
- `make precommit`: Ruff·Pyrefly·하네스 관문. `.pre-commit-config.yaml`의 커밋 훅이 커밋마다 실행하는 것과 같습니다.
- `make check`: `make ci`와 `make harness-gate`를 모두 실행합니다. `.pre-commit-config.yaml`의 푸시 훅이 푸시마다 실행하며, 하나라도 실패하거나 하네스가 없으면 푸시를 막습니다.

GitHub CI의 성공은 하네스 준수를 뜻하지 않습니다. 하네스 준수는 커밋·푸시 훅이 보장합니다.

## 이미지 발행

`pyproject.toml`의 버전과 같은 `vX.Y.Z` Git 태그를 push하면 전체 CI와 컨테이너 실행 검증 후 `ghcr.io/heterarchy-systems/heterarchy-gateway:X.Y.Z`를 Private으로 발행합니다. `latest`도 같은 이미지를 가리킵니다. 발행한 숫자 버전은 재사용하지 않습니다.

`main` push에서는 이미지 빌드·실행을 검증합니다. Private 이미지를 다운로드할 때는 GitHub Packages 읽기 권한으로 GHCR에 로그인합니다.
