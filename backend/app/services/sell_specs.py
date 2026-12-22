"""물건 종류별 하자용 면 · 물어볼 사실 (12-22) — 사용자가 고치는 표. 규칙은 sell_ledger.py 에 있다.

표의 원본은 docs/sell-assistant-tasks.ko.md "하자용 면". 구도용 사진은 여기 없다 — 고른 정답 구도의 needs 에서 나온다.
faces  (key, 이름, ★ 꼭 받기, 찍는 법)
facts  아래 FACTS 의 key. 끝에 "?" 를 붙이면 선택 (조르지 않는다)
ref    style_refs.json 의 items 에 있는 말 — 이 종류의 정답 구도를 찾는 데 쓴다
"""

SCREEN = ("screen", "켜진 화면", True, "화면을 켜고 전체가 보이게 정면에서 찍어 주세요")

# free: 버튼에 없는 값도 직접 적을 수 있다
# read: AI 가 사진에서 읽어 제안해도 되는 사실 (라벨 · 설정 화면에 글자로 있는 것만)
FACTS = {
    "name": {"label": "상품 이름", "ask": "브랜드와 상품 이름을 알려 주세요", "can_unknown": True, "read": True},
    "title": {"label": "제목", "ask": "제목을 알려 주세요 (지은이 · 가수도 있으면 좋아요)", "read": True},
    "model": {"label": "모델", "ask": "어떤 모델인가요?", "read": True},
    "storage": {"label": "용량", "ask": "저장 용량은 얼마인가요?", "options": ["64GB", "128GB", "256GB", "512GB", "1TB"], "free": True,
                "can_unknown": True, "read": True},
    "spec": {"label": "사양", "ask": "사양을 알려 주세요 (CPU · 메모리 · 저장 용량)", "can_unknown": True, "read": True},
    "power": {"label": "작동", "ask": "전원이 켜지고 정상으로 작동하나요?", "options": ["정상 작동", "켜지지만 문제 있음", "안 켜짐"]},
    "ride": {"label": "작동", "ask": "브레이크와 변속이 정상으로 작동하나요?", "options": ["정상 작동", "문제 있음"], "can_unknown": True},
    "run": {"label": "작동", "ask": "시계가 정상으로 가나요?", "options": ["정상 작동", "멈춤 · 문제 있음"], "can_unknown": True},
    "battery": {"label": "배터리 성능", "options": ["좋음", "보통", "빨리 닳음"], "can_unknown": True, "read": True,
                "ask": "배터리는 어떤가요? 성능 최대치(%)를 알면 숫자로 적어 주세요"},
    "repair": {"label": "수리 이력", "ask": "수리하거나 배터리를 바꾼 적이 있나요?", "options": ["없음", "있음"], "can_unknown": True},
    "size": {"label": "사이즈", "ask": "사이즈가 어떻게 되나요?", "can_unknown": True, "read": True},
    "dims": {"label": "크기", "ask": "크기가 어느 정도인가요? (예: 높이 30cm)", "can_unknown": True, "read": True},
    "frame": {"label": "프레임 크기", "ask": "프레임 크기를 알려 주세요", "can_unknown": True, "read": True},
    "wear": {"label": "사용 정도", "ask": "얼마나 쓰셨나요?", "options": ["새것", "몇 번 안 씀", "자주 씀"]},
    "notes": {"label": "필기", "ask": "안쪽에 필기나 밑줄이 있나요?", "options": ["없음", "있음"], "can_unknown": True},
    "washed": {"label": "세탁", "ask": "세탁한 적이 있나요?", "options": ["세탁함", "세탁 안 함"], "can_unknown": True},
    "parts": {"label": "구성품", "ask": "같이 드리는 구성품을 알려 주세요 (없으면 본체만)"},
}

