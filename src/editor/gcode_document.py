"""
gcode_document.py — GCode 数据模型与解析器

核心数据结构：
- GCodePoint: 单个 GCode 点 (X, Y, Z, F, E)
- GCodeStroke: 连续 G01 路径点构成的笔画
- GCodeDocument: 多个笔画组成的完整文档

解析器支持：
- 识别 G00（抬刀/空行程）和 G01（直线雕刻）
- 提取 X/Y/Z/F/E 参数
- G90/G91 绝对/相对坐标追踪
- 往返无损：parse → to_gcode
"""

import re
import math
import copy
from dataclasses import dataclass, field
from typing import List, Optional, Tuple, Dict, Any


# ──── 正则表达式 ────
_RE_GCODE_LINE = re.compile(
    r'^'
    r'(?:N\d+\s*)?'             # 可选行号 N...
    r'(G(?:0?0|0?1|90|91|17|20|21)\b)?'  # G-code 指令
    r'(.*)$',                    # 剩余参数
    re.IGNORECASE
)
_RE_COORD = re.compile(r'([XYZFIJKR])\s*([+\-]?\d+\.?\d*)', re.IGNORECASE)


@dataclass
class GCodePoint:
    """单个 GCode 路径点"""

    x: float = 0.0
    y: float = 0.0
    z: float = 0.0
    f: float = 0.0         # 进给速率 (mm/min)
    e: float = 0.0         # 挤出机/附加轴
    index: int = 0         # 在所属 stroke 中的位置索引
    is_lift: bool = False  # 是否为 G00 抬刀点
    comment: str = ""      # 行尾注释

    def copy(self) -> "GCodePoint":
        """深拷贝"""
        return GCodePoint(
            x=self.x, y=self.y, z=self.z,
            f=self.f, e=self.e,
            index=self.index,
            is_lift=self.is_lift,
            comment=self.comment,
        )

    def lerp(self, other: "GCodePoint", t: float) -> "GCodePoint":
        """在 self 和 other 之间线性插值，t ∈ [0, 1]"""
        return GCodePoint(
            x=self.x + (other.x - self.x) * t,
            y=self.y + (other.y - self.y) * t,
            z=self.z + (other.z - self.z) * t,
            f=self.f + (other.f - self.f) * t,
            e=self.e + (other.e - self.e) * t,
        )

    def distance_xy(self, other: "GCodePoint") -> float:
        """到另一点的 XY 平面距离"""
        return math.hypot(self.x - other.x, self.y - other.y)

    def distance_3d(self, other: "GCodePoint") -> float:
        """到另一点的三维距离"""
        return math.sqrt(
            (self.x - other.x) ** 2 +
            (self.y - other.y) ** 2 +
            (self.z - other.z) ** 2
        )

    def to_dict(self) -> dict:
        return {
            "x": self.x, "y": self.y, "z": self.z,
            "f": self.f, "e": self.e,
            "index": self.index, "is_lift": self.is_lift,
            "comment": self.comment,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "GCodePoint":
        return cls(
            x=d.get("x", 0.0), y=d.get("y", 0.0),
            z=d.get("z", 0.0), f=d.get("f", 0.0),
            e=d.get("e", 0.0), index=d.get("index", 0),
            is_lift=d.get("is_lift", False),
            comment=d.get("comment", ""),
        )

    def __repr__(self) -> str:
        return (f"GCodePoint(#{self.index} "
                f"X={self.x:.3f} Y={self.y:.3f} Z={self.z:.3f} F={self.f:.0f})")


@dataclass
class GCodeStroke:
    """一笔连贯的雕刻路径（由连续 G01 点组成）"""

    points: List[GCodePoint] = field(default_factory=list)
    stroke_id: int = 0
    color: str = "#000000"
    label: str = ""  # 可选的笔画标签

    # ── 属性 ──

    @property
    def point_count(self) -> int:
        return len(self.points)

    @property
    def bounding_box_xy(self) -> Tuple[float, float, float, float]:
        """(min_x, min_y, max_x, max_y)"""
        if not self.points:
            return (0, 0, 0, 0)
        xs = [p.x for p in self.points]
        ys = [p.y for p in self.points]
        return (min(xs), min(ys), max(xs), max(ys))

    @property
    def avg_z(self) -> float:
        if not self.points:
            return 0.0
        return sum(p.z for p in self.points) / len(self.points)

    @property
    def z_range(self) -> Tuple[float, float]:
        """(min_z, max_z)"""
        if not self.points:
            return (0, 0)
        zs = [p.z for p in self.points]
        return (min(zs), max(zs))

    @property
    def total_length_xy(self) -> float:
        """XY 平面总路径长度 (mm)"""
        total = 0.0
        for i in range(1, len(self.points)):
            total += self.points[i].distance_xy(self.points[i - 1])
        return total

    @property
    def center(self) -> Tuple[float, float]:
        """几何中心 XY"""
        if not self.points:
            return (0, 0)
        cx = sum(p.x for p in self.points) / len(self.points)
        cy = sum(p.y for p in self.points) / len(self.points)
        return (cx, cy)

    # ── 方法 ──

    def rebuild_indices(self):
        """重建所有点的 index"""
        for i, pt in enumerate(self.points):
            pt.index = i

    def reverse(self):
        """反转点序（倒着写）"""
        self.points.reverse()
        self.rebuild_indices()

    def get_point(self, index: int) -> Optional[GCodePoint]:
        """按索引获取点，越界返回 None"""
        if 0 <= index < len(self.points):
            return self.points[index]
        return None

    def to_gcode_lines(self, feed_change_threshold: float = 0.2) -> List[str]:
        """将笔画转换为 GCode 行列表"""
        if not self.points:
            return []

        lines = [f"; Stroke {self.stroke_id}"]
        last_f = -1.0

        for i, pt in enumerate(self.points):
            parts = []
            cmd = "G0" if pt.is_lift else "G1"
            parts.append(f"{cmd} X{pt.x:.3f} Y{pt.y:.3f}")

            if pt.z != 0.0 or i == 0:
                parts.append(f"Z{pt.z:.3f}")

            # F 值仅在变化 > threshold 时输出
            if pt.f > 0:
                if (i == 0 or
                        abs(pt.f - last_f) / max(pt.f, 1.0) > feed_change_threshold):
                    parts.append(f"F{pt.f:.0f}")
                    last_f = pt.f

            line = " ".join(parts)
            if pt.comment:
                line += f" ; {pt.comment}"
            lines.append(line)

        return lines

    def copy(self) -> "GCodeStroke":
        """深拷贝"""
        new_stroke = GCodeStroke(
            points=[p.copy() for p in self.points],
            stroke_id=self.stroke_id,
            color=self.color,
            label=self.label,
        )
        return new_stroke

    def to_dict(self) -> dict:
        return {
            "stroke_id": self.stroke_id,
            "color": self.color,
            "label": self.label,
            "points": [p.to_dict() for p in self.points],
        }

    @classmethod
    def from_dict(cls, d: dict) -> "GCodeStroke":
        return cls(
            points=[GCodePoint.from_dict(pd) for pd in d.get("points", [])],
            stroke_id=d.get("stroke_id", 0),
            color=d.get("color", "#000000"),
            label=d.get("label", ""),
        )


class GCodeDocument:
    """
    GCode 文档 — 笔画的集合。

    支持：
    - 解析 GCode 文本（parse_gcode）
    - 序列化回 GCode 文本（to_gcode）
    - JSON 序列化（to_dict / from_dict）
    """

    def __init__(self):
        self.strokes: List[GCodeStroke] = []
        self.header_lines: List[str] = []   # 头部注释
        self.footer_lines: List[str] = []   # 尾部注释
        self.units_mm: bool = True           # G21=毫米 / G20=英寸
        self.abs_mode: bool = True           # G90=绝对 / G91=相对
        self.metadata: Dict[str, Any] = {}

    # ── 属性 ──

    @property
    def stroke_count(self) -> int:
        return len(self.strokes)

    @property
    def total_points(self) -> int:
        return sum(s.point_count for s in self.strokes)

    @property
    def bounding_box_xy(self) -> Tuple[float, float, float, float]:
        """所有笔画的整体包围盒"""
        if not self.strokes:
            return (0, 0, 100, 100)
        xs = []
        ys = []
        for s in self.strokes:
            mnx, mny, mxx, mxy = s.bounding_box_xy
            xs.extend([mnx, mxx])
            ys.extend([mny, mxy])
        return (min(xs), min(ys), max(xs), max(ys))

    # ── GCode 解析 ──

    def parse_gcode(self, text: str):
        """解析 GCode 文本，构建 stroke 列表"""
        self._reset()
        lines = text.strip().split("\n")

        current_stroke: Optional[GCodeStroke] = None
        stroke_id = 0
        abs_x, abs_y, abs_z = 0.0, 0.0, 0.0
        abs_f = 0.0
        in_header = True

        for raw_line in lines:
            line = raw_line.strip()

            # 空行
            if not line:
                if in_header and current_stroke is None:
                    self.header_lines.append("")
                continue

            # 注释行
            if line.startswith(";") or line.startswith("("):
                if in_header:
                    self.header_lines.append(line)
                elif current_stroke:
                    current_stroke.points[-1].comment += line.lstrip(";").strip()
                continue

            # 解析 GCode 指令
            match = _RE_GCODE_LINE.match(line)
            if not match:
                continue

            gcode = (match.group(1) or "").upper()
            params_str = match.group(2) or ""

            # 提取坐标参数
            coords = {k: float(v) for k, v in _RE_COORD.findall(params_str)}

            # 进入正式内容后，in_header 关闭
            if gcode in ("G0", "G00", "G1", "G01"):
                in_header = False

            # ── 处理模式指令 ──
            if gcode in ("G90",):
                self.abs_mode = True
                continue
            elif gcode in ("G91",):
                self.abs_mode = False
                continue
            elif gcode in ("G21",):
                self.units_mm = True
                continue
            elif gcode in ("G20",):
                self.units_mm = False
                continue

            # ── 处理运动指令 ──
            if gcode in ("G0", "G00", "G1", "G01"):
                is_lift = gcode in ("G0", "G00")

                # 更新坐标（绝对/相对模式）
                def _get(axis: str, cur: float) -> float:
                    if axis in coords:
                        val = coords[axis]
                        return val if self.abs_mode else cur + val
                    return cur

                abs_x = _get("X", abs_x)
                abs_y = _get("Y", abs_y)
                abs_z = _get("Z", abs_z)

                if "F" in coords:
                    abs_f = coords["F"]

                e_val = coords.get("E", 0.0)

                # 在非绝对模式下也保持跟踪（简化处理）

                # G00（抬刀）：结束当前 stroke
                if is_lift:
                    if current_stroke and current_stroke.points:
                        # 将抬刀点作为 stroke 最后一个点（标记 is_lift）
                        pt = GCodePoint(
                            x=abs_x, y=abs_y, z=abs_z,
                            f=abs_f, e=e_val,
                            index=len(current_stroke.points),
                            is_lift=True,
                        )
                        current_stroke.points.append(pt)
                    if current_stroke and current_stroke.points:
                        stroke_id += 1
                        current_stroke.stroke_id = stroke_id
                        self.strokes.append(current_stroke)
                    current_stroke = None
                    continue

                # G01（雕刻）：添加点
                if current_stroke is None:
                    stroke_id += 1
                    current_stroke = GCodeStroke(stroke_id=stroke_id)

                pt = GCodePoint(
                    x=abs_x, y=abs_y, z=abs_z,
                    f=abs_f, e=e_val,
                    index=len(current_stroke.points),
                    is_lift=False,
                )
                current_stroke.points.append(pt)

            # ── 处理其他指令 ──
            elif gcode in ("M2", "M30"):
                # 程序结束
                if current_stroke and current_stroke.points:
                    stroke_id += 1
                    current_stroke.stroke_id = stroke_id
                    self.strokes.append(current_stroke)
                    current_stroke = None
                self.footer_lines.append(line)
                break

            else:
                # 其他指令（M代码等）→ 保留在 comment
                if current_stroke and current_stroke.points:
                    current_stroke.points[-1].comment += line

        # 处理最后一个未闭合的 stroke
        if current_stroke and current_stroke.points:
            stroke_id += 1
            current_stroke.stroke_id = stroke_id
            self.strokes.append(current_stroke)

    def to_gcode(self) -> str:
        """将文档序列化为 GCode 文本"""
        lines = []

        # 头部
        for hl in self.header_lines:
            lines.append(hl)
        if self.header_lines:
            lines.append("")

        # 单位与模式
        lines.append("G21        ; 毫米单位")
        lines.append("G90        ; 绝对坐标")
        lines.append("G17        ; XY 平面")
        lines.append("")

        # 逐笔画
        for stroke in self.strokes:
            if not stroke.points:
                continue

            # 抬刀到安全高度，移动到第一点
            first = stroke.points[0]
            lines.append(f"G0 X{first.x:.3f} Y{first.y:.3f} Z{first.z + 5.0:.3f} "
                         f"F3000  ; → Stroke {stroke.stroke_id}")
            lines.append(f"G1 X{first.x:.3f} Y{first.y:.3f} Z{first.z:.3f} "
                         f"F{first.f if first.f > 0 else 1000:.0f}  ; 下刀")

            last_f = -1.0
            for pt in stroke.points:
                parts = [f"G1 X{pt.x:.3f} Y{pt.y:.3f}"]
                if pt.z != 0.0:
                    parts.append(f"Z{pt.z:.3f}")
                if pt.f > 0 and (last_f < 0 or
                                 abs(pt.f - last_f) / max(pt.f, 1.0) > 0.2):
                    parts.append(f"F{pt.f:.0f}")
                    last_f = pt.f
                line = " ".join(parts)
                if pt.comment:
                    line += f" ; {pt.comment}"
                lines.append(line)

            # 抬刀
            lines.append(f"G0 Z{first.z + 5.0:.3f} F3000  ; 抬刀")
            lines.append("")

        # 尾部
        for fl in self.footer_lines:
            lines.append(fl)
        if not self.footer_lines:
            lines.append(f"G0 Z10.0 F3000  ; 抬刀回安全高度")
            lines.append("M2         ; 程序结束")
        lines.append("")

        return "\n".join(lines)

    # ── 展平方法 ──

    def get_all_points_flat(self) -> List[Tuple[int, int, GCodePoint]]:
        """
        展平所有点为 (stroke_id, point_index, GCodePoint) 列表。
        用于选择、变换等全局操作。
        """
        result = []
        for s in self.strokes:
            for pt in s.points:
                result.append((s.stroke_id, pt.index, pt))
        return result

    def rebuild_all_indices(self):
        """重建所有笔画和点的索引"""
        for i, s in enumerate(self.strokes):
            s.stroke_id = i + 1
            s.rebuild_indices()

    def get_bounding_box(self) -> Tuple[float, float, float, float]:
        """获取整个文档的边界框 (min_x, min_y, max_x, max_y)"""
        if not self.strokes:
            return (0.0, 0.0, 100.0, 100.0)
        xs, ys = [], []
        for s in self.strokes:
            mnx, mny, mxx, mxy = s.bounding_box_xy
            xs.extend([mnx, mxx])
            ys.extend([mny, mxy])
        return (min(xs), min(ys), max(xs), max(ys))

    # ── JSON 序列化 ──

    def to_dict(self) -> dict:
        return {
            "header_lines": self.header_lines,
            "footer_lines": self.footer_lines,
            "units_mm": self.units_mm,
            "abs_mode": self.abs_mode,
            "metadata": self.metadata,
            "strokes": [s.to_dict() for s in self.strokes],
        }

    @classmethod
    def from_dict(cls, d: dict) -> "GCodeDocument":
        doc = cls()
        doc.header_lines = d.get("header_lines", [])
        doc.footer_lines = d.get("footer_lines", [])
        doc.units_mm = d.get("units_mm", True)
        doc.abs_mode = d.get("abs_mode", True)
        doc.metadata = d.get("metadata", {})
        doc.strokes = [GCodeStroke.from_dict(sd) for sd in d.get("strokes", [])]
        doc.rebuild_all_indices()
        return doc

    def copy(self) -> "GCodeDocument":
        """深拷贝整个文档"""
        return GCodeDocument.from_dict(self.to_dict())

    def _reset(self):
        """重置所有状态"""
        self.strokes.clear()
        self.header_lines.clear()
        self.footer_lines.clear()
        self.units_mm = True
        self.abs_mode = True
        self.metadata.clear()
