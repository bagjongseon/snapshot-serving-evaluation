# 기록 검산과 로컬 재현

| 목적 | 필요한 자료 | 확인하는 대상 |
|---|---|---|
| A. 공개 기록 검산 | 공개 CSV, Python 표준 라이브러리 | 과거 기록의 합계·시간·구간·판정 일관성 |
| B. 서버 경로 재현 | 권한이 있는 로컬 서버 사본, V2 스텁, 격리 환경 | 새 합성 입력에서 실제 서버가 반환하는 결과 |

명령은 저장소 루트에서 실행한다. 두 경로 모두 GPU, 모델 파일과 공급자 계정이 필요 없다. 공개 도구는 팀 서버를 내려받지 않는다.

## A. 누구나 확인할 수 있는 기록

Python 3.12에서 아래 명령을 실행한다. 패키지를 설치할 필요가 없다.

```sh
python -I -B scripts/verify_evidence.py
```

[검산 코드](../scripts/verify_evidence.py)는 [세트별 CSV](../evidence/concurrency_benchmark.csv)와 [요청별 CSV](../evidence/concurrency_timeline.csv)의 워밍업 2세트와 본 측정 20세트를 구분한다. 당시 본 측정 60건은 모두 성공했고, 세 장 평균은 3.179940초와 1.0790775초였다. [기획 요약](../evidence/planning_summary.csv)은 사례별 판정과 호출 수만 대조한다. 요약만으로 원문 응답이나 실제 모델 정확도를 독립 검증할 수 없다.

## B. 권한이 있는 사용자의 새 실행

### 1. 준비 조건

- 본인이 적법하게 확보한 **신뢰하는 로컬 작업 사본**이 있어야 한다. 서버 소스, 테스트, 프롬프트, proto 및 스텁은 저장소에 포함하지 않는다. 로컬 사본을 공개 폴더로 옮기지 않는다.
- Python 3.12 전용 가상환경을 사용한다. 확인 환경은 Windows x64, CPython 3.12.13이다. [직접 의존성](../requirements.in) 9종과 [버전 목록](../requirements.lock) 26종은 기존 환경에서 확인한 값이다. pytest와 관련 도구는 이 두 CLI가 import하지 않는다. 잠금 목록은 버전 고정용이며 패키지 파일의 무결성 해시나 다른 플랫폼의 설치 가능성을 보장하지 않는다.
- 실행 전 외부 송신을 차단하고 루프백만 허용하는 신뢰된 환경을 사용한다. 클라우드 자격 증명, 비밀 파일, 프록시, 네트워크 공유 드라이브는 연결하지 않는다. 이 조건을 마련하지 못하면 A만 실행한다. 가상환경 자체는 네트워크 격리 수단이 아니다.

아래 PowerShell 예시는 로컬 캐시를 사용하는 uv가 설치돼 있을 때의 준비 절차다. 캐시가 비어 있으면 중단하고 승인된 패키지 공급 경로로 의존성을 먼저 확보한다. 준비 단계와 실험은 분리한다. 기존 환경에서 이미 준비했다면 설치 단계를 생략할 수 있다.

```powershell
uv --offline --no-python-downloads venv --python 3.12 .venv
$p = ".venv/Scripts/python.exe"
uv --offline pip install --python $p -r requirements.lock
uv --offline pip check --python $p
```

### 2. 소스와 생성물 확인

`--source-root`는 v2/와 proto/가 들어 있는 외부 디렉터리다. 두 CLI는 같은 검토 기준을 사용한다. [공통 실행기](../experiments/_local.py)의 MODULES 순서로 V2 Python 파일 20개와 마지막 계약 파일 1개를 읽는다. 파일별 CRLF를 LF로 바꾼 바이트의 SHA-256 다이제스트를 순서대로 이어 다시 SHA-256을 계산한다. 스텁 두 개도 아래 순서로 별도 계산한다.

