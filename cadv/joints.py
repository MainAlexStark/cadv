"""Соединения: крепёж описан строкой «что с чем и чем», а не отдельными винтами с координатами.

    assembly.bolt("M5", "FRZ-X-01", "HGH20CA", count=16)      # от головки к резьбе
    assembly.bolt("M6x40", "Рельс*", "FRZ-Z-02", "FRZ-Z-01", nut=True)

Оси винтов cadv находит сам по соосным отверстиям перечисленных деталей, подбирает длину и проверяет:
отверстие есть в каждой детали, оси совпадают, диаметры подходят, резьбы хватает.
"""

from __future__ import annotations

import fnmatch
import math
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from OCP.TopAbs import TopAbs_State
from build123d import Compound, GeomType, Location, Plane, Pos, Shape, Vector

from .fasteners import (HEADS, LENGTHS, METRIC, Screw, nut_label, nut_shape, parse_size, washer_label,
                        washer_shape)

NEAR = 3.0        # мм: оси ближе — это «одно соединение со сдвигом», дальше — разные отверстия
MAX_GAP = 50.0    # мм вдоль оси: дальше — уже другой винт на той же прямой
TOL = 0.1         # мм: допустимое расхождение осей в модели
GROUP = "Крепёж"  # имя узла в дереве сборки (его же знает web/js/workbench.js)


@dataclass
class Bolt:
    """Описание соединения в assemblies/*.py (Assembly.bolt)."""
    size: str
    refs: tuple[str, ...]
    head: str = "cap"
    nut: bool = False
    washer: bool = False
    count: int | None = None

    def __post_init__(self):
        self.d, self.length = parse_size(self.size)
        if len(self.refs) < 2:
            raise ValueError(f"соединение {self.size}: перечислите хотя бы две детали — от головки к резьбе")
        if self.head not in HEADS or self.d not in HEADS[self.head][2]:
            raise ValueError(f"соединение {self.size}: головка {self.head!r}; есть {', '.join(HEADS)}")

    @property
    def title(self) -> str:
        return f"{self.size} {' → '.join(self.refs)}"


@dataclass
class Bore:
    d: float
    a: Vector
    b: Vector


@dataclass
class Placed:
    """Экземпляр детали на своём месте."""
    name: str
    part_id: str
    own: bool
    shape: Shape
    bores: list[Bore]

    def __post_init__(self):
        self.bb = self.shape.bounding_box()
        self._solids = list(self.shape.solids())
        self._inside: list[Any] | None = None

    def has(self, p: Vector) -> bool:
        """Есть ли в точке материал детали."""
        lo, hi = self.bb.min, self.bb.max
        if not (lo.X <= p.X <= hi.X and lo.Y <= p.Y <= hi.Y and lo.Z <= p.Z <= hi.Z):
            return False
        if self._inside is None:  # один классификатор на тело: создавать его на каждую точку в разы дольше
            from OCP.BRepClass3d import BRepClass3d_SolidClassifier
            self._inside = [BRepClass3d_SolidClassifier(s.wrapped) for s in self._solids]
        at = p.to_pnt()
        for c in self._inside:
            c.Perform(at, 1e-6)
            if c.State() in (TopAbs_State.TopAbs_IN, TopAbs_State.TopAbs_ON):
                return True
        return False

    def crossed(self, o: Vector, u: Vector, t0: float, t1: float) -> bool:
        """Проходит ли ось через материал детали на отрезке [t0, t1]."""
        n = max(2, int((t1 - t0) / 0.5))
        return any(self.has(o + u * (t0 + (t1 - t0) * (i + 0.5) / n)) for i in range(n))


@dataclass
class ScrewAt:
    screw: Screw
    seat: Vector
    direction: Vector  # от головки к резьбе
    nut_at: Vector | None = None
    washer: bool = False


@dataclass
class JointResult:
    bolt: Bolt
    screws: list[ScrewAt] = field(default_factory=list)
    issues: list[tuple[str, str]] = field(default_factory=list)  # (уровень, текст)

    def to_json(self) -> dict[str, Any]:
        kinds = Counter(s.screw.label for s in self.screws)
        return {"joint": self.bolt.title, "screws": dict(kinds),
                "issues": [f"{'ошибка' if lv == 'error' else 'внимание'}: {t}" for lv, t in self.issues]}


