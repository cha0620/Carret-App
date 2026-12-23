"""갈림길 — 생성할지 · 배경 교체할지 (plan 과 라우팅 함수)."""
import logging

from app.services.pipeline.state import State, _result_name

logger = logging.getLogger("carret.pipeline")


def plan(s: State) -> dict:
    """analyze 다음 갈림길. result_name 을 여기서 정해 두면 generate 를
    건너뛰는 경로(바로 composite)에서도 저장 이름이 있다."""
    out = {"result_name": _result_name(s)}
    if s.get("provided_result") is not None:
        return out   # dev 그래프 — 배경 교체로 가지 않는다 (inspect 에 엉뚱한 사유가 남지 않게)
    # 10-11 사용자: 생성 전에 배경 교체로 보내던 판단(잘림 · 겹침 · 여러 개 · 사용감 · 문서 · 내부 · 분석 실패 · 글자)은
    # 지웠다 — 먼저 생성해 보고 얼마나 깨지는지 보고 정한다. 사진 쪽 확인은 "정답 구도를 만들 사진이 다 있나"(사진 검토 fit)만.
    # 배경 교체는 판매자가 [배경만 바꾸기]를 골랐을 때만
    if s.get("user_mode") == "composite":
        logger.info("[plan] 판매자가 배경 교체를 골랐다")
        out["composite_reason"] = "user_choice"
    return out


def _route_after_plan(s: State) -> str:
    """배경 교체(판매자가 골랐을 때) | 생성."""
    return "composite" if s.get("composite_reason") else "generate"
