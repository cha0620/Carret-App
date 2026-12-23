"""판매자 요청(놓는 방법 · 구도, 10-12)을 생성 프롬프트에 붙이는 위치."""
from app.services.pipeline.generation import ARRANGE_NOTE, _with_arrange


def test_with_arrange_appends_at_end():
    assert _with_arrange("Base.", "upright") == "Base." + ARRANGE_NOTE.format(arrange="upright")