# ----------------------------------------------------------- отверстия ----

def bores(shape: Shape, dmin: float = 1.5, dmax: float = 22.0) -> list[Bore]:
    """Цилиндрические отверстия детали. В отличие от geomhash.holes() берёт и прорезанные сбоку
    (дуга от 60 % окружности): в STEP продавцов отверстия часто пересекают пазы."""
    from .geomhash import _radius

    axes: list[dict[str, Any]] = []
    for f in shape.faces().filter_by(GeomType.CYLINDER):
        r = _radius(f)
        if not r or not dmin <= 2 * r <= dmax:
            continue
        ax = f.axis_of_rotation
        u = ax.direction.normalized()
        if next(x for x in (u.X, u.Y, u.Z) if abs(x) > 1e-6) < 0:
            u = u * -1
        c = f.center()
        v = c - ax.position
        radial = v - u * v.dot(u)
        if radial.length > 1e-6 and radial.dot(f.normal_at(c)) >= 0:
            continue  # выпуклая грань
        ts = [Vector(*q.center()).dot(u) for q in f.vertices()]
        if not ts or max(ts) - min(ts) < 0.3:
            continue
        p0 = ax.position - u * ax.position.dot(u)
        for g in axes:
            if abs(g["r"] - r) < 0.01 and g["u"].dot(u) > 0.99999 and (g["p"] - p0).length < 0.02:
                break
        else:
            g = {"r": r, "u": u, "p": p0, "faces": []}
            axes.append(g)
        g["faces"].append((min(ts), max(ts), f.area))
    out = []
    for g in axes:
        segs: list[list[float]] = []
        for t0, t1, area in sorted(g["faces"]):
            if segs and t0 <= segs[-1][1] + 0.05:
                segs[-1][1] = max(segs[-1][1], t1)
                segs[-1][2] += area
            else:
                segs.append([t0, t1, area])
        for t0, t1, area in segs:
            if area >= 0.6 * 2 * math.pi * g["r"] * (t1 - t0):
                out.append(Bore(round(2 * g["r"], 3), g["p"] + g["u"] * t0, g["p"] + g["u"] * t1))
    return out


def place(project, la, cache, travel: dict[str, float] | None = None) -> list[Placed]:
    """Детали сборки на местах (по умолчанию — в первом крайнем положении ходов)."""
    travel = travel if travel is not None else la.assembly.travel_corners()[0]
    memo = cache.__dict__.setdefault("_bores", {})
    out = []
    for inst in la.assembly.instances:
        shape = cache.get(inst.part_id, inst.pinned)
        if shape is None:
            continue
        key = (inst.part_id, str(inst.pinned))
        if key not in memo:
            memo[key] = bores(shape)
        loc = inst.location(travel)
        part = project.part(inst.part_id)
        out.append(Placed(inst.name or part.key or inst.part_id, inst.part_id, not part.vendor, shape.moved(loc),
                          [Bore(b.d, (loc * Pos(*b.a)).position, (loc * Pos(*b.b)).position) for b in memo[key]]))
    return out


# ------------------------------------------------------------ расчёт осей ----

@dataclass
class _Hit:
    """Отверстие детали на оси соединения."""
    who: Placed
    d: float
    t0: float
    t1: float
    off: float


def _hit(who: Placed, b: Bore, o: Vector, u: Vector) -> _Hit | None:
    w = b.b - b.a
    if abs(w.normalized().dot(u)) < 0.9998:
        return None
    v = (b.a + b.b) * 0.5 - o
    off = (v - u * v.dot(u)).length
    if off > NEAR:
        return None
    t = sorted(((b.a - o).dot(u), (b.b - o).dot(u)))
    return _Hit(who, b.d, t[0], t[1], off)


def _aside(b: Bore, o: Vector, u: Vector) -> float | None:
    """Расстояние от оси до параллельного ей отверстия."""
    if abs((b.b - b.a).normalized().dot(u)) < 0.9998:
        return None
    v = b.a - o
    return (v - u * v.dot(u)).length