KINDS = {
    "shoes": {"label": "신발", "ref": "신발", "facts": ["name", "size", "wear"], "faces": [
        ("sole", "밑창", True, "신발을 뒤집어 두 짝 밑창이 다 보이게 찍어 주세요"),
        ("heel", "뒤꿈치", True, "두 짝 뒤꿈치가 보이게 뒤에서 찍어 주세요"),
        ("inside", "안쪽", False, "위에서 안쪽 깔창이 보이게 찍어 주세요")]},
    "phone": {"label": "스마트폰", "ref": "스마트폰", "facts": ["model", "storage", "power", "battery", "repair", "parts?"], "faces": [
        SCREEN, ("side", "옆면과 모서리", True, "옆면과 모서리가 보이게 비스듬히 가까이 찍어 주세요")]},
    "laptop": {"label": "노트북", "ref": "노트북", "facts": ["model", "spec", "power", "battery"], "faces": [
        ("lid", "상판", True, "덮은 상태로 상판 전체가 보이게 찍어 주세요"), SCREEN,
        ("bottom", "바닥", False, "뒤집어서 바닥 전체가 보이게 찍어 주세요")]},
    "headphones": {"label": "헤드폰", "ref": "헤드폰", "facts": ["model", "power", "parts"], "faces": [
        ("pads", "이어패드", True, "귀에 닿는 이어패드 양쪽이 보이게 찍어 주세요"),
        ("hinge", "접히는 부분", False, "접히는 부분을 가까이 찍어 주세요")]},
    "switch": {"label": "닌텐도 스위치", "ref": "스위치", "facts": ["model", "power", "parts"], "faces": [
        SCREEN, ("back", "뒷면", False, "뒷면 전체가 보이게 찍어 주세요"),
        ("sticks", "스틱", False, "조이콘 스틱을 가까이 찍어 주세요")]},
    "watch": {"label": "손목시계", "ref": "시계", "facts": ["model", "run"], "faces": [
        ("caseback", "뒷판", True, "시계를 뒤집어 뒷판이 보이게 찍어 주세요"),
        ("band", "밴드", False, "밴드 전체가 보이게 찍어 주세요"),
        ("buckle", "버클", False, "버클을 가까이 찍어 주세요")]},
    "coat": {"label": "코트", "ref": "코트", "facts": ["name", "size", "wear"], "faces": [
        ("back", "뒷면", True, "뒷면 전체가 보이게 찍어 주세요"),
        ("cuffs", "소매와 목", False, "소매 끝과 목 부분을 가까이 찍어 주세요"),
        ("care", "케어 라벨", False, "안쪽 케어 라벨의 글자가 읽히게 찍어 주세요")]},
    "top": {"label": "상의", "ref": "셔츠", "facts": ["name", "size", "wear"], "faces": [
        ("back", "뒷면", True, "뒷면 전체가 보이게 찍어 주세요"),
        ("cuffs", "소매와 목", False, "소매 끝과 목 부분을 가까이 찍어 주세요"),
        ("care", "케어 라벨", False, "안쪽 케어 라벨의 글자가 읽히게 찍어 주세요")]},
    "book": {"label": "책", "ref": "책", "facts": ["title", "notes"], "faces": [
        ("cover_back", "뒤표지", True, "뒤표지 전체가 보이게 찍어 주세요"),
        ("corners", "모서리", False, "모서리를 가까이 찍어 주세요"),
        ("pages", "안쪽 필기", False, "필기가 있으면 그 쪽을 펼쳐 찍어 주세요")]},
    "album": {"label": "음반", "ref": "앨범", "facts": ["title", "parts"], "faces": [
        ("back", "뒷면", True, "케이스 뒷면 전체가 보이게 찍어 주세요"),
        ("disc", "디스크", False, "디스크 읽는 면이 보이게 찍어 주세요")]},
    "doll": {"label": "인형", "ref": "인형", "facts": ["name", "dims", "washed"], "faces": [
        ("back", "뒷면", True, "뒷면 전체가 보이게 찍어 주세요"),
        ("tag", "라벨", False, "붙어 있는 라벨이 읽히게 찍어 주세요")]},
    "bike": {"label": "자전거", "ref": "자전거", "facts": ["model", "frame", "ride"], "faces": [
        ("other_side", "반대쪽 옆면", True, "체인 반대쪽 옆면 전체가 보이게 찍어 주세요"),
        ("drivetrain", "구동계", False, "체인과 기어를 가까이 찍어 주세요")]},
}
