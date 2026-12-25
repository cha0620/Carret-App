"""img_util — 화면 캡처의 검은 여백 자르기 (12-25)."""
import io

import numpy as np
from PIL import Image

from app.util.img_util import trim_bars


def _jpg(a: np.ndarray) -> bytes:
    b = io.BytesIO()
    Image.fromarray(a).save(b, format="JPEG", quality=95)
    return b.getvalue()


def _size(b: bytes) -> tuple[int, int]:
    return Image.open(io.BytesIO(b)).size


def test_trim_bars_cuts_screenshot_bars_and_home_indicator():
    a = np.zeros((1000, 400, 3), np.uint8)
    a[200:800] = 150
    a[960:966, 80:320] = 255          # 아래쪽 홈 막대
    w, h = _size(trim_bars(_jpg(a)))
    assert w == 400 and 590 <= h <= 620


def test_trim_bars_keeps_dark_photo_and_one_sided_black():
    dark = np.full((1000, 400, 3), 12, np.uint8)      # 어두운 배경은 완전한 검정이 아니다
    dark[400:600, 100:300] = 180
    one = np.full((1000, 400, 3), 150, np.uint8)
    one[:200] = 0                                       # 위쪽만 검정 — 여백이라 단정하지 않는다
    for a in (dark, one):
        b = _jpg(a)
        assert trim_bars(b) is b


def test_trim_bars_keeps_narrow_part_on_black_background():
    """완전히 검은 배경의 병 — 좁은 목이 여백으로 잘리지 않는다 (12-25 테스트 점검)."""
    a = np.zeros((1000, 600, 3), np.uint8)
    a[100:400, 250:350] = 180         # 목
    a[400:900, 130:470] = 180         # 몸통
    assert _size(trim_bars(_jpg(a)))[1] >= 790