def _slots(bolt: Bolt, placed: list[Placed], project) -> list[list[Placed]]:
    out = []
    for ref in bolt.refs:
        try:
            pid = project.part(ref).id
        except Exception:  # noqa: BLE001 — это имя экземпляра или маска
            pid = None
        # точное имя важнее маски: в именах экземпляров бывают скобки
        found = [p for p in placed if p.name == ref or p.part_id == pid] or \
                [p for p in placed if fnmatch.fnmatchcase(p.name, ref)]
        out.append(found)
    return out


def _fits(d: float, D: float) -> bool:
    """Отверстие Ø D может относиться к винту M d: от сверла под резьбу до свободного прохода."""
    return METRIC[d][0] - 0.35 <= D <= d * 1.25 + 0.6


def _axes(bolt: Bolt, slots: list[list[Placed]]) -> list[tuple[Vector, Vector, list[_Hit | None]]]:
    """Оси соединения: (точка, направление, отверстие каждой детали или None)."""
    seeds = [(i, p, b) for i, slot in enumerate(slots) for p in slot for b in p.bores if _fits(bolt.d, b.d)]
    multi, single, used = [], [], set()
    for n, (i, p, b) in enumerate(seeds):
        if n in used:
            continue
        o, u = b.a, (b.b - b.a).normalized()
        best: list[tuple[int, _Hit] | None] = [None] * len(slots)
        best[i] = (n, _hit(p, b, o, u))
        reach = [0.0, (b.b - b.a).length]
        grown = True
        while grown:  # набираем пачку от затравки: соседние отверстия не дальше MAX_GAP
            grown = False
            for m, (j, q, c) in enumerate(seeds):
                if m in used or best[j] is not None or q is p:
                    continue
                h = _hit(q, c, o, u)
                if h is None or h.t0 > reach[1] + MAX_GAP or h.t1 < reach[0] - MAX_GAP:
                    continue
                rivals = [(k, _hit(q2, c2, o, u)) for k, (j2, q2, c2) in enumerate(seeds) if j2 == j and k not in used]
                mid = (reach[0] + reach[1]) / 2
                k, h = min(((k, x) for k, x in rivals if x), key=lambda kx: (
                    round(kx[1].off, 2), abs((kx[1].t0 + kx[1].t1) / 2 - mid)))
                if h.t0 > reach[1] + MAX_GAP or h.t1 < reach[0] - MAX_GAP:
                    continue
                best[j] = (k, h)
                reach = [min(reach[0], h.t0), max(reach[1], h.t1)]
                grown = True
        found = [x for x in best if x]
        used |= {k for k, _ in found}
        hits = [x[1] if x else None for x in best]
        (multi if len(found) > 1 else single).append((o, u, hits))
    if multi:
        return multi
    # Отверстия есть только в одной детали: берём те, чья ось проходит через остальные.
    out = []
    for o, u, hits in single:
        h = next(x for x in hits if x)
        if all(x or any(p.crossed(o, u, h.t0 - MAX_GAP, h.t1 + MAX_GAP) for p in slot)
               for x, slot in zip(hits, slots)):
            out.append((o, u, hits))
    return out


def _pick_length(need: float, limit: float) -> float:
    """Ближайшая стандартная длина не короче need; если не влезает — самая длинная из влезающих."""
    for x in LENGTHS:
        if x >= need - 1e-6:
            if x <= limit:
                return float(x)
            break
    fit = [x for x in LENGTHS if x <= limit]
    return float(fit[-1] if fit else LENGTHS[0])


