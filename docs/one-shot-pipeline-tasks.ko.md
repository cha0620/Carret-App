# 터미널 작업 지시서 — 생성도 호출도 한 번만 (2026-12-23)

**1~3 과 덧붙임은 끝남 (12-23).** 4(다시 재기, 유료)는 허락을 받고 한다. 아래는 계획 원문. 기준 코드: `feat/sell-assistant` 의 `e99001e`.
`remove-read-text-tasks.ko.md` 를 먼저 한다 (같은 파일을 고친다).

## 정한 것 (사용자, 12-23)

- 사진 생성은 한 번만. 검사에 떨어져도 자동으로 다시 만들지 않는다
- VLM 호출도 한 번만. 실패해도 다시 부르지 않는다
- 이유: 시간. 앱의 재생성은 같은 문장으로 다시 뽑는 것뿐이라 나아진다는 근거도 없다

## 지금 시간 (10-12 §11, 자전거 1장 · flux, 한 번 잰 값)

| 단계 | 초 |
|---|---|
| analyze | 8.6 (앱은 업로드 뒤 `/api/analyze` 로 미리 해서 저장해 둔다. 끝나기 전에 변환을 누르면 다시 부른다) |
| 생성 | 9.5 |
| check_photo | 2.7 |
| verify | 9.0 |
| 재생성 한 번 | 약 +21 |

## 할 일

### 1. 자동 재생성 없애기

- `graph.py`: `validate_result` → `score_similarity`, `verify` → `save_inspect` 를 그냥 edge 로. `mark_gate_retry` 노드와 되돌아가는 길 삭제
- `checks.py`: `_route_after_validate` · `_route_after_verify` · `mark_gate_retry` 삭제
- `generation.py`: `gate_note` 와 구도 재시도 문장 붙이는 부분 삭제
- `config.py`: `max_generate_attempts` 삭제. `RECURSION_LIMIT` 다시 계산
- 화면: "다시 만드는 중" 문구 삭제. 검사에 떨어지면 지금처럼 "일부 로고 · 글자가 달라졌을 수 있음" 을 보여 주고,
  다시 만들지는 판매자가 버튼으로 정한다 (같은 버튼으로 다시 변환되는지 확인)
- `photo_check` 가 떨어진 이유도 판매자에게 보여 준다. 지금은 재생성으로 가려져 화면에 안 나온다
- 옛 기록의 `gate_retried` 는 읽을 수 있게 둔다 (`dev.js` · `view_pipeline.py`)

### 2. VLM 호출 한 번만

- `state.py`: `_with_retry` · `ANALYZE_ATTEMPTS` · `VERIFY_ATTEMPTS` 삭제하고 바로 부른다. `_added_result` 의 대기 시간도 한 번 기준으로
- 실패했을 때 처리는 그대로 둔다: 분석 실패는 `detect_failed`, 로고 검사 실패는 `verify_failed`. **통과로 치지 않는다**
- `/api/analyze` 가 실패하면 저장하지 않으므로, 변환할 때 분석을 새로 한 번 부른다 (이건 그대로)
- `_count_gate`: 못 셌으면 "다름" 이 아니라 `verify_failed` 로 적는다. 지금은 세는 호출이 실패해도 개수가 다르다고 나온다
- 결과 내려받기(`_download`) 재시도는 남긴다. AI 호출이 아니고, 실패하면 이미 돈을 낸 사진을 잃는다

### 3. 두 검사를 동시에

- `check_photo` 와 `verify` 는 둘 다 결과 사진만 있으면 된다. `_in_background` 로 같이 시작한다
- 예상: 검사가 약 11.7초 → 9초

### 4. 다시 재기 (유료, 허락 받고)

- 신발 · 자전거 등 몇 장으로 단계별 시간을 다시 잰다. 예상: 분석이 미리 끝났으면 첫 사진 약 10초, 검사까지 약 19초
- 그래도 느리면 `verify` 를 작은 모델로 바꿔 본다. 라벨로 놓치는 로고가 늘지 않는지 먼저 확인한다

## 알고 고르는 것

- 일시적인 장애 한 번에도 "검사를 못 했어요" 가 뜬다. 지금은 한 번 더 불러서 넘어가던 경우다
- 1 · 2 를 바꾸면 eval 결과도 예전 실행과 그대로 비교할 수 없다. `EXPERIMENTS.md` 에 바꾼 날을 적는다

## 끝난 기준

- 신발 하나 변환에서 생성 1번, `analyze` · `check_photo` · `verify` 각각 최대 1번 (테스트로 센다)
- 로고 검사가 실패했는데 "보존됨" 으로 나가는 길이 없다
- 길이 갈리는 곳은 `plan` · `composite` 두 군데만 남는다
- `pytest test/software/unit` 통과

## 덧붙임 (2026-12-23) — 검사를 못 했으면 통과가 아니다

사용자: "검사를 못했는데 왜 통과를 해"

- `verify` 는 호출이 실패하면 `verify_failed` 로 적고 통과시키지 않는다 (그대로 둔다)
- `check_photo` 는 실패하면 `valid=True` 로 친다 (`checks.py` 의 `validate_result`, `detector.check_photo` 안의 예외 처리). "확인 못 함" 으로 남기게 바꾼다
- 확인 못 함이어도 다시 만들지 않는다. 결과는 보여 주되 판매자에게 "잘렸는지 확인하지 못했어요" 라고 알린다 (Claude 제안)
- `verify` 는 새 계획(`verify-product-tasks.ko.md`)에서 원본도 같이 보낸다. 원본은 이미 있으니 동시에 시작하는 데는 문제가 없다
- 끝난 기준: `check_photo` 가 실패한 경우 "확인됨" 으로 나가지 않는 테스트가 있다
