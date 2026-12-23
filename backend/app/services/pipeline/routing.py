"""갈림길 — 생성할지 · 배경 교체할지 (plan 과 라우팅 함수)."""
from app.services.pipeline.state import State, _result_name


def plan(s: State) -> dict:
    """analyze 다음 갈림길. result_name 을 여기서 정해 두면 generate 를
    건너뛰는 경로(바로 composite)에서도 저장 이름이 있다."""
    # 10-11 사용자: 생성 전에 배경 교체로 보내던 판단(잘림 · 겹침 · 여러 개 · 사용감 · 문서 · 내부 · 분석 실패 · 글자)은
    # 지웠다 — 먼저 생성해 보고 얼마나 깨지는지 보고 정한다. 사진 쪽 확인은 "정답 구도를 만들 사진이 다 있나"(사진 검토 fit)만.
    return {"result_name": _result_name(s)}


def _route_after_plan(s: State) -> str:
    """배경 교체(판매자가 골랐을 때) | 생성."""
    return "composite" if s.get("user_mode") == "composite" else "generate"