def solve(bolt: Bolt, placed: list[Placed], project) -> JointResult:
    res = JointResult(bolt)
    slots = _slots(bolt, placed, project)
    for ref, slot in zip(bolt.refs, slots):
        if not slot:
            res.issues.append(("error", f"в сборке нет «{ref}» (или у неё нет геометрии)"))
    if res.issues:
        return res
    axes = _axes(bolt, slots)
    if not axes:
        res.issues.append(("error", f"нет ни одной общей оси с отверстиями под M{bolt.d:g}"))
        return res
    d, tap = bolt.d, METRIC[bolt.d][0]
    probs: Counter = Counter()
    for o, u, hits in axes:
        real = [(i, h) for i, h in enumerate(hits) if h]
        # направление «от головки к резьбе» — по порядку деталей в описании
        if len(real) > 1:
            (i0, h0), (i1, h1) = real[0], real[-1]
            flip = h1.t0 + h1.t1 < h0.t0 + h0.t1
        else:
            i0, h0 = real[0]
            j = len(slots) - 1 if i0 != len(slots) - 1 else 0
            ahead = any(p.crossed(o, u, h0.t1, h0.t1 + MAX_GAP) for p in slots[j])
            flip = ahead == (j == 0)
        if flip:
            u = u * -1
            hits = [h and _Hit(h.who, h.d, -h.t1, -h.t0, h.off) for h in hits]
            real = [(i, h) for i, h in enumerate(hits) if h]
        lo, hi = min(h.t0 for _, h in real), max(h.t1 for _, h in real)
        last = len(slots) - 1
        # --- отверстие в каждой детали
        for i, h in enumerate(hits):
            if h:
                continue
            on = [p for p in slots[i] if p.crossed(o, u, lo - MAX_GAP, hi + MAX_GAP)]
            miss = min((x for p in on for b in p.bores if _fits(d, b.d) and (x := _aside(b, o, u)) is not None),
                       default=math.inf)
            if not on:
                probs["error", f"«{bolt.refs[i]}» не попадает на ось винта"] += 1
            elif miss <= 15:
                probs["error", f"отверстие «{on[0].name}» не на оси винта: ближайшее в {miss:.1f} мм"] += 1
            elif on[0].own:
                probs["error", f"в «{on[0].name}» нет отверстия под винт"] += 1
            else:
                probs["warning", f"в 3D-модели покупной «{on[0].name}» нет отверстия на этой оси: "
                                 "проверьте по чертежу"] += 1
        # --- соосность: относительно резьбы (или последней детали с отверстием)
        ref_i, ref = real[-1]
        base = o + u * ((ref.t0 + ref.t1) / 2)
        axis_p = next(((b.a + b.b) * 0.5 for b in ref.who.bores
                       if abs(b.d - ref.d) < 1e-3 and (h2 := _hit(ref.who, b, o, u)) and abs(h2.off - ref.off) < 1e-6
                       and abs((h2.t0 + h2.t1) / 2 - (ref.t0 + ref.t1) / 2) < 1e-3), base)
        o = axis_p - u * axis_p.dot(u) + u * o.dot(u)  # дальше считаем от оси резьбы
        for i, h in real[:-1]:
            off = min((x.off for b in h.who.bores if abs(b.d - h.d) < 1e-3 and (x := _hit(h.who, b, o, u))), default=h.off)
            if off > max(TOL, (h.d - d) / 2 if h.d > d else 0) + 1e-3:
                probs["error", f"отверстие «{h.who.name}» смещено на {off:.1f} мм от «{ref.who.name}»"] += 1
        # --- диаметры
        for i, h in real:
            if i == last and not bolt.nut:
                if h.d > d + 0.05:
                    probs["error", f"в «{h.who.name}» отверстие Ø{h.d:g} — резьбы M{d:g} не будет "
                                   f"(нужно Ø{tap:g}); для сквозного болта укажите nut=True"] += 1
            elif h.d < d:
                if h.who.own:
                    probs["error", f"M{d:g} не пройдёт через Ø{h.d:g} в «{h.who.name}»"] += 1
                else:
                    probs["warning", f"в покупной «{h.who.name}» Ø{h.d:g}: рассверлить под M{d:g}"] += 1
        # --- головка и цековка
        first = hits[0]
        seat = first.t0 if first else lo
        a, k, _ = HEADS[bolt.head][2][d]
        head_d = max(a / math.cos(math.pi / 6) if bolt.head == "hex" else a, METRIC[d][3] if bolt.washer else 0)
        if first:
            for b in first.who.bores:
                h = _hit(first.who, b, o, u)
                if h and h.off < 0.5 and h.d > first.d + 0.5 and abs(h.t1 - first.t0) < 0.3 and h.d < head_d:
                    probs["error", f"головка Ø{head_d:.1f} не войдёт в цековку Ø{h.d:g} «{first.who.name}»"] += 1
        # --- длина
        pad = METRIC[d][4] if bolt.washer else 0.0
        tail = hits[last]
        end_of_stack = max([h.t1 for i, h in real if i != last] or [seat])
        nut_at = None
        if bolt.nut:
            grip = (tail.t1 if tail else hi) - seat + pad
            m = METRIC[d][1]
            length = bolt.length or _pick_length(grip + m + pad + 0.5, math.inf)
            nut_at = o + u * (seat + grip)  # за второй шайбой, если она есть
            if length < grip + pad + m:
                probs["error", f"винт {length:g} мм короток: пакет {grip:.1f} мм и гайка {m:g} мм"] += 1
        else:
            t0, t1 = (tail.t0, tail.t1) if tail else (end_of_stack, end_of_stack + 1.5 * d)
            grip = t0 - seat + pad
            blind = bool(tail) and tail.who.has(o + u * (t1 + 0.7))
            limit = grip + (t1 - t0) if blind else math.inf
            length = bolt.length or _pick_length(grip + min(1.5 * d, t1 - t0), grip + (t1 - t0) if tail else math.inf)
            if not bolt.length and not blind and length - grip < d:  # тонкая деталь: пусть лучше выступит
                length = _pick_length(grip + min(1.5 * d, t1 - t0), math.inf)
            if tail:
                bite = min(length - grip, t1 - t0)
                if bite <= 0:
                    probs["error", f"винт {length:g} мм не достаёт до резьбы «{tail.who.name}» "
                                   f"(пакет {grip:.1f} мм)"] += 1
                elif bite < d - 1e-6:
                    probs["warning", f"винт {length:g} мм входит в резьбу «{tail.who.name}» на {bite:.1f} мм, "
                                     f"надёжно — от {d:g} мм"] += 1
                if blind and length > limit + 1e-6:
                    probs["error", f"винт {length:g} мм упрётся в дно отверстия «{tail.who.name}» "
                                   f"(не длиннее {limit:.1f} мм)"] += 1
        res.screws.append(ScrewAt(Screw(d, float(length), bolt.head), o + u * (seat - pad), u, nut_at, bolt.washer))
    n = len(axes)
    for (level, text), k in probs.items():
        res.issues.append((level, text + (f" — {k} из {n}" if n > 1 else "")))
    if bolt.count is not None and bolt.count != n:
        res.issues.append(("error", f"нашлось осей: {n}, а в описании count={bolt.count}"))
    return res


