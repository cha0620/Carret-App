# 터미널 작업 지시서 — `read_text` 단계 지우기 (2026-12-23)

> 12-23: 끝남 — [`study/2026-12-23-remove-read-text.md`](../study/2026-12-23-remove-read-text.md). 아래는 시작할 때의 계획이다 (기준 코드 `e99001e`).
> `text_lock` 설정은 남겼지만 이제 읽는 코드가 없다. 아래 "아직 쓴다"는 `presets.text_lock()` 함수 얘기다.

## 왜

- 10-11 에 글자를 판단에서 뺐다 (`text_gate=false`). 그 뒤로 기본 설정에선 이 단계를 지나가지 않는다
- 다시 켜도 앱에선 원래 목적을 못 한다. 읽은 글자를 생성 프롬프트에 붙이려고 만들었는데, 앱이 쓰는 최소 · 세트 프롬프트
  (`generation.py`, `clean_prompt="set"`)는 그 문장을 버리고 새로 쓴다
- 글자는 대표사진이 아니라 가까이 찍은 실제 사진으로 보여 준다 (12-22, 판매용 이미지와 신뢰용 자료를 나눔)
- 안 쓰는 길이 남아 있어 그래프를 읽을 때 헷갈린다

## 이번에 지울 것

- `graph.py`: `read_text` 노드 · `plan` 과 `read_text` 에서 나가는 길 (운영용 · 테스트용 둘 다).
  테스트용은 `plan` 다음이 바로 `use_provided` 가 된다
- `routing.py`: `_needs_text` · `_route_after_read_text` · `_route_after_plan_dev`.
  `_route_after_plan` 은 `composite` 아니면 `generate`
- `analysis.py`: `read_text`. `detector.read_item_text` 와 그 프롬프트는 다른 곳에서 안 쓰는지 확인하고 지운다
- 단계 이름이 적힌 곳: `RECURSION_LIMIT` 주석, `pipeline/__init__.py`, `eval/view_pipeline.py`,
  `Readme.md` · `Readme.ko.md` · `docs/how-it-works.ko.md` 의 그림
- 테스트: `test_pipeline_scenarios.py` · `test_pipeline_rules.py` · `test_text_gate.py`

## 같이 정리할 것: `composite_reason` (12-23) — 끝남

- 값이 `user_choice` 하나뿐이라 "이유" 라는 이름이 헷갈린다. 판매자가 고른 값 `user_mode` 를 바로 본다
- `plan` 은 `result_name` 만 돌려준다
- `_route_after_plan` 은 `user_mode == "composite"` 면 `composite`, 아니면 `generate`
- DB 칸과 기록은 남긴다. 옛 결과에 `wear_heavy` 같은 기록이 있다. `composite()` 가 값이 없으면 `user_choice` 로 채우므로 새 기록도 그대로다

## 남길 것

- `text_level`: 글자 가까이 찍은 사진 요청(`detail_requests`)이 쓰고, 평가 데이터의 정답 칸이기도 하다
- `item_texts` · `text_lock` · `text_gate`: `analyze` 와 `verify`, 옛 프롬프트 경로(eval)가 아직 쓴다. 아래 결정 뒤에 정리한다

## 하지 않는 것 (따로)

- `analyze` 가 글자까지 읽는 부분을 프롬프트에서 빼기. 프롬프트가 바뀌므로 분석 정확도를 다시 재야 한다 (유료, 허락 받고)

## 사용자가 정할 것

- `verify` 에서 큰 글자 마크를 다시 검사할지. 지금은 `text_gate=false` 라 PS5 제목 로고 같은 큰 글자도 빠진다 (10-12 §17-2).
  정하기 전에는 `verify` 를 건드리지 않는다

## 끝난 기준

- 운영용 그래프에서 길이 갈리는 곳이 5군데에서 4군데로 준다 (`plan` · `validate_result` · `verify` · `composite`)
- 기본 설정에서 고치기 전과 후에 지나가는 단계 순서가 같다 (기본 설정으로 돌린 시나리오 테스트)
- `pytest test/software/unit` 통과. 유료 호출 없음
