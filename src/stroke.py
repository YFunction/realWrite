"""
stroke.py - 笔画数据模型

存储手写笔的完整信息：位置、压感、时间戳、速度、倾斜角度等。
"""

import math
from dataclasses import dataclass, field
from typing import List, Optional


@dataclass
class Point:
    """单个采样点，包含手写笔的所有采集信息"""
    x: float               # 画布坐标 X (像素)
    y: float               # 画布坐标 Y (像素)
    pressure: float        # 压感 0.0 ~ 1.0
    timestamp: float       # 时间戳 (秒)
    speed: float = 0.0     # 瞬时速度 (像素/秒)，由相邻点计算
    x_tilt: float = 0.0    # X轴倾斜角 (-60° ~ +60°)
    y_tilt: float = 0.0    # Y轴倾斜角 (-60° ~ +60°)
    rotation: float = 0.0  # 笔旋转角 (度)

    def to_dict(self) -> dict:
        return {
            "x": self.x,
            "y": self.y,
            "pressure": self.pressure,
            "timestamp": self.timestamp,
            "speed": self.speed,
            "x_tilt": self.x_tilt,
            "y_tilt": self.y_tilt,
            "rotation": self.rotation,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "Point":
        return cls(
            x=d["x"], y=d["y"],
            pressure=d.get("pressure", 0.5),
            timestamp=d.get("timestamp", 0.0),
            speed=d.get("speed", 0.0),
            x_tilt=d.get("x_tilt", 0.0),
            y_tilt=d.get("y_tilt", 0.0),
            rotation=d.get("rotation", 0.0),
        )


@dataclass
class Stroke:
    """一笔笔画 = 一组连续的采样点"""
    points: List[Point] = field(default_factory=list)
    color: str = "#000000"      # 笔画颜色
    pen_width: float = 2.0      # 基础笔宽

    @property
    def bounding_box(self) -> tuple:
        """返回 (min_x, min_y, max_x, max_y)"""
        if not self.points:
            return (0, 0, 0, 0)
        xs = [p.x for p in self.points]
        ys = [p.y for p in self.points]
        return (min(xs), min(ys), max(xs), max(ys))

    @property
    def avg_pressure(self) -> float:
        """平均压感"""
        if not self.points:
            return 0.0
        return sum(p.pressure for p in self.points) / len(self.points)

    @property
    def max_speed(self) -> float:
        """最大速度"""
        if not self.points:
            return 0.0
        return max(p.speed for p in self.points)

    def add_point(self, x: float, y: float, pressure: float, timestamp: float,
                  x_tilt: float = 0.0, y_tilt: float = 0.0,
                  rotation: float = 0.0, speed: float | None = None):
        """添加一个采样点。

        Args:
            speed: 若为 None，从上一邻点自动计算瞬时速度；
                   若传入数值，则直接使用（例如平滑后的书写速度）。
        """
        if speed is None:
            speed = 0.0
            if self.points:
                prev = self.points[-1]
                dt = timestamp - prev.timestamp
                if dt > 0.001:
                    dx = x - prev.x
                    dy = y - prev.y
                    speed = math.sqrt(dx * dx + dy * dy) / dt

        point = Point(
            x=x, y=y, pressure=pressure, timestamp=timestamp,
            speed=speed, x_tilt=x_tilt, y_tilt=y_tilt, rotation=rotation
        )
        self.points.append(point)

    def to_dict(self) -> dict:
        return {
            "color": self.color,
            "pen_width": self.pen_width,
            "points": [p.to_dict() for p in self.points],
        }

    @classmethod
    def from_dict(cls, d: dict) -> "Stroke":
        return cls(
            points=[Point.from_dict(pd) for pd in d.get("points", [])],
            color=d.get("color", "#000000"),
            pen_width=d.get("pen_width", 2.0),
        )