def solve_all(project, la, cache, travel: dict[str, float] | None = None,
              placed: list[Placed] | None = None) -> list[JointResult]:
    if not la.assembly.bolts:
        return []
    placed = placed if placed is not None else place(project, la, cache, travel)
    return [solve(b, placed, project) for b in la.assembly.bolts]


def blocked_holes(placed: list[Placed], bolts: list[Bolt], project) -> list[str]:
    """Отверстия своих деталей, упирающиеся в сплошную соседнюю свою деталь: там забыли отверстие.
    Покупные не считаем: их модели часто упрощены. Описанные соединения проверяет solve()."""
    described = []
    for b in bolts:
        slots = _slots(b, placed, project)
        described.append({id(p) for s in slots for p in s})
    found: Counter = Counter()
    for x in placed:
        if not x.own:
            continue
        for b in x.bores:
            if not 2.4 <= b.d <= 14:
                continue
            u = (b.b - b.a).normalized()
            for p in (b.a - u * 0.3, b.b + u * 0.3):
                for y in placed:
                    if y is x or not y.own or not y.has(p):
                        continue
                    if any(id(x) in s and id(y) in s for s in described):
                        continue
                    found[x.name, b.d, y.name] += 1
    return [f"отверстия Ø{d:g} в «{a}» ({n} шт.) упираются в сплошную «{b}»: "
            "в ней нет отверстий или она закрывает их зря" for (a, d, b), n in found.items()]


