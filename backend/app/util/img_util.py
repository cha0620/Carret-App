# app/services/imageutil.py
import io

import numpy as np
from PIL import Image, ImageOps

from app.core.config import settings

MAX_PIXELS = 60_000_000   # 약 7700x7700 — 휴대폰 사진(최대 2억 화소 모드 제외)은 들어온다


def normalize(data: bytes, max_side: int | None = None) -> bytes:
    """크기 상한 + JPEG 통일. 축소만 하고 확대는 안 함(멱등)."""
    max_side = max_side or settings.image_max_side
    img = Image.open(io.BytesIO(data))
    if img.width * img.height > MAX_PIXELS:   # 작은 파일로 큰 그림을 푸는 압축 폭탄 (10-01 리뷰)
        raise ValueError(f"이미지가 너무 큼: {img.width}x{img.height}")
    # 휴대폰 사진은 픽셀은 누운 채 EXIF 로 회전을 적는다 — JPEG 로 다시 쓰면 EXIF 가 빠지므로 먼저 돌린다
    # (10-01: 여러 각도 업로드가 normalize 를 거치며 세로 사진이 누웠다. 생성은 구도를 유지하니 결과도 누움)
    img = ImageOps.exif_transpose(img)
    img = img.convert("RGB")                 # RGBA/P 모드 → JPEG 안전
    img.thumbnail((max_side, max_side))      # 크면 줄이고, 작으면 그대로
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=settings.image_quality)
    return buf.getvalue()


def trim_bars(data: bytes) -> bytes:
    """화면 캡처의 위아래 검은 여백을 자른다 (12-25: 덩크 — 신발이 작게 들어가 깔창 · 끈이 뭉개졌다).
    위아래에 다 있을 때만 — 그냥 어두운 배경 사진은 그대로 둔다. 아래쪽 홈 막대(가는 흰 줄)는 여백으로 친다."""
    img = Image.open(io.BytesIO(data)).convert("RGB")
    a = np.asarray(img).max(axis=2)
    bar = (a <= 6).mean(axis=1) >= 0.99       # 줄 전체가 완전한 검정 — 느슨하면 검은 배경의 병목처럼 좁은 부분이 잘린다
    content = np.flatnonzero(~bar)
    if not len(content):
        return data
    top, bottom = int(content[0]), int(content[-1]) + 1
    h = img.height
    # 여백 안의 가는 줄(홈 막대)은 건너뛴다 — 끝에서 가장 가까운 "두꺼운" 내용까지
    thick = [r for r in np.split(content, np.flatnonzero(np.diff(content) > 1) + 1) if len(r) > h * 0.02]
    if thick:
        top, bottom = int(thick[0][0]), int(thick[-1][-1]) + 1
    if top < h * 0.05 or h - bottom < h * 0.05 or bottom - top < h * 0.2:
        return data
    buf = io.BytesIO()
    img.crop((0, top, img.width, bottom)).save(buf, format="JPEG", quality=95)
    return buf.getvalue()
