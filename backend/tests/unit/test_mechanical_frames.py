"""좌표계를 Mechanical 에 세우는 차례 — **회전이 둘 이상이어도 원래 축이 서는가.**

Mechanical 에는 축 벡터를 적는 칸이 없어 회전 변환을 쌓아 좌표계를 세운다. 그 회전은
**움직이는 축으로 쌓인다**(다음 회전은 앞 회전이 돌려 놓은 축을 돈다 — 실측 2026-12-18,
다물체 Mechanical 대조를 탐색하며 찾았다). v0.41.1 까지는 고정축 X → Y → Z 각을
X → Y → Z 차례로 넣어 R = Rx·Ry·Rz 가 섰고, 회전이 둘 이상인 좌표계(볼트 예압 · 좌표계 성분
구속)가 딴 축으로 섰다. 회전 하나짜리는 차례와 상관이 없어 기존 시험이 놓쳤다.

여기서는 Mechanical 없이 그 쌓는 규칙을 흉내 내어 본다 — 진짜 Mechanical 로 보는 시험은
`tests/ansys/test_pipeline.py` 의 `test_여러_번_돌린_좌표계가_원래_축으로_선다`(2026-12-18
실측: 이 차례로 통과, 예전 차례로 넣으면 「두 번 돌린 계」 의 X 축이 (0, 0, 1) 로 서서
모델링에서 멈춘다 — 흉내 낸 규칙과 같다).
"""

from __future__ import annotations

import importlib
import math
import random
from types import SimpleNamespace
from typing import Any

import pytest

from app.core import conditions, units
from app.core.stages import StageFailure

#: `app.core.mechanical` 는 같은 이름의 함수 `build` 를 내놓는다 — 모듈은 이름으로 가져온다.
build = importlib.import_module("app.core.mechanical.build")

Vector = tuple[float, float, float]
Matrix = list[list[float]]


def _rotation(axis: str, degrees: float) -> Matrix:
    c, s = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
    if axis == "X":
        return [[1, 0, 0], [0, c, -s], [0, s, c]]
    if axis == "Y":
        return [[c, 0, s], [0, 1, 0], [-s, 0, c]]
    return [[c, -s, 0], [s, c, 0], [0, 0, 1]]


def _times(a: Matrix, b: Matrix) -> Matrix:
    return [[sum(a[i][k] * b[k][j] for k in range(3)) for j in range(3)] for i in range(3)]


def _moving(steps: list[tuple[str, float]]) -> tuple[Vector, Vector, Vector]:
    """**움직이는 축으로** 쌓은 좌표계의 축 — Mechanical 의 규칙(뒤 회전을 오른쪽에 곱한다)."""
    turned: Matrix = [[1, 0, 0], [0, 1, 0], [0, 0, 1]]
    for axis, angle in steps:
        turned = _times(turned, _rotation(axis, angle))
    x, y, z = ((turned[0][j], turned[1][j], turned[2][j]) for j in range(3))
    return x, y, z


def _frame(name: str, x: Vector, y: Vector, z: Vector) -> conditions.Frame:
    return conditions.Frame(name=name, origin=(1.0, 2.0, 3.0), x_axis=x, y_axis=y, z_axis=z)


def _close(got: Vector, wanted: Vector, tolerance: float = 1e-9) -> bool:
    return max(abs(a - b) for a, b in zip(got, wanted, strict=True)) < tolerance


def _random_frames(count: int) -> list[conditions.Frame]:
    """씨앗을 고정한 아무 방향의 직교 좌표계 — 그람-슈미트로 만든다."""
    draw = random.Random(20261218)
    made = []
    for number in range(count):
        a = [draw.uniform(-1, 1) for _ in range(3)]
        b = [draw.uniform(-1, 1) for _ in range(3)]
        size = math.sqrt(sum(one * one for one in a))
        x = [one / size for one in a]
        dot = sum(p * q for p, q in zip(b, x, strict=True))
        b = [p - dot * q for p, q in zip(b, x, strict=True)]
        size = math.sqrt(sum(one * one for one in b))
        y = [one / size for one in b]
        z = (
            x[1] * y[2] - x[2] * y[1],
            x[2] * y[0] - x[0] * y[2],
            x[0] * y[1] - x[1] * y[0],
        )
        made.append(_frame(f"아무 계 {number}", (x[0], x[1], x[2]), (y[0], y[1], y[2]), z))
    return made