- 소스 및 V2 계약 — `30723053f4aac585bb7ee83865d67c8887899ff0d24cf59fae850d1938dc3817`
- V2 메시지 모듈과 gRPC 모듈 — `fd99996c5dfd77faa57a0765807f5316d51d550837dee5e27804c016907f7784`

현재 버전과 다른 소스, 누락된 모듈, 해시가 다른 생성물은 import 전에 거부한다. 모델 설정 변경 커밋만으로 전체 파일의 일치를 보장할 수 없다. 불일치가 발생하면 원본 버전, 생성 도구 버전, proto 검색 루트를 대조한다. 검토 없이 해시만 교체하지 않는다.

기본 스텁 위치는 소스 아래 generated/이다. 기존 생성물이 있으면 다음 예시의 두 경로만 사용한다. 경로는 각자 확보한 로컬 사본으로 바꾼다.

```powershell
$source = (Resolve-Path "../authorized-source").Path
$stubs = Join-Path $source "generated"
```

스텁이 없을 때만 아래처럼 **공개 저장소와 원본 밖의 새 비공개 디렉터리**에 생성한다. 예시에서 해당 디렉터리가 이미 존재하면 중단한다. 이 생성 작업은 권한 보유자의 로컬 준비 절차다.

```powershell
$stubs = Join-Path (Split-Path $source -Parent) "private-v2-stubs"
if (Test-Path $stubs) { throw "Choose a new private stub directory" }
New-Item -ItemType Directory -Path $stubs -ErrorAction Stop | Out-Null
& $p -I -B -m grpc_tools.protoc "-I$source/proto" "--python_out=$stubs" "--grpc_python_out=$stubs" "$source/proto/hotel_ad_v2.proto"
if ($LASTEXITCODE -ne 0) { throw "Stub generation failed" }
```

필요한 결과 파일은 hotel_ad_v2_pb2.py와 hotel_ad_v2_pb2_grpc.py다. V1 계약, 테스트 모듈, 기존 테스트 입력, 렌더링 폰트, 원본 기동 스크립트나 운영용 컨테이너는 이 경로에서 사용하지 않는다.

### 3. 실행

```powershell
& $p -I -B experiments/benchmark_concurrency.py --help
& $p -I -B experiments/verify_planning.py --help

# 최소 점검. 조건별 워밍업 1세트와 본 측정 1세트
& $p -I -B experiments/benchmark_concurrency.py --source-root $source --stub-dir $stubs --output-dir outputs/image-check-01 --repeats 1 --delay 0.1

# 새로 작성한 여섯 가지 기획 사례
& $p -I -B experiments/verify_planning.py --source-root $source --stub-dir $stubs --output-dir outputs/plan-check-01

# 선택 사항. 기준 실험과 같은 반복 수 및 지연으로 새 데이터를 생성
& $p -I -B experiments/benchmark_concurrency.py --source-root $source --stub-dir $stubs --output-dir outputs/image-reference-01 --repeats 10 --delay 1
```

- `-I -B`를 사용한다. 환경 기반 Python 경로 주입을 줄이고 외부 소스에 바이트코드 캐시를 쓰지 않는다. 실행마다 새 프로세스를 사용한다.
- 두 CLI 모두 `--source-root`, `--output-dir`가 필수다. `--stub-dir`는 기본 경로가 다를 때만 필요하다. 출력은 이 저장소의 outputs/ 바로 아래에 **존재하지 않는 디렉터리**만 허용한다. 다른 위치와 기존 폴더는 거부한다. 재실행 시 이름을 바꾼다.
- 벤치마크의 동시성은 1과 3으로 고정한다. 조건별 반복 수는 1~100회(기본 10), Mock 지연은 0.01~5초(기본 1)다. 워밍업 이후 쌍마다 실행 순서를 뒤집는다. 기준과 같은 두 인자는 reference-parameters, 나머지는 custom으로 기록한다. 두 경우 모두 새 실행이다.
- 검증 성공은 종료 코드 0이다. 인자 오류는 2, 사전 검사 또는 실행 실패는 1이다. 실행 단계에서 실패하면 가능한 범위에서 실패 유형과 수집한 행을 남긴다. 사전 검사 실패나 강제 종료에서는 결과가 없을 수 있다. 분석 전 종료 코드와 run.json의 status를 함께 확인한다.

