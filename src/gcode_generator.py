"""
gcode_generator.py - GCode 生成引擎

将二维手写笔画转换为三维 GCode。
- XY: 绘图坐标映射到真实尺寸
- Z: 压感在 [surface_z, max_depth] 区间线性映射（轻压浅刻、重压深刻）
- 安全高度 safe_z 独立设置，仅用于 G0 空行程抬刀
- F: 进给速率由速度控制
"""

import math
from typing import List, Tuple
from datetime import datetime

from .stroke import Stroke, Point


class GCodeGenerator:
    """GCode 生成器"""

    # 默认参数
    DEFAULT_SCALE = 1.0           # 缩放比例，1.0 = 100x100mm
    DEFAULT_ORIGIN_X = 0.0        # 原点 X 偏移 (mm)
    DEFAULT_ORIGIN_Y = 0.0        # 原点 Y 偏移 (mm)
    DEFAULT_SAFE_Z = 5.0          # 安全高度—G0抬刀/空行程用 (mm)
    DEFAULT_SURFACE_Z = 0.0       # 表面深度—最轻下笔的起始深度 (mm)
    DEFAULT_MAX_DEPTH = -2.0      # 最大雕刻深度—最大压力时的最深深度 (mm)
    DEFAULT_FEED_RATE = 1000      # 默认进给速率 (mm/min)
    DEFAULT_TRAVEL_FEED = 3000    # 空行程进给速率 (mm/min)
    DEFAULT_WORK_HEIGHT = 0.0     # 工作高度偏移—加到所有 Z 坐标上 (mm)
    BASE_SIZE_MM = 100.0          # 基础尺寸 = 100x100mm (对应 scale=1.0)

    def __init__(self):
        self.scale = self.DEFAULT_SCALE
        self.origin_x = self.DEFAULT_ORIGIN_X
        self.origin_y = self.DEFAULT_ORIGIN_Y
        self.safe_z = self.DEFAULT_SAFE_Z
        self.surface_z = self.DEFAULT_SURFACE_Z
        self.max_depth = self.DEFAULT_MAX_DEPTH
        self.feed_rate = self.DEFAULT_FEED_RATE
        self.travel_feed = self.DEFAULT_TRAVEL_FEED
        self.work_height = self.DEFAULT_WORK_HEIGHT

    def _canvas_to_mm(self, x: float, y: float,
                      canvas_w: int, canvas_h: int) -> Tuple[float, float]:
        """
        将画布像素坐标转换为毫米坐标

        画布坐标：左上角为原点，Y轴向下
        GCode坐标：左下角为原点，Y轴向上
        """
        # 计算实际绘图区域尺寸 (mm)
        real_size = self.BASE_SIZE_MM * self.scale

        # 比例换算
        mm_x = (x / canvas_w) * real_size + self.origin_x
        # Y轴翻转：画布Y向下，GCode Y向上
        mm_y = ((canvas_h - y) / canvas_h) * real_size + self.origin_y

        return mm_x, mm_y

    def _pressure_to_z(self, pressure: float) -> float:
        """
        压感映射到雕刻深度区间 [surface_z, max_depth]

        pressure: 0.0(最轻) ~ 1.0(最大压力)
        - 轻压 → 接近 surface_z（表面，浅刻）
        - 重压 → 接近 max_depth（最深雕刻）

        安全高度 safe_z 独立于此，仅用于 G0 抬刀。
        """
        return self.surface_z + pressure * (self.max_depth - self.surface_z)

    def _speed_to_feed(self, speed: float, canvas_w: int) -> float:
        """速度映射到进给速率 (mm/min)

        speed 参数：画布像素/秒（由 canvas 的连续密度插值写入）
        返回：进给速率 mm/min，下限 1000、上限 5000
        """
        # 首点或静止时使用默认进给速率
        if speed < 0.5:
            return max(self.feed_rate, 1000.0)

        real_size = self.BASE_SIZE_MM * self.scale
        scale_factor = real_size / canvas_w  # mm per pixel

        mm_per_sec = speed * scale_factor
        mm_per_min = mm_per_sec * 60.0

        # 下限 1000 mm/min，上限 5000 mm/min
        return max(1000.0, min(mm_per_min, 5000.0))

    def generate(self, strokes: List[Stroke],
                 canvas_width: int, canvas_height: int) -> str:
        """
        生成 GCode 程序

        Args:
            strokes: 笔画列表
            canvas_width: 画布宽度 (像素)
            canvas_height: 画布高度 (像素)

        Returns:
            完整的 GCode 字符串
        """
        lines = []

        # --- GCode 头部 ---
        lines.append(f"; RealWrite GCode Export")
        lines.append(f"; Generated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
        lines.append(f"; Scale: {self.scale} (drawing area: "
                     f"{self.BASE_SIZE_MM * self.scale:.1f}x"
                     f"{self.BASE_SIZE_MM * self.scale:.1f} mm)")
        lines.append(f"; Origin: ({self.origin_x:.1f}, {self.origin_y:.1f}) mm")
        lines.append(f"; Strokes: {len(strokes)}")
        lines.append(f"")

        # 单位设置
        lines.append("G21        ; 使用毫米单位")
        lines.append("G90        ; 绝对坐标")
        lines.append("G17        ; XY平面")
        lines.append("")

        # 抬刀到安全高度（+工作高度）
        safe_z_total = self.safe_z + self.work_height
        lines.append(f"G0 Z{safe_z_total:.3f} F{self.travel_feed}  ; 抬刀到安全高度")
        lines.append("")

        # --- 逐笔画生成 ---
        stroke_num = 0
        for stroke in strokes:
            if len(stroke.points) < 1:
                continue

            stroke_num += 1
            lines.append(f"; --- Stroke {stroke_num} ---")

            first_pt = stroke.points[0]
            mm_x, mm_y = self._canvas_to_mm(
                first_pt.x, first_pt.y, canvas_width, canvas_height
            )

            # 快速移动到第一点上方（安全高度+工作高度）
            lines.append(f"G0 X{mm_x:.3f} Y{mm_y:.3f} Z{safe_z_total:.3f} "
                         f"F{self.travel_feed}  ; 移动到起点")

            # 下刀
            z_depth = self._pressure_to_z(first_pt.pressure) + self.work_height
            lines.append(f"G1 X{mm_x:.3f} Y{mm_y:.3f} Z{z_depth:.3f} F{self.travel_feed}  ; 下刀")

            # 逐点生成 GCode（仅在进给速率变化较大时输出 F）
            last_feed = -1
            for i, pt in enumerate(stroke.points):
                mm_x, mm_y = self._canvas_to_mm(
                    pt.x, pt.y, canvas_width, canvas_height
                )
                z_depth = self._pressure_to_z(pt.pressure) + self.work_height
                feed = self._speed_to_feed(pt.speed, canvas_width)

                # 只在进给变化 >20% 或首个点时输出 F
                show_feed = (i == 0 or abs(feed - last_feed) / max(feed, 1) > 0.2)
                last_feed = feed

                if show_feed:
                    lines.append(f"G1 X{mm_x:.3f} Y{mm_y:.3f} Z{z_depth:.3f} "
                                 f"F{feed:.0f}")
                else:
                    lines.append(f"G1 X{mm_x:.3f} Y{mm_y:.3f} Z{z_depth:.3f}")

            # 抬刀
            lines.append(f"G0 Z{safe_z_total:.3f} F{self.travel_feed}  ; 抬刀")
            lines.append("")

        # --- GCode 尾部 ---
        lines.append("; --- End of program ---")
        lines.append(f"G0 Z{safe_z_total:.3f} F{self.travel_feed}  ; 抬刀回安全高度")
        lines.append("M2         ; 程序结束")
        lines.append("")

        return "\n".join(lines)

    def preview_gcode_summary(self, strokes: List[Stroke]) -> str:
        """
        生成 GCode 预览摘要（供 UI 显示）
        """
        total_points = sum(len(s.points) for s in strokes)
        total_distance = 0.0
        for stroke in strokes:
            for i in range(1, len(stroke.points)):
                dx = stroke.points[i].x - stroke.points[i - 1].x
                dy = stroke.points[i].y - stroke.points[i - 1].y
                total_distance += math.sqrt(dx * dx + dy * dy)

        real_size = self.BASE_SIZE_MM * self.scale
        canvas_w = 800  # 估计值
        pixel_to_mm = real_size / canvas_w
        total_mm = total_distance * pixel_to_mm

        lines = [
            f"=== GCode 预览 ===",
            f"笔画数: {len(strokes)}",
            f"总采样点: {total_points}",
            f"总路径长度: {total_mm:.1f} mm",
            f"绘图区域: {real_size:.1f} x {real_size:.1f} mm",
            f"原点偏移: ({self.origin_x:.1f}, {self.origin_y:.1f}) mm",
            f"安全高度(抬刀): {self.safe_z:.1f} mm",
            f"工作高度偏移: {self.work_height:.1f} mm",
            f"雕刻区间: [{self.surface_z:.1f}, {self.max_depth:.1f}] mm",
        ]
        return "\n".join(lines)