#: 두 번 돌린 좌표계 — Z 가 전역 +X(원통 축이 X 를 따라 누운 구멍). 각은 [90°, 0, 90°].
TWICE = _frame("두 번 돌린 계", (0.0, 1.0, 0.0), (0.0, 0.0, 1.0), (1.0, 0.0, 0.0))
#: 한 번 돌린 좌표계 — 차례와 상관없이 맞는다(그래서 예전 시험이 놓쳤다).
ONCE = _frame("한 번 돌린 계", (0.0, 1.0, 0.0), (-1.0, 0.0, 0.0), (0.0, 0.0, 1.0))
#: 짐벌락 — X 가 전역 -Z 로 눕는다(pitch 90°). 각은 한 쌍으로만 적힌다.
LOCKED = _frame("짐벌락", (0.0, 0.0, -1.0), (0.0, 1.0, 0.0), (1.0, 0.0, 0.0))
#: 반대쪽 짐벌락(pitch -90°)에 롤까지 — 롤 · 요가 한 각으로 합쳐진다.
LOCKED_TURNED = _frame("돌린 짐벌락", (0.0, 0.0, 1.0), (-1.0, 0.0, 0.0), (0.0, -1.0, 0.0))
FRAMES = [TWICE, ONCE, LOCKED, LOCKED_TURNED, *_random_frames(40)]


def test_두_번_돌린_좌표계의_각은_90_0_90() -> None:
    assert conditions.euler_xyz(TWICE) == (90.0, 0.0, 90.0)
    assert conditions.mechanical_rotations(TWICE) == [("Z", 90.0), ("X", 90.0)]
    assert conditions.mechanical_rotations(ONCE) == [("Z", 90.0)]


@pytest.mark.parametrize("frame", FRAMES)
def test_축에서_각으로_갔다가_다시_축으로_온다(frame: conditions.Frame) -> None:
    """`euler_xyz` → `axes_from_angles` 가 원래 축을 돌려준다(짐벌락 포함)."""
    x, y, z = conditions.axes_from_angles(conditions.euler_xyz(frame))
    assert _close(x, frame.x_axis) and _close(y, frame.y_axis) and _close(z, frame.z_axis)


@pytest.mark.parametrize("frame", FRAMES)
def test_Mechanical_에_넣는_차례로_쌓으면_원래_축이_선다(frame: conditions.Frame) -> None:
    x, y, z = _moving(conditions.mechanical_rotations(frame))
    assert _close(x, frame.x_axis) and _close(y, frame.y_axis) and _close(z, frame.z_axis)


def test_예전_차례로_쌓으면_두_번_돌린_좌표계가_딴_축으로_선다() -> None:
    """v0.41.1 까지의 차례(X → Y → Z) — Z 가 전역 +X 여야 하는데 -Y 로 선다."""
    roll, pitch, yaw = conditions.euler_xyz(TWICE)
    old = [(axis, angle) for axis, angle in (("X", roll), ("Y", pitch), ("Z", yaw)) if angle]
    _, _, z = _moving(old)
    assert _close(z, (0.0, -1.0, 0.0))
    assert not _close(z, TWICE.z_axis)