### 4. 무엇이 달라졌는가

| 기존 개인 실행 도구에서 확인한 제약 | 공개판의 처리 |
|---|---|
| 고정 실행 폴더, 팀 테스트의 입력·HTTP 응답·대화 예시 사용 | 로컬 해시 검증 후 실제 서버 모듈만 불러온다. 합성 PNG, 가상 숙소, 입력, Mock 응답은 공개판용으로 새로 작성했다. |
| 전체 서버 등록 모듈이 V1 의존성까지 가져옴 | 해당 실험의 V2 서비스만 로컬 gRPC에 등록한다. 생성 스텁과 실제 업무 코드는 로컬 권한 보유자에게 필요하다. |
| 같은 파일명으로 덮어쓰기, 오류 배치가 있어도 프로세스가 정상 종료할 가능성 | 새 폴더와 배타적 파일 생성, 실행 상태와 오류 종료 코드, 실패 시 후속 측정 중단 가능성 명시 |
| 입력·지연·반복 수 고정, 과거 기록과 새 측정 혼동 가능 | 새 합성 입력 버전, 시간 조건, 소스·스텁 해시, 운영체제·Python·패키지 버전을 로컬 run.json에 기록한다. |

[이미지 도구](../experiments/benchmark_concurrency.py)는 클라이언트 세 요청만 시작 시 동기화한다. HTTP Mock에는 병렬 실행을 강제하는 장벽이 없다. 실제 편집기 세마포어와 유효 PNG 변환을 거친다. run.json의 시간은 세트별 상대 초 단위다. 요청별 완료와 HTTP 구간은 각각 기록하며, 구간 순서로 후보를 추정하지 않는다. 최대 활성 수는 측정값이다. 슬롯 상한 초과는 실패지만 병렬 실행이 상한에 미치지 않아도 측정값을 그대로 보존한다.

[기획 도구](../experiments/verify_planning.py)는 모델 제안을 새 합성 값으로 고정하고 변경 필드와 값, 다음 단계, 응답 상태, 요청 식별자, 다음 질문 존재 여부와 HTTP 호출 순서를 비교한다. 과거 사례와 같은 의도를 검증하되 표현·입력 상태가 다르다. 과거 자료의 대체본으로 사용하지 않는다.

### 5. 안전성과 검증 범위

서버 소스 디렉터리를 통째로 import 검색 경로에 추가하지 않는다. 검토한 파일의 바이트를 메모리에서 로드한다. 기존 인증 환경을 지우고 SDK에는 합성 임시 값과 실행 중인 Mock의 루프백 주소만 전달한다. 외부 주소 인자는 없다. 감사 훅은 Python 소켓의 다른 연결·이름 조회와 일부 프로세스 실행을 거부한다. 네이티브 gRPC는 로컬에서 연 포트로만 연결하며 HTTP 프록시를 끈다.

Python 감사 훅은 OS 방화벽이 아니다. 네이티브 확장이나 인터프리터 시작 시 실행되는 설치 패키지까지 격리하지 못한다. 악성 소스, 신뢰하지 않는 패키지, 경쟁 상태를 포함한 파일시스템 공격에 대한 샌드박스로 사용하지 않는다.

공개판은 기존 Python 환경과 이미 생성된 V2 스텁으로 최소 실행을 확인했다. 새 환경에서의 설치, 다른 운영체제, 새 스텁 생성 절차 및 전체 10회 비교는 이번 확인 범위 밖이다. 기존 [측정 문서](concurrency.md)와 [상태 전이 문서](planning.md)의 수치는 기존 개인 실험에서 왔다.

팀 소스·테스트·계약 원문을 재배포하지 않는다. 공개판 작성에는 생성형 AI를 활용했다. 로컬 참조 권한과 공개 재배포 권한은 별도로 확인해야 한다.
