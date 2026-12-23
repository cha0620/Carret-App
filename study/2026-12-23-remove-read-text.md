# 2026-12-23 — 안 쓰는 글자 읽기(`read_text`) 단계 지우기

1. 왜 · 무엇을 지웠나
2. 기본 동작이 그대로인지 어떻게 확인했나
3. 남긴 것 · 남은 일

지시서는 [`docs/remove-read-text-tasks.ko.md`](../docs/remove-read-text-tasks.ko.md). 유료 호출은 하지 않았다.

## 1. 왜 · 무엇을 지웠나

10-11 에 글자를 판단에서 뺀(`text_gate=false`) 뒤로 기본 설정에선 지나가지 않던 단계다. 다시 켜도 앱이 쓰는 최소 · 세트 프롬프트는
읽은 글자를 버려서 원래 목적을 못 한다. 글자는 가까이 찍은 실제 사진으로 보여 준다 (12-22).

- 그래프: `read_text` 노드, 거기로 가고 나오는 길. 운영 그래프에서 길이 갈리는 곳이 5군데 → 4군데
  (`plan` · `validate_result` · `verify` · `composite`). dev 그래프는 `plan` 다음이 바로 `use_provided`
- 호출: `detector.read_item_text` 와 `item_text` 프롬프트. 다른 곳에서 안 쓰는 것을 확인하고 지웠다.
  Langfuse 에 등록된 `item_text` 는 건드리지 않았다 (배포된 옛 서버가 쓸 수 있다)
- 지시서에 없던 것 하나: eval 보고서(`report.py`)가 글자 수준이 simple 이면 실제로 읽지 않았어도 경로에 "글자 읽기"라고 적었다 → 지웠다.
  10-11 전 실행의 보고서를 다시 만들어도 이제 안 나온다

지운 프롬프트(`item_text`) 요지: "물건 표면의 글자만 읽는다. 배경 · 옷 · 가격표 · 워터마크는 뺀다. 보이는 그대로 옮기고 맞춤법이나
브랜드 이름으로 고치지 않는다. 못 읽는 글자는 ?. 줄마다 한 항목, 글자와 위치를 JSON 으로."

## 2. 기본 동작이 그대로인지 어떻게 확인했나

기본 설정에서 지나가는 단계 순서를 테스트로 먼저 적고(`test_default_step_order*`), **지우기 전 코드로 통과시킨 다음** 지웠다.
전체 유닛 테스트 906개 통과. 글자 수준 셋(`none` · `simple` · `dense`) × 운영 · dev, 그리고 배경 교체. 지운 뒤에도 같은 순서로 통과한다.

리뷰(reviewer) · 테스트 점검(tester): 막을 결함은 없었다.

| 지적 | 조치 |
|---|---|
| `text_gate` 를 켜고 글자 목록이 없는 옛 분석을 쓰면 글자 검사가 조용히 빠진다 (전에는 `read_text` 가 채움) | 기본 설정과 무관 — 설정 주석에 한계를 적음 |
| 지시서가 아직 "코드는 바꾸지 않았다" · `text_lock` 은 "아직 쓴다" | 끝남 표시 |
| 이름과 내용이 다른 테스트 둘 · `lessons.ko.md` 의 "글자 읽기" | 고침 |
| 안 쓰는 테스트 도우미 · 10-11 전 동작을 적은 옛 주석과 `how-it-works` 한 줄 · `test_dev_replay` 가 설정에 따라 실제 모델을 부를 수 있음 | 원래 있던 것이라 이번엔 안 고침 (§3) |
| 옛 분석(글자 목록 없음)으로도 끝까지 가나 | 있는 테스트가 이미 덮음 — 추가 안 함 |

## 3. 남긴 것 · 남은 일

- `text_level` · `item_texts` · `text_gate` 는 `analyze` 와 `verify`, 글자 근접 사진 요청이 아직 쓴다
- `text_lock` 설정은 지시서대로 남겼지만, 이제 읽는 코드가 없다
- [ ] (사용자) `verify` 에서 큰 글자 마크를 다시 검사할지. 정해지면 `text_lock` · `text_gate` 도 같이 정리
- [ ] (사용자 · 유료) 여러 각도 + 선 그림 비교 — [`docs/multi-view-sketch-tasks.ko.md`](../docs/multi-view-sketch-tasks.ko.md).
  신발 사진 3장 · 선 그림 · 합격선을 먼저 정해야 한다
- [ ] 10-11 전 동작("배경 교체로 보낸다")을 적은 주석 고치기 — `analysis.py` · `detector.py` · `checks.py` · `config.py`, `how-it-works.ko.md` 2-5 근처
- [ ] `test_dev_replay.py`: `TEXT_GATE` · `VERIFY_COMBINED` 를 켠 환경에선 실제 모델을 부른다 — 설정을 고정하기
