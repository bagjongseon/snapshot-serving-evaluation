# Snapshot | 광고 기획과 이미지 생성을 위한 모델 서버

## Project Overview

Snapshot은 숙박업 소상공인이 대화로 광고를 기획하고, 숙소 사진 한 장으로 만든 광고 후보 세 장을 비교하는 서비스입니다. 3인 팀에서 저는 **모델 서버**를 담당했습니다.

이 저장소에는 프로젝트 종료 후 개인적으로 검증한 두 가지 질문을 담았습니다. **사용자가 말하지 않은 정보가 기획서에 들어가는 것을 어떻게 막을까? 세 장을 모두 비교할 때까지의 대기를 얼마나 줄일 수 있을까?**

## My Role

- vLLM 기반 Qwen 서빙을 구성하고 백엔드와 기획 대화·이미지 편집용 gRPC 계약을 정의했습니다.
- 모델의 구조화 응답을 검증하고, 현재 질문에 반영할 값과 다음 단계를 서버에서 결정하도록 구현했습니다.
- 이미지 편집의 동시 실행 수를 제한하고, 요청별 오류 기록을 보강해 대기 시간 초과와 API 한도 문제를 구분했습니다.

## Key Results

| 프로젝트 종료 후 개인 검증 | 결과 | 검증 범위 |
|---|---|---|
| [광고 세 장 평균 완료 시간](docs/concurrency.md) | **3.180초 → 1.079초 · 66.07% 감소** | 로컬 gRPC, 고정 1초 지연 Mock HTTP, 조건별 10회 |
| [기획 상태 전이](docs/planning.md) | **6/6 통과** | 지정한 모델 응답에 대한 변경 차단·허용과 다음 질문 |
| [기존 자동화 테스트](evidence/test_summary.md) | **142/142 통과** · 하위 검사 43건 통과 | 기존 팀 테스트를 격리 환경에서 실행 |

이미지 수치는 로컬에서 동시 실행 수를 바꿔 비교한 결과입니다. 실제 운영 API의 속도 개선율은 측정하지 않았습니다.

## Architecture

![React와 FastAPI 사이의 REST, FastAPI와 무상태 모델 서버 사이의 gRPC, 모델 서버에서 언어모델과 이미지 편집기로 나뉘는 HTTP 경로](docs/assets/architecture.png)

FastAPI가 최신 기획서와 작업 상태를 관리합니다. 모델 서버는 요청마다 최신 상태를 받아 변경할 값과 다음 질문을 반환합니다. 백엔드가 호출하는 업무 단위는 **대화 한 턴** 또는 **광고 후보 한 장**입니다. 내부에서는 언어모델과 이미지 편집 서비스를 각각 HTTP로 호출합니다.

## Technical Decisions

### Serving and contracts

| 선택 | 판단 근거 | 감수한 비용 |
|---|---|---|
| vLLM으로 Qwen 직접 서빙 | **당시 결정** — vLLM과 Triton의 역할을 조사한 뒤 vLLM을 먼저 적용하기로 했습니다. **구현에서 확인한 장점** — 토큰 수를 확인하고 JSON Schema와 사고 출력 비활성화 옵션을 요청별로 전달할 수 있었습니다. | 모델 적재와 GPU 용량을 관리해야 합니다. Triton과의 성능 비교나 구체적인 제외 사유는 기록에 없습니다. |
| gRPC와 Protocol Buffers | 기획서의 미변경·삭제·목록 교체를 구분하고, 공유 폴더 없이 사진을 바이트로 전달할 수 있었습니다. | 양쪽의 스텁 버전, 메시지 크기와 요청 제한 시간을 함께 관리해야 합니다. |

### Model selection

L4에서 Qwen3-8B로 12,288토큰 문맥을 확보하려 했을 때 KV 캐시가 **0.68 GiB 부족**했다는 기록이 있습니다. 팀은 먼저 GPU 메모리 사용 한도를 높였고, 이후 문맥 길이와 최대 동시 시퀀스 1개를 유지하면서 기본 모델을 Qwen3-4B로 변경했습니다.

![Qwen3-8B의 GPU 메모리 사용 한도 0.85에서 KV 캐시 부족을 기록한 뒤 0.90으로 조정하고 Qwen3-4B와 한도 0.80으로 변경한 과정](docs/assets/model_selection.png)

