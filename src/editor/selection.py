"""
selection.py — 点集选择管理器

支持：
- 矩形框选、套索选
- 点击点选（含 Shift 加选）
- 属性过滤选取（Z / F 阈值）
- 笔画级选取
"""

import math
from typing import List, Set, Tuple, Optional, Callable

from .gcode_document import GCodePoint, GCodeStroke, GCodeDocument


def _point_in_polygon(px: float, py: float,
                      polygon: List[Tuple[float, float]]) -> bool:
    """射线法判断点是否在多边形内"""
    n = len(polygon)
    if n < 3:
        return False
    inside = False
    j = n - 1
    for i in range(n):
        xi, yi = polygon[i]
        xj, yj = polygon[j]
        if ((yi > py) != (yj > py)) and \
           (px < (xj - xi) * (py - yi) / (yj - yi) + xi):
            inside = not inside
        j = i
    return inside


class SelectionManager:
    """
    选择管理器 — 维护被选中点的集合。

    选中状态以 (stroke_id, point_index) 的 Set 存储。
    """

    def __init__(self):
        self.selected_indices: Set[Tuple[int, int]] = set()
        self.active_stroke_id: Optional[int] = None
        self.selection_mode: str = "point"  # 'point' | 'stroke' | 'none'

    # ── 基本操作 ──

    def add(self, stroke_id: int, point_index: int):
        self.selected_indices.add((stroke_id, point_index))

    def remove(self, stroke_id: int, point_index: int):
        self.selected_indices.discard((stroke_id, point_index))

    def toggle(self, stroke_id: int, point_index: int):
        key = (stroke_id, point_index)
        if key in self.selected_indices:
            self.selected_indices.discard(key)
        else:
            self.selected_indices.add(key)

    def clear(self):
        self.selected_indices.clear()
        self.active_stroke_id = None

    @property
    def count(self) -> int:
        return len(self.selected_indices)

    @property
    def is_empty(self) -> bool:
        return len(self.selected_indices) == 0

    def get_stroke_ids(self) -> Set[int]:
        return {sid for sid, _ in self.selected_indices}

    # ── 选取模式 ──

    def select_rect(self, doc: GCodeDocument,
                    x_min: float, y_min: float,
                    x_max: float, y_max: float,
                    additive: bool = False):
        """
        矩形框选。

        Args:
            doc: GCode 文档
            x_min, y_min: 选框左上角物理坐标 (mm)
            x_max, y_max: 选框右下角物理坐标 (mm)
            additive: True=加选（Shift），False=替换选择
        """
        if not additive:
            self.clear()

        for stroke in doc.strokes:
            for pt in stroke.points:
                if x_min <= pt.x <= x_max and y_min <= pt.y <= y_max:
                    self.add(stroke.stroke_id, pt.index)

    def select_lasso(self, doc: GCodeDocument,
                     polygon: List[Tuple[float, float]],
                     additive: bool = False):
        """
        套索选取。

        Args:
            doc: GCode 文档
            polygon: 多边形顶点列表 [(x, y), ...] 物理坐标 (mm)
            additive: 是否加选
        """
        if not additive:
            self.clear()

        for stroke in doc.strokes:
            for pt in stroke.points:
                if _point_in_polygon(pt.x, pt.y, polygon):
                    self.add(stroke.stroke_id, pt.index)

    def select_point(self, stroke_id: int, point_index: int,
                     additive: bool = False):
        """点击选择单个点"""
        if not additive:
            self.clear()
        self.add(stroke_id, point_index)

    def select_stroke(self, stroke_id: int, doc: GCodeDocument,
                      additive: bool = False):
        """选中整个笔画的所有点"""
        if not additive:
            self.clear()
        self.selection_mode = "stroke"
        self.active_stroke_id = stroke_id
        for stroke in doc.strokes:
            if stroke.stroke_id == stroke_id:
                for pt in stroke.points:
                    self.add(stroke_id, pt.index)
                break

    def select_stroke_by_hit(self, x: float, y: float,
                             doc: GCodeDocument,
                             hit_radius: float = 2.0,
                             additive: bool = False):
        """
        根据物理坐标命中测试选择笔画。
        点击位置距离笔画路径在 hit_radius 内的最近笔画被选中。
        """
        best_stroke_id = -1
        best_dist = float("inf")

        for stroke in doc.strokes:
            for pt in stroke.points:
                d = math.hypot(pt.x - x, pt.y - y)
                if d < best_dist:
                    best_dist = d
                    best_stroke_id = stroke.stroke_id

        if best_stroke_id > 0 and best_dist <= hit_radius:
            self.select_stroke(best_stroke_id, doc, additive)
            return True
        return False

    def select_all(self, doc: GCodeDocument):
        """全选"""
        self.clear()
        for stroke in doc.strokes:
            for pt in stroke.points:
                self.add(stroke.stroke_id, pt.index)

    def invert(self, doc: GCodeDocument):
        """反选"""
        new_selection: Set[Tuple[int, int]] = set()
        for stroke in doc.strokes:
            for pt in stroke.points:
                key = (stroke.stroke_id, pt.index)
                if key not in self.selected_indices:
                    new_selection.add(key)
        self.selected_indices = new_selection

    # ── 属性过滤 ──

    def select_by_z(self, doc: GCodeDocument,
                    op: str, threshold: float,
                    additive: bool = False):
        """
        按 Z 值过滤选取。

        Args:
            op: 'gt' | 'lt' | 'eq' | 'gte' | 'lte'
            threshold: Z 阈值 (mm)
        """
        if not additive:
            self.clear()

        for stroke in doc.strokes:
            for pt in stroke.points:
                matches = False
                if op == "gt":
                    matches = pt.z > threshold
                elif op == "lt":
                    matches = pt.z < threshold
                elif op == "gte":
                    matches = pt.z >= threshold
                elif op == "lte":
                    matches = pt.z <= threshold
                elif op == "eq":
                    matches = abs(pt.z - threshold) < 0.001

                if matches:
                    self.add(stroke.stroke_id, pt.index)

    def select_by_f(self, doc: GCodeDocument,
                    op: str, threshold: float,
                    additive: bool = False):
        """
        按 F 值（进给速率）过滤选取。
        """
        if not additive:
            self.clear()

        for stroke in doc.strokes:
            for pt in stroke.points:
                matches = False
                if op == "gt":
                    matches = pt.f > threshold
                elif op == "lt":
                    matches = pt.f < threshold
                elif op == "gte":
                    matches = pt.f >= threshold
                elif op == "lte":
                    matches = pt.f <= threshold
                elif op == "eq":
                    matches = abs(pt.f - threshold) < 0.5

                if matches:
                    self.add(stroke.stroke_id, pt.index)

    # ── 获取选中点 ──

    def get_selected_points(self, doc: GCodeDocument) -> List[Tuple[int, GCodePoint]]:
        """获取被选中的点列表 [(stroke_id, GCodePoint), ...]"""
        result = []
        stroke_map = {s.stroke_id: s for s in doc.strokes}
        for stroke_id, pt_idx in self.selected_indices:
            stroke = stroke_map.get(stroke_id)
            if stroke:
                pt = stroke.get_point(pt_idx)
                if pt:
                    result.append((stroke_id, pt))
        return result

    def get_selected_points_grouped(self, doc: GCodeDocument) -> dict:
        """按 stroke_id 分组获取选中点 {stroke_id: [GCodePoint, ...]}"""
        result: dict = {}
        for stroke_id, pt in self.get_selected_points(doc):
            result.setdefault(stroke_id, []).append(pt)
        return result
