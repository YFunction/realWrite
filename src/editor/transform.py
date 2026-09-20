"""
transform.py — 空间变换管理器

所有变换均为纯数学矩阵运算，针对 GCodePoint 数组。
支持：平移、旋转、缩放、镜像、Z渐变、曲面投影
"""

import math
from typing import List, Tuple, Optional, Callable

from .gcode_document import GCodePoint


class TransformManager:
    """空间变换 — 全静态方法"""

    # ──── XY 平移 ────

    @staticmethod
    def translate_xy(points: List[GCodePoint], dx: float, dy: float):
        """XY 平面平移（单位：mm）"""
        for pt in points:
            pt.x += dx
            pt.y += dy

    @staticmethod
    def translate_z(points: List[GCodePoint], dz: float):
        """Z 轴偏移"""
        for pt in points:
            pt.z += dz

    # ──── 旋转 ────

    @staticmethod
    def rotate(points: List[GCodePoint],
               center: Tuple[float, float],
               angle_deg: float):
        """
        绕指定中心旋转。

        Args:
            points: 要旋转的点
            center: 旋转中心 (cx, cy) mm
            angle_deg: 旋转角度（度，逆时针为正）
        """
        cx, cy = center
        rad = math.radians(angle_deg)
        cos_a = math.cos(rad)
        sin_a = math.sin(rad)

        for pt in points:
            # 平移到原点
            tx = pt.x - cx
            ty = pt.y - cy
            # 旋转
            pt.x = tx * cos_a - ty * sin_a + cx
            pt.y = tx * sin_a + ty * cos_a + cy

    # ──── 缩放 ────

    @staticmethod
    def scale(points: List[GCodePoint],
              sx: float, sy: float,
              origin: Optional[Tuple[float, float]] = None):
        """
        非均匀缩放（X/Y 独立）。

        Args:
            points: 要缩放的点
            sx: X 轴缩放因子
            sy: Y 轴缩放因子
            origin: 缩放原点 (ox, oy)，None=以点集几何中心为原点
        """
        if origin is None:
            if not points:
                return
            ox = sum(p.x for p in points) / len(points)
            oy = sum(p.y for p in points) / len(points)
        else:
            ox, oy = origin

        for pt in points:
            pt.x = ox + (pt.x - ox) * sx
            pt.y = oy + (pt.y - oy) * sy

    # ──── 镜像 ────

    @staticmethod
    def mirror_x(points: List[GCodePoint], axis_x: float):
        """沿 X = axis_x 垂直线对称翻转"""
        for pt in points:
            pt.x = 2.0 * axis_x - pt.x

    @staticmethod
    def mirror_y(points: List[GCodePoint], axis_y: float):
        """沿 Y = axis_y 水平线对称翻转"""
        for pt in points:
            pt.y = 2.0 * axis_y - pt.y

    @staticmethod
    def mirror_custom(points: List[GCodePoint],
                      p1: Tuple[float, float],
                      p2: Tuple[float, float]):
        """
        沿自定义轴线翻转。

        Args:
            points: 要翻转的点
            p1, p2: 轴线上两点 (x, y)
        """
        x1, y1 = p1
        x2, y2 = p2

        dx = x2 - x1
        dy = y2 - y1
        line_len_sq = dx * dx + dy * dy

        if line_len_sq < 1e-10:
            return  # 退化为点

        for pt in points:
            # 点到直线的投影
            t = ((pt.x - x1) * dx + (pt.y - y1) * dy) / line_len_sq
            proj_x = x1 + t * dx
            proj_y = y1 + t * dy

            # 翻转：pt' = proj + (proj - pt) = 2*proj - pt
            pt.x = 2.0 * proj_x - pt.x
            pt.y = 2.0 * proj_y - pt.y

    # ──── Z 轴渐变 ────

    @staticmethod
    def z_gradient(points: List[GCodePoint],
                   z_start: float, z_end: float,
                   curve: str = "linear"):
        """
        沿点序列施加 Z 值渐变。

        Args:
            points: 有序点列表
            z_start: 起始 Z 值 (mm)
            z_end: 终止 Z 值 (mm)
            curve: 'linear' | 'ease_in' | 'ease_out' | 'ease_in_out'
        """
        n = len(points)
        if n < 2:
            if n == 1:
                points[0].z = z_start
            return

        for i, pt in enumerate(points):
            t = i / (n - 1)  # [0, 1]

            if curve == "ease_in":
                t = t * t
            elif curve == "ease_out":
                t = 1.0 - (1.0 - t) * (1.0 - t)
            elif curve == "ease_in_out":
                if t < 0.5:
                    t = 2.0 * t * t
                else:
                    t = 1.0 - (-2.0 * t + 2.0) ** 2 / 2.0

            pt.z = z_start + (z_end - z_start) * t

    # ──── 曲面投影 ────

    @staticmethod
    def cylindrical_project(points: List[GCodePoint],
                            radius: float,
                            axis: str = "y",
                            center: Optional[Tuple[float, float, float]] = None):
        """
        将平面点云投影到圆柱面上。

        Args:
            points: 要投影的点
            radius: 圆柱半径 (mm)
            axis: 圆柱主轴方向 'x' 或 'y'
            center: 圆柱中心 (cx, cy, cz)，None=以点集中心为基准
        """
        if not points:
            return

        if center is None:
            cx = sum(p.x for p in points) / len(points)
            cy = sum(p.y for p in points) / len(points)
            cz = sum(p.z for p in points) / len(points) if points else 0.0
        else:
            cx, cy, cz = center

        for pt in points:
            if axis == "y":
                # 绕 Y 轴弯曲：X→弧长，Z→径向深度
                theta = (pt.x - cx) / radius
                pt.x = cx + radius * math.sin(theta)
                pt.z = cz - radius * (1.0 - math.cos(theta)) + pt.z
            else:
                # 绕 X 轴弯曲
                theta = (pt.y - cy) / radius
                pt.y = cy + radius * math.sin(theta)
                pt.z = cz - radius * (1.0 - math.cos(theta)) + pt.z

    @staticmethod
    def spherical_project(points: List[GCodePoint],
                          radius: float,
                          center: Optional[Tuple[float, float, float]] = None):
        """
        将平面点云投影到球面。

        Args:
            points: 要投影的点
            radius: 球体半径 (mm)
            center: 球心 (cx, cy, cz)
        """
        if not points:
            return

        if center is None:
            cx = sum(p.x for p in points) / len(points)
            cy = sum(p.y for p in points) / len(points)
            cz = sum(p.z for p in points) / len(points) if points else 0.0
        else:
            cx, cy, cz = center

        for pt in points:
            # 将 XY 偏移映射为球面的经纬度
            dx = pt.x - cx
            dy = pt.y - cy

            # 距离球心的水平距离
            r_xy = math.sqrt(dx * dx + dy * dy)
            if r_xy < 1e-6:
                theta = 0.0
                phi = 0.0
            else:
                theta = math.atan2(dy, dx)        # 经度
                phi = r_xy / radius                # 纬度角

            # 球面坐标 → 笛卡尔坐标
            pt.x = cx + radius * math.cos(theta) * math.sin(phi)
            pt.y = cy + radius * math.sin(theta) * math.sin(phi)
            pt.z = cz + radius * math.cos(phi) + (pt.z - cz)

    # ──── 复合变换 ────

    @staticmethod
    def apply_matrix(points: List[GCodePoint],
                     matrix: Tuple[float, float, float,
                                   float, float, float]):
        """
        应用 2D 仿射矩阵 [a b c; d e f; 0 0 1]

        x' = a*x + b*y + c
        y' = d*x + e*y + f
        """
        a, b, c, d, e, f = matrix
        for pt in points:
            x, y = pt.x, pt.y
            pt.x = a * x + b * y + c
            pt.y = d * x + e * y + f

    @staticmethod
    def get_rotation_matrix(center: Tuple[float, float],
                            angle_deg: float) -> Tuple[float, float, float,
                                                         float, float, float]:
        """生成绕中心旋转的仿射矩阵"""
        cx, cy = center
        rad = math.radians(angle_deg)
        cos_a = math.cos(rad)
        sin_a = math.sin(rad)
        return (
            cos_a, -sin_a, cx - cx * cos_a + cy * sin_a,
            sin_a,  cos_a, cy - cx * sin_a - cy * cos_a,
        )

    @staticmethod
    def get_scale_matrix(sx: float, sy: float,
                         origin: Tuple[float, float]) -> Tuple[float, float, float,
                                                                 float, float, float]:
        """生成缩放仿射矩阵"""
        ox, oy = origin
        return (
            sx, 0.0, ox * (1.0 - sx),
            0.0,  sy, oy * (1.0 - sy),
        )