모델 크기를 줄이면 가중치 부담을 낮출 여지가 있지만, 복합 답변을 해석하는 품질이 달라질 수 있습니다. 한도 설정만으로 실제 VRAM 절감률을 계산할 수 없습니다.

[팀 공개 모델 변경 커밋 41cd619](https://github.com/DevTeam-Snapshot/vLLM-Model/commit/41cd6191ab345d6e5e88c87f80851754d604bd37) · [기술 선택과 한계](docs/decisions.md)

## Problem Solving

### Case A · Valid JSON, wrong decision

모델이 사용자가 말하지 않은 광고 대상이나 혜택을 제안하면 필수 질문이 생략될 수 있었습니다. JSON Schema와 Pydantic으로 형식을 검사해도 **사용자가 실제로 그 값을 확정했는지**는 알 수 없었습니다.

서버에서 현재 질문의 필드만 선택하고, 광고 대상과 혜택 부재는 사용자 발화와 대조했습니다. 변경분을 적용한 임시 기획서에서 누락·재확인 항목을 다시 계산했습니다.

![같은 혜택 없음 제안에 대해 업로드 알림은 반영을 차단하고 명시적인 혜택 부재 답변은 반영하는 대조 사례](docs/assets/planning_validation.png)

같은 서버에서 시작 상태와 Mock 제안이 동일한 두 사례를 비교했습니다. 알림 문장은 혜택 질문을 유지했고, 명시적인 답변은 분위기 질문으로 넘어갔습니다. 별도의 사진 업로드 **시스템 이벤트**에서는 토큰 계산과 추출 요청이 모두 0건이었습니다. 한 필드만 반영하는 정책 때문에 사용자가 미리 알려준 이름과 지역도 다시 물어야 하는 경우가 있었습니다.

[6개 사례의 판정 근거](docs/planning.md) · [공개 요약 CSV](evidence/planning_summary.csv)

### Case B · Time to all three images

기존에는 이미지를 한 장씩 생성하면서 뒤 후보의 대기 시간이 누적돼, 첫 장만 도착하고 나머지 요청은 시간 초과로 끝나는 문제가 있었습니다.

공간·분위기·혜택을 강조한 세 후보는 같은 사진과 기획서를 사용하고 서로의 결과에 의존하지 않습니다. 각 후보를 독립적으로 요청할 수 있게 하고, 세마포어로 이미지 편집의 동시 실행 수를 1~3개로 제한했습니다.

두 조건 모두 세 요청을 동시에 보냈습니다. 서버의 편집 슬롯만 바꾸고, 워밍업 이후 조건별 10회씩 실행 순서를 교차했습니다. **본 측정 60건이 모두 성공**했습니다.

![0부터 시작하는 평균 시간 비교 그래프. 세 장 완료는 3.180초에서 1.079초로 감소했고 첫 응답은 1.062초에서 1.074초로 늘어났다](docs/assets/concurrency_comparison.png)

첫 응답은 오히려 평균 **11.7ms 늦었습니다**. 순차 처리에서도 첫 후보는 앞선 요청을 기다리지 않습니다. 관찰된 이점은 두 번째와 세 번째 후보의 대기가 줄어들어 사용자가 세 장을 더 빨리 비교할 수 있다는 점입니다.

![첫 본 측정 쌍의 실제 HTTP 구간과 gRPC 응답 시각. 동시성 1은 B, A, C 순으로 처리했고 동시성 3은 세 구간이 겹쳤다](docs/assets/concurrency_timeline.png)

[비교 방법과 통계](docs/concurrency.md) · [세트별 CSV](evidence/concurrency_benchmark.csv) · [요청별 타임라인 CSV](evidence/concurrency_timeline.csv)

### Case C · Rate limits and timeouts

한 장만 도착하는 현상과 반복되는 429를 따로 조사했습니다. 앞선 후보를 기다리다가 호출자의 제한 시간을 넘길 수 있는 반면, **한 건만 요청해도 429가 발생한 사례**에서는 제공자 응답에서 해당 모델의 분당 허용량이 0임을 확인했습니다.

한도 정보는 담당자에게 전달했습니다. 모델 서버에서는 요청 거절, 사용량 제한, 처리 결과를 알 수 없는 연결·시간 초과를 구분하고 요청별 진단 로그를 남겼습니다. 중복 생성 위험을 줄이기 위해 SDK 자동 재시도를 끄고, 모의 429 응답에서도 추가 호출이 없는지 확인했습니다. 계정 한도 변경과 복구 조치는 확인하지 못했습니다.

## Verification

| 구분 | 확인한 내용 |
|---|---|
| 기존 검증 기록 | 위 수치는 당시 실행한 팀 테스트와 종료 후 개인 실험에서 얻었습니다. 공개 CSV 검산은 시간 구간, 최대 동시 요청 수, 통계와 기록된 판정을 대조합니다. |
| 공개판 도구 점검 | 새 합성 입력으로 기획 사례 6건을 통과했습니다. 이미지 도구는 0.1초 지연·조건별 1회로 점검해 최대 활성 요청 1건과 3건을 확인했습니다. 이 점검 결과는 위 10회 비교에 포함하지 않았습니다. |

## Quick Start

**일반 방문자**는 저장소 루트에서 Python 3.12 표준 라이브러리만으로 검산할 수 있습니다.

```sh
python -I -B scripts/verify_evidence.py
```

**팀 원본 접근 권한이 있는 사용자**는 [로컬 재현 가이드](docs/reproduction.md)에 따라 격리 환경과 검토된 V2 소스·스텁을 준비합니다. 아래 예시는 스텁이 소스의 generated/에 있을 때 사용하는 명령입니다. 경로는 직접 확보한 로컬 사본에 맞게 바꾸고, 매번 새 출력 폴더를 지정합니다.

```sh
python -I -B experiments/verify_planning.py --source-root ../authorized-source --output-dir outputs/plan-01
python -I -B experiments/benchmark_concurrency.py --source-root ../authorized-source --output-dir outputs/images-01 --repeats 10 --delay 1
```

**그림 재생성**에는 Pillow와 한글 글꼴이 필요합니다. [생성 스크립트](scripts/generate_visuals.py)는 공개 CSV에서 통계와 시간 구간을 읽고, 설계 설명과 공개 커밋을 바탕으로 작성한 구조도·모델 변경도도 함께 그립니다. 기본 글꼴은 Windows 맑은 고딕입니다. 다른 환경에서는 `--regular`와 `--bold`로 한글 글꼴 파일을 지정하세요.

```sh
python -I -B scripts/generate_visuals.py
```

## Project Structure

```text
.
├── README.md
├── .gitignore
├── requirements.in
├── requirements.lock
├── docs/
│   ├── assets/                 # README 그림 5개
│   ├── concurrency.md
│   ├── decisions.md
│   ├── planning.md
│   └── reproduction.md
├── evidence/
│   ├── concurrency_benchmark.csv
│   ├── concurrency_timeline.csv
│   ├── planning_summary.csv
│   └── test_summary.md
├── experiments/
│   ├── _local.py
│   ├── benchmark_concurrency.py
│   └── verify_planning.py
└── scripts/
    ├── generate_visuals.py
    └── verify_evidence.py
```

새 실행의 로컬 출력은 Git 추적 대상에서 제외합니다.

## Limitations

- 팀 원본과 생성 스텁은 포함하지 않습니다. 실제 서버 경로를 실행하려면 검토된 버전의 파일 해시가 일치해야 합니다.
- 공개판의 최소 실행은 기존 환경과 스텁으로 확인했습니다. 새 환경에서의 설치와 스텁 재생성은 검증하지 않았습니다.
- Mock은 제공자 응답을 통제합니다. 실제 Qwen 정확도, GPU 처리 속도와 메모리 절감률, 운영 API의 지연·비용·다중 사용자 성능은 이 결과로 평가할 수 없습니다.
- 기획 검증은 서버가 반환한 변경분과 상태 전이까지 다룹니다. 백엔드 DB 저장 성공은 별도 검증이 필요합니다.

## Credits & AI Usage

Snapshot 서비스는 3인 팀의 공동 결과물입니다. 저는 모델 서버 개발을 담당했고, 프로젝트 종료 후 검증 시나리오와 비교 실험을 설계하고 결과를 정리했습니다. 이 저장소에서는 개인 검증 자료와 도구만 공개하며 팀 소스, 원본 테스트와 내부 발표 자료는 배포하지 않습니다.

자료 분석, 검증·시각화 코드 작성, 문서 정리에 ChatGPT와 Codex를 활용했습니다. 측정값은 기존 실행 기록에서 가져왔으며 공개 CSV와 검산 도구로 확인할 수 있습니다.