class _FakeCoordinateSystem:
    """Mechanical 좌표계의 흉내 — 회전을 `moving` 이면 움직이는 축(진짜 규칙)으로, 아니면 고정
    축으로 쌓는다. 각은 도로 받고 라디안으로 돌려준다(실측과 같다)."""

    def __init__(self, moving: bool) -> None:
        self.moving = moving
        self.steps: list[list[Any]] = []
        self.Name = ""

    def AddTransformation(self, kind: str, axis: str) -> None:
        assert kind == "Rotation"
        self.steps.append([axis, 0.0])

    def SetTransformationValue(self, index: int, degrees: float) -> None:
        self.steps[index - 1][1] = degrees

    def GetTransformationValue(self, index: int) -> float:
        return math.radians(self.steps[index - 1][1])

    def _axes(self) -> tuple[Vector, Vector, Vector]:
        steps = [(axis, angle) for axis, angle in self.steps]
        return _moving(steps if self.moving else steps[::-1])

    @property
    def XAxis(self) -> Vector:
        return self._axes()[0]

    @property
    def YAxis(self) -> Vector:
        return self._axes()[1]

    @property
    def ZAxis(self) -> Vector:
        return self._axes()[2]


def _fake_mechanical(
    monkeypatch: pytest.MonkeyPatch, moving: bool
) -> tuple[Any, list[_FakeCoordinateSystem]]:
    """`_build_frames` 가 쓰는 전역(`Ansys` · `Quantity`)과 `app` 을 흉내 낸다."""
    made: list[_FakeCoordinateSystem] = []

    def add() -> _FakeCoordinateSystem:
        made.append(_FakeCoordinateSystem(moving))
        return made[-1]

    enums = SimpleNamespace(
        CoordinateSystemAxisType=SimpleNamespace(
            PositiveXAxis="X", PositiveYAxis="Y", PositiveZAxis="Z"
        ),
        TransformationType=SimpleNamespace(Rotation="Rotation"),
    )
    fake_ansys = SimpleNamespace(
        Mechanical=SimpleNamespace(DataModel=SimpleNamespace(Enums=enums))
    )
    monkeypatch.setattr(build, "Ansys", fake_ansys, raising=False)
    monkeypatch.setattr(build, "Quantity", lambda text: text, raising=False)
    app = SimpleNamespace(
        Model=SimpleNamespace(CoordinateSystems=SimpleNamespace(AddCoordinateSystem=add))
    )
    return app, made


def test_좌표계를_Mechanical_의_규칙대로_세운다(monkeypatch: pytest.MonkeyPatch) -> None:
    app, made = _fake_mechanical(monkeypatch, moving=True)
    given = conditions.Conditions(frames=[TWICE, ONCE, LOCKED, *_random_frames(5)])

    built = build._build_frames(app, given, units.MM_N_TONNE)

    assert list(built) == [one.name for one in given.frames]
    for frame, cs in zip(given.frames, made, strict=True):
        assert built[frame.name] is cs and cs.Name == frame.name
        assert _close(cs.XAxis, frame.x_axis) and _close(cs.ZAxis, frame.z_axis)
    assert [axis for axis, _ in made[0].steps] == ["Z", "X"]
    # 원점은 선언된 계의 길이로 적는다(흉내 낸 `Quantity` 는 받은 글을 그대로 돌려준다).
    assert vars(made[0])["OriginX"] == f"1.0 [{units.MM_N_TONNE.length_label}]"


def test_Mechanical_이_딴_축을_세우면_모델링에서_멈춘다(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """회전마다 각을 되읽는 것으로는 차례가 틀린 것을 못 잡는다 — 축을 되읽어 잡는다."""
    app, _ = _fake_mechanical(monkeypatch, moving=False)

    with pytest.raises(StageFailure) as caught:
        build._build_frames(app, conditions.Conditions(frames=[TWICE]), units.MM_N_TONNE)

    assert caught.value.code == "internal"
    assert "「두 번 돌린 계」 의 X 축" in caught.value.message


def test_회전_하나짜리는_어느_규칙으로_쌓아도_선다(monkeypatch: pytest.MonkeyPatch) -> None:
    app, made = _fake_mechanical(monkeypatch, moving=False)

    build._build_frames(app, conditions.Conditions(frames=[ONCE]), units.MM_N_TONNE)

    assert _close(made[0].YAxis, ONCE.y_axis)
