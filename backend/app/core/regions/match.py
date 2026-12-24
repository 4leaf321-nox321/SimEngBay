"""좌표 지문 ↔ Mechanical 면 짝짓기.

## 계약 (CompCore `core/recipe/topology.py` 가 정본)

    { "units": "mm",
      "bodies":  [{ "name", "step_product", "volume", "centroid", "bbox" }],
      "regions": { "<이름>": [{ "centroid", "area", "normal"? , "radius"?, "axis"?,
                                 "axis_at"? }] },
      "unresolved": ["<CAD 가 못 푼 이름>"] }

## 평면과 원통을 다르게 잰다 — **다르게 어긋나기 때문이다**

실측(2026-09-23, 지름 12 반쪽 구멍):

| | CAD 가 적은 중심 | Mechanical 이 내는 중심 | 어긋남 |
| --- | --- | --- | --- |
| 온전한 구멍 | 축 위 (경계상자 중심) | 축 위 (넓이 무게중심) | 0.000 |
| **모서리에 걸친 반쪽 구멍** | 축에서 3.000 (= r/2) | 축에서 3.817 (= 2r/π) | **0.817** |

둘 다 남은 면 쪽으로 치우치지만 **치우친 양이 다르다.** 평면에 쓰는 좁은 허용오차(모델 크기의
0.2%)로 원통을 재면 반쪽 구멍이 통째로 안 잡히고, 반대로 원통 허용오차로 평면을 재면 나란한
면 둘이 서로 바뀐다. 그래서 **원통은 반지름을 먼저 맞추고 중심은 반지름에 견주어** 본다.

CompCore faeede1(2026-11-01)부터 곡면의 중심도 넓이 무게중심이라 위 어긋남이 0 이 됐다. 그 전에
내보낸 폴더가 있으므로 원통의 넉넉한 허용오차는 그대로 둔다.

**반지름이 없는 곡면**(원뿔 · 토러스)은 `axis` 로 곡면인 줄 안다(faeede1 부터 원뿔에도
실린다). 반지름으로 거를 수 없어 평면처럼 중심 · 넓이로 좁게 본다 — 중심이 넓이 무게중심이라
그럴 수 있다.

## 못 찾으면 **즉시 실패한다**

조용히 빼면 구속 없는 해석이 끝까지 돌고, 결과는 0 Hz 여섯 개를 달고 나온다 — 그것을 사람은
「해석이 됐다」 로 읽는다. CompCore 도 같은 이유로 못 푼 이름을 `unresolved` 에 남긴다.

## 모서리는 **중점과 길이**로 짝짓는다 (2026-12-25)

지문은 `{midpoint, length, radius?}` 다(mm — 면 지문과 같은 `length_units.regions`). 부르는
쪽이 형상의 모서리(`EdgeRecord`)를 주면 짝짓고, 안 주면 전처럼 「면 그룹만」 으로 막는다.
허용오차는 면과 같은 규칙(모델 크기의 0.2 % · 적어도 0.5 mm, 길이 5 %)인데,
**짧은 모서리는 그 길이의 1/4 안으로 더 좁힌다** — 0.5 mm 떨어진 이웃 모서리로 새지 않게.
닫힌 모서리(구멍 둘레)와 굽은 모서리는 중점이 이음매 · 매개변수에 달려 있어
「지문의 중점이 그 선 위에 있나」 로 잰다.

면과 다른 점이 하나 더 있다: **똑같이 맞는 모서리가 둘이면 고르지 않고 멈춘다**
(`AMBIGUOUS_GAP`). 면은 법선 · 파트가 가르지만, 모서리는 맞닿은 두 판의 것이
중점 · 길이까지 같을 수 있다.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

#: 평면의 중심이 이만큼 안에 들어와야 한다 — 모델 크기(경계상자 대각선) 대비 비율.
#: 두 면이 이보다 가까이 나란히 있는 형상은 애초에 사람이 구별해 주어야 한다.
PLANE_TOLERANCE_RATIO = 0.002
#: 그래도 이보다는 넓게 본다(mm). 작은 부품에서 비율만 쓰면 부동소수 오차에도 안 걸린다.
PLANE_TOLERANCE_MIN = 0.5

#: 원통의 중심은 **반지름에 견주어** 본다(위 표). 반쪽 구멍의 어긋남이 0.14r 였으니 넉넉하다.
CYLINDER_TOLERANCE_RATIO = 0.5
#: 반지름은 좁게 — 이것이 구멍을 가르는 가장 강한 열쇠다.
RADIUS_TOLERANCE = 0.02

#: 법선 사이 각(도). 나란한 면을 가르는 데 쓴다 — 앞뒤가 뒤집힌 것(180도)은 다른 면이다.
NORMAL_TOLERANCE_DEGREES = 15.0

#: 넓이는 **얼마나 다른가**만 본다. 반쪽 구멍처럼 면이 잘리면 절반이 되므로 원통에는 안 쓴다.
AREA_TOLERANCE_RATIO = 0.05


@dataclass(frozen=True)
class FaceRecord:
    """Mechanical 이 내는 면 하나.

    **코어는 Ansys 를 모른다** — 부르는 쪽이 이 모양으로 옮겨 준다.
    """

    id: int
    centroid: tuple[float, float, float]
    area: float
    surface: str = ""
    normal: tuple[float, float, float] | None = None
    radius: float | None = None
    axis: tuple[float, float, float] | None = None
    """회전축의 방향(있으면). **CAD 가 곡면 지문에 `axis` 를 함께 보내므로**, 반지름과 중심이
    같은데 축이 다른 면을 가려낼 수 있다 — 지금은 메시에서 되맞추는 쪽만 이 값을 채운다."""
    body: str = ""
    """이 면이 속한 **CAD 파트 이름**(바디 짝짓기로 안 것 — 모르면 빈 글자). 조립의 지문에는
    `body` 가 붙는다 — 구멍에 같은 지름의 핀이 끼면 구멍면과 핀 옆면이 중심 · 반지름 · 축까지
    같아, 파트를 안 보면 구멍면 자리에 핀 옆면을 집는다(2026-10-08, CompCore 핀 베어링)."""

    @property
    def is_cylinder(self) -> bool:
        """**곡면인가**(평면이 아닌가). 이름이 옛것이라 원통만 가리키는 것처럼 보이지만, 구 ·
        원뿔도 포함한다 — 평면 지문이 곡면에 붙는 것을 막는 것이 이 값의 일이다."""
        # **이름은 붙여 쓴 것일 수 있다** — Mechanical 은 `GeoSurfaceTypeCylinder` 처럼 준다.
        # 단어로 쪼개면 그 이름이 안 걸리고, 반지름이 0 인 면에서 곡면 판정이 깨진다.
        name = self.surface.lower()
        return (
            any(kind in name for kind in ("cylinder", "sphere", "cone", "torus"))
            or (self.radius or 0) > 0
        )


#: 두 모서리의 거리가 이만큼(mm) 안에서 같으면 어느 쪽인지 가를 수 없다 — 지문이 소수 셋째
#: 자리까지라 그보다 넉넉한 값이다.
AMBIGUOUS_GAP = 0.01


@dataclass(frozen=True)
class EdgeRecord:
    """형상의 모서리 하나 — 메시(gmsh)나 Mechanical 에서 옮긴다. 길이는 mm."""

    id: int
    midpoint: tuple[float, float, float]
    """길이의 절반 자리."""
    length: float
    points: tuple[tuple[float, float, float], ...] = ()
    """모서리를 따라 차례로 놓인 점들 — 닫힌 · 굽은 모서리를 잴 때 쓴다."""
    radius: float | None = None
    body: str = ""
    """이 모서리가 속한 파트 이름(모르면 빈 글자)."""

    @property
    def straight(self) -> bool:
        """점들이 한 직선 위에 있나(점을 모르면 곧다고 본다)."""
        if len(self.points) < 2:
            return True
        return self.length - math.dist(self.points[0], self.points[-1]) <= 1e-6 * self.length


@dataclass
class MatchFailure:
    """왜 못 찾았나.

    **가장 가까웠던 후보까지 적는다** — 허용오차를 늘릴지 형상을 볼지가 갈린다.
    """

    region: str
    index: int
    reason: str
    wanted: dict[str, Any]
    nearest: dict[str, Any] | None = None


@dataclass
class RegionMatch:
    faces: dict[str, list[int]] = field(default_factory=dict)
    edges: dict[str, list[int]] = field(default_factory=dict)
    """모서리 영역 — `faces` 와 겹치지 않는다(한 영역은 한 종류다)."""
    failures: list[MatchFailure] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.failures


def _distance(a: tuple[float, float, float], b: tuple[float, float, float]) -> float:
    return math.dist(a, b)


def _angle_degrees(a: tuple[float, float, float], b: tuple[float, float, float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    length = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    if length == 0:
        return 180.0
    return math.degrees(math.acos(max(-1.0, min(1.0, dot / length))))


def _triple(value: Any) -> tuple[float, float, float] | None:
    if not isinstance(value, list | tuple) or len(value) != 3:
        return None
    return (float(value[0]), float(value[1]), float(value[2]))


def axis_point(row: dict[str, Any]) -> list[float] | None:
    """회전면 지문의 **축 위의 점**(mm) — `axis_at`(CompCore 5ed967f), 없으면 `centroid`.

    `centroid` 는 경계상자 중심이라 통짜 원통면이면 축 위지만, 반쪽으로 갈린 원통면이면 축에서
    r/2 벗어난다(상용 CAD 의 STEP 이 흔히 그렇게 가른다). 거기를 축으로 삼으면 원통 지지의
    반경 · 접선이 틀어진다. `axis_at` 이 없는 옛 지문은 `centroid` 로 물러선다.
    """
    for key in ("axis_at", "centroid"):
        value = _triple(row.get(key))
        if value is not None:
            return list(value)
    return None


def model_scale(topology: dict[str, Any]) -> float:
    """모델의 크기(경계상자 대각선). 허용오차를 여기에 견준다 — 100mm 부품과 2m 지그에
    같은 mm 값을 쓰면 한쪽은 너무 좁고 한쪽은 너무 넓다."""
    spans: list[float] = []
    for body in topology.get("bodies") or []:
        box = body.get("bbox")
        if not isinstance(box, list) or len(box) != 2:
            continue
        low, high = _triple(box[0]), _triple(box[1])
        if low and high:
            spans.append(math.dist(low, high))
    return max(spans) if spans else 100.0


def _score(wanted: dict[str, Any], face: FaceRecord, scale: float) -> tuple[bool, float, str]:
    """(짝인가, 얼마나 가까운가, 아니라면 왜)."""
    centroid = _triple(wanted.get("centroid"))
    if centroid is None:
        return False, math.inf, "중심 좌표가 없습니다"
    distance = _distance(centroid, face.centroid)

    # **조립이면 파트부터 본다** — 지문이 「어느 파트의 면」 인지 말하고 우리도 그 면의 파트를
    # 알 때만. 한쪽이라도 모르면 자리로만 고른다(전과 같다).
    # 파트 이름은 **받은 그대로** 견준다 — 앞뒤 공백도 이름이다(`bodies.match_bodies`).
    owner = str(wanted.get("body") or "")
    if owner.strip() and face.body and face.body != owner:
        return False, distance, f"다른 파트(「{face.body}」)의 면입니다"

    # **축까지 본다**(둘 다 알 때만). 반지름과 중심이 같은데 축이 다른 면은 다른 면이다 —
    # 구멍 둘이 직각으로 만나는 자리에서 그런 일이 생긴다. 부호는 따지지 않는다(축의 방향은
    # CAD 와 메시에서 뒤집힐 수 있다).
    wanted_axis = _triple(wanted.get("axis"))
    twisted = ""
    if wanted_axis is not None and face.axis is not None:
        angle = _angle_degrees(wanted_axis, face.axis)
        if min(angle, 180 - angle) > NORMAL_TOLERANCE_DEGREES:
            twisted = f"축이 {angle:.0f}도 틀어져 있습니다"

    radius = wanted.get("radius")
    if radius is not None:
        if not face.is_cylinder:
            return False, distance, "원통면이 아닙니다"
        if face.radius is None or abs(face.radius - float(radius)) > RADIUS_TOLERANCE:
            return False, distance, f"반지름이 다릅니다({face.radius} ≠ {radius})"
        # **중심은 반지름에 견주어 본다.** 면이 잘리면 CAD 와 해석이 서로 다르게 치우친다.
        limit = max(CYLINDER_TOLERANCE_RATIO * float(radius), PLANE_TOLERANCE_MIN)
        if distance > limit:
            return (
                False,
                distance,
                f"중심이 {distance:.2f}mm 떨어져 있습니다(한계 {limit:.2f})",
            )
        return not twisted, distance, twisted

    # 축이 있는 지문은 곡면이다(원뿔 · 토러스 — 반지름이 없다).
    if face.is_cylinder and wanted_axis is None:
        return False, distance, "평면이 아닙니다"
    if twisted:
        return False, distance, twisted
    limit = max(PLANE_TOLERANCE_RATIO * scale, PLANE_TOLERANCE_MIN)
    if distance > limit:
        return False, distance, f"중심이 {distance:.2f}mm 떨어져 있습니다(한계 {limit:.2f})"

    normal = _triple(wanted.get("normal"))
    if normal is not None and face.normal is not None:
        angle = _angle_degrees(normal, face.normal)
        if wanted.get("two_sided"):
            # **쉘의 면은 앞뒤가 없다** — 중간면의 법선은 메시마다 어느 쪽으로든 설 수 있다.
            # 원래 겉면의 법선은 「어느 쪽에서 눌렀나」 를 말할 뿐이다(하중이 따로 읽는다).
            angle = min(angle, 180 - angle)
        if angle > NORMAL_TOLERANCE_DEGREES:
            return False, distance, f"법선이 {angle:.0f}도 틀어져 있습니다"

    area = wanted.get("area")
    if area is not None and float(area) > 0:
        ratio = abs(face.area - float(area)) / float(area)
        if ratio > AREA_TOLERANCE_RATIO:
            return False, distance, f"넓이가 {ratio * 100:.0f}% 다릅니다"
    return True, distance, ""


def _on_segment(
    point: tuple[float, float, float],
    first: tuple[float, float, float],
    second: tuple[float, float, float],
) -> float:
    """점에서 선분까지의 거리."""
    along = [b - a for a, b in zip(first, second, strict=True)]
    size = sum(one * one for one in along)
    if size == 0:
        return math.dist(point, first)
    at = sum((p - a) * d for p, a, d in zip(point, first, along, strict=True)) / size
    at = max(0.0, min(1.0, at))
    foot = tuple(a + at * d for a, d in zip(first, along, strict=True))
    return math.dist(point, foot)


def _score_edge(
    wanted: dict[str, Any], edge: EdgeRecord, scale: float
) -> tuple[bool, float, str]:
    """모서리 하나의 (짝인가, 얼마나 가까운가, 아니라면 왜)."""
    middle = _triple(wanted.get("midpoint"))
    if middle is None:
        return False, math.inf, "중점 좌표가 없습니다"
    distance = math.dist(middle, edge.midpoint)
    if not edge.straight:
        distance = min(
            distance,
            *(
                _on_segment(middle, a, b)
                for a, b in zip(edge.points, edge.points[1:], strict=False)
            ),
        )
    owner = str(wanted.get("body") or "")
    if owner.strip() and edge.body and edge.body != owner:
        return False, distance, f"다른 파트(「{edge.body}」)의 모서리입니다"
    try:
        length = float(wanted.get("length") or 0.0)
    except (TypeError, ValueError):
        length = 0.0
    if length <= 0:
        return False, distance, "길이가 없습니다"
    limit = min(max(PLANE_TOLERANCE_RATIO * scale, PLANE_TOLERANCE_MIN), length / 4)
    radius = wanted.get("radius")
    if radius is not None and not edge.straight:
        # 성긴 메시의 점들은 호를 현으로 깎는다 — 그 활꼴 높이만큼은 우리가 만든 어긋남이다.
        chord = max(
            math.dist(a, b) for a, b in zip(edge.points, edge.points[1:], strict=False)
        )
        half = min(chord / 2, float(radius))
        limit += float(radius) - math.sqrt(float(radius) ** 2 - half**2)
    if distance > limit:
        return False, distance, f"중점이 {distance:.2f}mm 떨어져 있습니다(한계 {limit:.2f})"
    ratio = abs(edge.length - length) / length
    if ratio > AREA_TOLERANCE_RATIO:
        return False, distance, f"길이가 {ratio * 100:.0f}% 다릅니다"
    if (
        radius is not None
        and edge.radius is not None
        and abs(edge.radius - float(radius)) > max(RADIUS_TOLERANCE, 0.01 * float(radius))
    ):
        return False, distance, f"반지름이 다릅니다({edge.radius:g} ≠ {radius})"
    return True, distance, ""


def is_edge(row: Any) -> bool:
    """모서리 지문인가."""
    return isinstance(row, dict) and "midpoint" in row


def _match_edges(
    name: str,
    rows: list[Any],
    edges: list[EdgeRecord],
    scale: float,
    result: RegionMatch,
    *,
    coincident: bool,
) -> None:
    """모서리 영역 하나 — 지문마다 모서리 하나. 한 면이 모서리 여럿으로 나뉘었으면 지문도
    그만큼 온다. **같은 지문이 두 번 오면 한 번만 센다** — 판의 윗면 모서리와 아랫면 모서리를
    함께 고르면 중간면에서는 같은 모서리다."""
    found: list[int] = []
    seen: set[tuple[Any, ...]] = set()
    for index, wanted in enumerate(rows):
        if not is_edge(wanted):
            result.failures.append(
                MatchFailure(name, index, "모서리와 면이 한 그룹에 섞여 있습니다", {})
            )
            continue
        key = (str(wanted.get("midpoint")), wanted.get("length"), wanted.get("body"))
        if key in seen:
            continue
        seen.add(key)
        hits: list[tuple[float, EdgeRecord]] = []
        nearest: tuple[float, EdgeRecord, str] | None = None
        for edge in edges:
            if edge.id in found:
                continue
            ok, distance, why = _score_edge(wanted, edge, scale)
            if ok:
                hits.append((distance, edge))
            elif nearest is None or distance < nearest[0]:
                nearest = (distance, edge, why)
        hits.sort(key=lambda pair: pair[0])
        same = [edge for distance, edge in hits if distance - hits[0][0] <= AMBIGUOUS_GAP]
        if same and (len(same) == 1 or coincident):
            found += [edge.id for edge in same]
            continue
        if same:
            gap, close = hits[0]
            reason = f"중점 · 길이가 같은 모서리가 {len(same)}개라 가를 수 없습니다"
        elif nearest is not None:
            gap, close, reason = nearest
        else:
            result.failures.append(MatchFailure(name, index, "후보 모서리가 없습니다", {}))
            continue
        result.failures.append(
            MatchFailure(
                region=name,
                index=index,
                reason=reason,
                wanted=dict(wanted),
                nearest={
                    "id": close.id,
                    "midpoint": list(close.midpoint),
                    "length": close.length,
                    "distance": round(gap, 3),
                },
            )
        )
    if found:
        result.edges[name] = found


def not_a_face(rows: list[Any]) -> str:
    """면이 아닌 지문이면 그 종류 이름. 면이면 빈 글자.

    CAD 의 선택 그룹은 면 · 엣지 · 점 · 바디를 담을 수 있고(CompCore 3장), 지문의 모양이 종류
    마다 다르다 — 엣지는 `midpoint` · `length`, 점은 `point`, 바디는 `volume` 이다. 매처는
    면과, 모서리를 받은 자리에서는 모서리를 안다(`match_regions(edges=…)`).
    조건 읽기(`conditions.read`)도 이것으로 막는다 — 미리보기와 모델링이 같은 말을 해야 한다.
    """
    first = rows[0] if rows and isinstance(rows[0], dict) else {}
    if "volume" in first:
        # 바디 그룹 — CompCore 가 그 바디의 `bodies[]` 줄을 그대로 싣는다(2f402f2). 중심이
        # 있어 면처럼 보이지만 면이 아니다. 볼트 예압만 바디를 받는다(`conditions.read`).
        return "바디(body)"
    if "centroid" in first:
        return ""
    if "midpoint" in first:
        return "엣지(edge)"
    if "point" in first:
        return "점(vertex)"
    return ""


def match_regions(
    topology: dict[str, Any],
    faces: list[FaceRecord],
    *,
    wanted_regions: list[str] | None = None,
    edges: list[EdgeRecord] | None = None,
    coincident_edges: bool = False,
) -> RegionMatch:
    """`topology.json` 의 영역들을 형상의 면 번호로 푼다.

    `edges` 를 주면 **모서리 지문의 영역**도 푼다(`RegionMatch.edges`) — 안 주면 모서리를
    못 쓰는 자리(접촉 · 볼트 · 법선 지지)라 「면 그룹만」 으로 막는다. `coincident_edges` 는
    같은 자리의 모서리가 여럿이면 다 집는다 — 요소 크기처럼 다 받아도 되는 데만 쓴다.

    `wanted_regions` 를 주면 **그것만** 푼다 — 스펙이 쓰지도 않는 영역이 안 풀렸다고 해석을
    막을 이유는 없다.
    """
    result = RegionMatch()
    regions: dict[str, Any] = topology.get("regions") or {}
    unresolved_by_cad: set[str] = set(topology.get("unresolved") or [])
    scale = model_scale(topology)

    for name in wanted_regions if wanted_regions is not None else list(regions):
        # **집은 면은 영역 안에서만 다시 안 쓴다.** 영역끼리는 겹칠 수 있다 — CAD 의 선택
        # 그룹은 사람이 짓는 것이라 같은 면이 두 조건에 들어가는 일이 정상이다(고정면이
        # 접촉면이기도 한 자리). 전역으로 막으면 **뒤에 오는 영역이 애먼 이유로 실패한다.**
        taken: set[int] = set()
        if name in unresolved_by_cad:
            # CAD 가 이미 못 풀었다고 적어 보냈다. 그 이름으로는 형상에 자리가 없다.
            result.failures.append(
                MatchFailure(name, 0, "CAD 가 이 영역을 풀지 못했습니다(unresolved)", {})
            )
            continue
        wanted_faces = regions.get(name)
        if not wanted_faces:
            result.failures.append(
                MatchFailure(name, 0, "topology.json 에 없는 영역입니다", {})
            )
            continue

        if edges is not None and any(is_edge(one) for one in wanted_faces):
            _match_edges(name, wanted_faces, edges, scale, result, coincident=coincident_edges)
            continue

        kind = not_a_face(wanted_faces)
        if kind:
            # **면 아닌 그룹은 짝짓지 않는다 — 그리고 그 이유를 그대로 말한다.** 그냥 두면
            # 「중심 좌표가 없습니다」 가 나가고, 사람은 CAD 가 면을 잘못 냈다고 읽는다.
            result.failures.append(
                MatchFailure(
                    name,
                    0,
                    f"{kind} 그룹입니다 — 지금은 면 그룹만 걸 수 있습니다",
                    {},
                )
            )
            continue

        found: list[int] = []
        for index, wanted in enumerate(wanted_faces):
            best: tuple[float, FaceRecord] | None = None
            nearest: tuple[float, FaceRecord, str] | None = None
            for face in faces:
                if face.id in taken:
                    continue
                ok, distance, why = _score(wanted, face, scale)
                if ok and (best is None or distance < best[0]):
                    best = (distance, face)
                if not ok and (nearest is None or distance < nearest[0]):
                    nearest = (distance, face, why)
            if best is None:
                result.failures.append(
                    MatchFailure(
                        region=name,
                        index=index,
                        reason=nearest[2] if nearest else "후보가 없습니다",
                        wanted=dict(wanted),
                        nearest=(
                            {
                                "id": nearest[1].id,
                                "centroid": list(nearest[1].centroid),
                                "area": nearest[1].area,
                                "distance": round(nearest[0], 3),
                            }
                            if nearest
                            else None
                        ),
                    )
                )
                continue
            taken.add(best[1].id)
            found.append(best[1].id)
        if found:
            result.faces[name] = found
    return result
