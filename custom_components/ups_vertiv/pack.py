"""Suy ra phan tram pin tu DIEN AP pack LiFePO4.

Vi sao can cai nay: UPS tinh phan tram bang mot bo dem thoi gian theo mo hinh
chi-axit. Do duoc tren chinh may nay, sau moi lan xa no di len dung 1% moi 143
giay bat ke dien ap that - nghia la no dem gio sac chu khong do gi ca. Voi bo
ac quy chi-axit goc thi tam dung; voi pack LiFePO4 thi con so do vo nghia.

CANH BAO ve do chinh xac: duong cong LiFePO4 rat phang. Khoang 3,20-3,35 V moi
cell trai dai gan 70% dung luong, nen trong vung giua, sai so cua phuong phap
nay la +/- 15-20%. No chi dang tin o HAI DAU:
  - gan day  : dien ap bat len nhanh tren 3,40 V/cell
  - gan can  : dien ap sut nhanh duoi 3,15 V/cell
Ma hai dau lai dung la cho can canh bao, nen van hon han bo dem thoi gian.

Bang duoi la dien ap NGHI. Dang xa thi dien ap do duoc thap hon thuc te, dang
sac thi cao hon - khong bu duoc vi khong do duoc dong qua pack.
"""

from __future__ import annotations

# (volt moi cell, phan tram). Phai sap xep tang dan theo dien ap.
_CURVE = [
    (2.50, 0),
    (3.00, 10),
    (3.20, 20),
    (3.22, 30),
    (3.25, 40),
    (3.26, 50),
    (3.27, 60),
    (3.30, 70),
    (3.32, 80),
    (3.35, 90),
    (3.40, 100),
]

DEFAULT_CELLS = 24


def soc_from_volts(volts: float | None, cells: int = DEFAULT_CELLS) -> float | None:
    """Phan tram uoc luong tu dien ap pack. None neu khong tinh duoc."""
    if volts is None or not cells or cells <= 0:
        return None
    try:
        per_cell = float(volts) / int(cells)
    except (TypeError, ValueError, ZeroDivisionError):
        return None
    # Ngoai bang thi ket o hai dau thay vi ngoai suy ra so vo ly
    if per_cell <= _CURVE[0][0]:
        return 0.0
    if per_cell >= _CURVE[-1][0]:
        return 100.0
    for (v1, p1), (v2, p2) in zip(_CURVE, _CURVE[1:]):
        if v1 <= per_cell <= v2:
            if v2 == v1:
                return float(p2)
            return round(p1 + (per_cell - v1) * (p2 - p1) / (v2 - v1), 1)
    return None


def volts_for_soc(percent: float, cells: int = DEFAULT_CELLS) -> float | None:
    """Dien ap pack tuong ung mot muc phan tram - de goi y nguong trong panel.

    Lam tron 2 chu so chu khong phai 1: trong vung phang, 0,24 V pack da la 10%
    dung luong, nen chot o 1 chu so thi di nguoc lai sai toi gan 2%.
    """
    if percent is None or not cells or cells <= 0:
        return None
    p = max(0.0, min(100.0, float(percent)))
    if p <= _CURVE[0][1]:
        return round(_CURVE[0][0] * cells, 2)
    if p >= _CURVE[-1][1]:
        return round(_CURVE[-1][0] * cells, 2)
    for (v1, p1), (v2, p2) in zip(_CURVE, _CURVE[1:]):
        if p1 <= p <= p2:
            if p2 == p1:
                return round(v2 * cells, 2)
            v = v1 + (p - p1) * (v2 - v1) / (p2 - p1)
            return round(v * cells, 2)
    return None