def suggest(placed: list[Placed], bolts: list[Bolt], project) -> list[dict[str, Any]]:
    """Готовые строки assembly.bolt(...) по соосным отверстиям, которых ещё нет в описании."""
    ready = [[{id(p) for p in s} for s in _slots(b, placed, project)] for b in bolts]
    lines: Counter = Counter()
    seen: set[tuple] = set()
    for x in placed:
        for b in x.bores:
            size = next((d for d, m in METRIC.items() if abs(b.d - m[0]) <= 0.12), None)
            if size is None:
                continue  # ищем от резьбы
            u0 = (b.b - b.a).normalized()
            for u, start in ((u0, b.b), (u0 * -1, b.a)):
                stack, pos = [], start
                while len(stack) < 6:
                    nxt = [(h, y) for y in placed if y is not x and y not in stack
                           for c in y.bores if size < c.d <= size * 1.25 + 0.6
                           and (h := _hit(y, c, pos, u)) and h.off <= 0.5 and -1 < h.t0 < 20]
                    if not nxt:
                        break
                    h, y = min(nxt, key=lambda q: q[0].t0)
                    # сплошная деталь между ними — в ней забыто отверстие
                    for z in placed:
                        if z.own and z is not x and z not in stack and z is not y and h.t0 > 0.5 \
                                and z.crossed(pos, u, 0.05, h.t0 - 0.05):
                            stack.append(z)
                    stack.append(y)
                    pos = pos + u * h.t1
                if not stack:
                    continue
                chain = [*reversed(stack), x]
                if any(all(any(id(p) in s for p in chain) for s in slots) for slots in ready):
                    continue
                c = (b.a + b.b) * 0.5
                sig = (round(c.X, 1), round(c.Y, 1), round(c.Z, 1), x.name)
                if sig in seen:
                    continue
                seen.add(sig)
                lines[size, tuple(p.part_id for p in chain)] += 1
    keys = {pid: (p.key or pid) for pid, p in project.parts().items()}
    return [{"code": f'assembly.bolt("M{d:g}", ' + ", ".join(f'"{keys[r]}"' for r in refs) + f", count={n})",
             "count": n} for (d, refs), n in sorted(lines.items(), key=lambda kv: (-kv[1], str(kv[0])))]


# ------------------------------------------------------------- 3D и BOM ----

def _loc(at: Vector, z: Vector) -> Location:
    return Location(Plane(origin=at, z_dir=z))


def shapes(results: list[JointResult]) -> list[Shape]:
    """Винты, шайбы и гайки на местах, с подписями."""
    from build123d import Color

    memo: dict[Any, Shape] = {}
    out: list[Shape] = []

    def put(key, make, label, loc):
        if key not in memo:
            memo[key] = make()
        s = memo[key].moved(loc)
        s.label, s.color = label, Color(0x6F757C)
        out.append(s)

    for r in results:
        for s in r.screws:
            d, back = s.screw.d, s.direction * -1
            put(s.screw, s.screw.shape, s.screw.label, _loc(s.seat, back))
            if s.washer:
                put(("w", d), lambda d=d: washer_shape(d), washer_label(d), _loc(s.seat, s.direction))
            if s.nut_at is not None:
                if s.washer:
                    put(("w", d), lambda d=d: washer_shape(d), washer_label(d), _loc(s.nut_at, back))
                put(("n", d), lambda d=d: nut_shape(d), nut_label(d), _loc(s.nut_at, s.direction))
    return out


def group(results: list[JointResult]) -> Compound | None:
    kids = shapes(results)
    return Compound(label=GROUP, children=kids) if kids else None


def quantities(results: list[JointResult]) -> Counter:
    """Сколько чего купить: подпись → количество."""
    q: Counter = Counter()
    for r in results:
        for s in r.screws:
            q[s.screw.label] += 1
            q[washer_label(s.screw.d)] += int(s.washer) * (2 if s.nut_at is not None else 1)
            q[nut_label(s.screw.d)] += int(s.nut_at is not None)
    return +q
