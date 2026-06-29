"""
canvas.py - 绘图画布

核心画布组件，负责：
1. 接收并处理手写笔 QTabletEvent（位置/压感/倾斜）
2. 渲染所有笔画（压感影响线宽和透明度）
3. 实时流式发送指令到机械臂（可选）
"""

from PyQt5.QtWidgets import QWidget, QSizePolicy
from PyQt5.QtCore import Qt, QPointF, QRectF, pyqtSignal
from PyQt5.QtGui import (
    QPainter, QPen, QBrush, QColor, QPainterPath,
    QPaintEvent, QTabletEvent, QMouseEvent, QFont
)

from .stroke import Stroke
from typing import List, Optional, Callable, Tuple, Any


class DrawingCanvas(QWidget):
    """支持手写笔的画布"""

    # 信号
    stroke_started = pyqtSignal()       # 新笔画开始
    stroke_updated = pyqtSignal()       # 笔画更新
    stroke_finished = pyqtSignal()      # 笔画结束
    # 实时流式发送信号（机械臂）— 发送画布原始坐标，由 main_window 转换
    raw_stream_down = pyqtSignal(float, float, float)   # x_px, y_px, pressure
    raw_stream_move = pyqtSignal(float, float, float)   # x_px, y_px, pressure
    raw_stream_up = pyqtSignal()                         # 抬笔

    def __init__(self, parent=None, canvas_size: int = 800):
        super().__init__(parent)

        self.setMinimumSize(400, 400)
        self.setSizePolicy(
            QSizePolicy.Expanding,
            QSizePolicy.Expanding
        )

        # 基础设置
        self._canvas_size = canvas_size
        self.setFixedSize(canvas_size, canvas_size)
        self.setAttribute(Qt.WA_TabletTracking, True)

        # 笔画数据
        self.strokes: List[Stroke] = []
        self._current_stroke: Optional[Stroke] = None
        self._undo_stack: List[List[Stroke]] = []   # 完整快照用于撤回

        # 绘制参数
        self.pen_color = QColor(0, 0, 0)
        self.base_pen_width = 3.0
        self.min_pen_width = 0.5
        self.max_pen_width = 12.0
        self.background_color = QColor(255, 255, 255)

        # 状态
        self._drawing = False
        self._using_tablet = False

        # 预览相关
        self._preview_enabled = True
        self._last_point: Optional[QPointF] = None

        # 实时流式发送（机械臂）
        self.streaming_enabled = False
        self.stream_converter: Optional[Callable[[float, float, float, float, bool], Any]] = None
        self._last_streamed_x: Optional[float] = None
        self._last_streamed_y: Optional[float] = None

    # ---- 属性 ----

    def canvas_size(self) -> int:
        return self._canvas_size

    # ---- 手写笔事件 (核心) ----

    def tabletEvent(self, event: QTabletEvent):
        """处理手写笔事件 - 这是 Deco 640 数据采集的核心"""
        event.accept()
        self._using_tablet = True

        pos = event.posF()
        pressure = event.pressure()
        x_tilt = event.xTilt()
        y_tilt = event.yTilt()
        rotation = event.rotation()
        timestamp = self._get_timestamp()

        if event.type() == QTabletEvent.TabletPress:
            # 笔按下 - 开始新笔画
            self._start_stroke(pos, pressure, timestamp, x_tilt, y_tilt, rotation)
            self._drawing = True
            if self.streaming_enabled:
                self.raw_stream_down.emit(pos.x(), pos.y(), pressure)

        elif event.type() == QTabletEvent.TabletMove and self._drawing:
            # 笔移动 - 添加采样点
            self._add_point_to_stroke(
                pos, pressure, timestamp, x_tilt, y_tilt, rotation
            )
            if self.streaming_enabled:
                self.raw_stream_move.emit(pos.x(), pos.y(), pressure)

        elif event.type() == QTabletEvent.TabletRelease:
            # 笔抬起 - 结束当前笔画
            self._end_stroke()
            self._drawing = False
            if self.streaming_enabled:
                self.raw_stream_up.emit()

    # ---- 鼠标事件 (备用手写输入) ----

    def mousePressEvent(self, event: QMouseEvent):
        """鼠标按下 - 当手写笔不可用时作为后备"""
        if self._using_tablet:
            # 如果钢笔正在使用中则忽略鼠标
            return

        self._drawing = True
        pos = event.pos()
        pressure = 0.5  # 鼠标默认 50% 压感
        timestamp = self._get_timestamp()
        self._start_stroke(QPointF(pos), pressure, timestamp, 0, 0, 0)

    def mouseMoveEvent(self, event: QMouseEvent):
        if self._using_tablet:
            return
        if self._drawing:
            pos = event.pos()
            pressure = 0.5
            timestamp = self._get_timestamp()
            self._add_point_to_stroke(QPointF(pos), pressure, timestamp, 0, 0, 0)

    def mouseReleaseEvent(self, event: QMouseEvent):
        if self._using_tablet:
            self._using_tablet = False
            return
        if self._drawing:
            self._end_stroke()
            self._drawing = False

    # ---- 内部方法 ----

    def _get_timestamp(self) -> float:
        """获取高精度时间戳"""
        import time
        return time.perf_counter()

    def _start_stroke(self, pos: QPointF, pressure: float,
                      timestamp: float, x_tilt: float, y_tilt: float,
                      rotation: float):
        """开始新笔画"""
        self._save_undo_state()
        self._current_stroke = Stroke(
            color=self.pen_color.name(),
            pen_width=self.base_pen_width
        )
        self._current_stroke.add_point(
            pos.x(), pos.y(), pressure, timestamp,
            x_tilt, y_tilt, rotation
        )
        self.stroke_started.emit()

    def _add_point_to_stroke(self, pos: QPointF, pressure: float,
                             timestamp: float, x_tilt: float, y_tilt: float,
                             rotation: float):
        """向当前笔画添加采样点"""
        if self._current_stroke is None:
            return
        self._current_stroke.add_point(
            pos.x(), pos.y(), pressure, timestamp,
            x_tilt, y_tilt, rotation
        )
        self.stroke_updated.emit()
        self.update()  # 触发重绘

    def _end_stroke(self):
        """结束当前笔画"""
        if self._current_stroke and len(self._current_stroke.points) > 0:
            self.strokes.append(self._current_stroke)
        self._current_stroke = None
        self.stroke_finished.emit()
        self.update()

    def _save_undo_state(self):
        """保存当前状态到撤回栈"""
        # 序列化为快照
        snapshot = [
            Stroke.from_dict(s.to_dict()) for s in self.strokes
        ]
        self._undo_stack.append(snapshot)
        # 限制栈大小
        if len(self._undo_stack) > 200:
            self._undo_stack.pop(0)

    # ---- 渲染 ----

    def paintEvent(self, event: QPaintEvent):
        """绘制画布内容"""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)

        # 背景
        painter.fillRect(self.rect(), self.background_color)

        # 绘制网格参考线
        self._draw_grid(painter)

        # 绘制边界框
        self._draw_border(painter)

        # 绘制所有已完成的笔画
        for stroke in self.strokes:
            self._draw_stroke(painter, stroke)

        # 绘制当前正在进行的笔画
        if self._current_stroke and len(self._current_stroke.points) > 0:
            self._draw_stroke(painter, self._current_stroke)

        # 如果没有笔画，显示提示文字
        if not self.strokes and not self._current_stroke:
            self._draw_hint(painter)

        painter.end()

    def _draw_grid(self, painter: QPainter):
        """绘制浅色网格参考线"""
        painter.save()
        pen = QPen(QColor(220, 220, 220), 0.5)
        painter.setPen(pen)

        step = self._canvas_size // 10
        for i in range(0, self._canvas_size + 1, step):
            painter.drawLine(i, 0, i, self._canvas_size)
            painter.drawLine(0, i, self._canvas_size, i)

        # 中心十字线
        center_pen = QPen(QColor(200, 200, 200), 1)
        painter.setPen(center_pen)
        cx = self._canvas_size // 2
        cy = self._canvas_size // 2
        painter.drawLine(cx, 0, cx, self._canvas_size)
        painter.drawLine(0, cy, self._canvas_size, cy)

        painter.restore()

    def _draw_border(self, painter: QPainter):
        """绘制画布边界"""
        painter.save()
        pen = QPen(QColor(100, 100, 100), 2)
        painter.setPen(pen)
        painter.drawRect(0, 0, self._canvas_size - 1, self._canvas_size - 1)
        painter.restore()

    def _draw_stroke(self, painter: QPainter, stroke: Stroke):
        """绘制单个笔画，使用可变线宽表现压感"""
        if len(stroke.points) < 1:
            return

        painter.save()
        color = QColor(stroke.color)
        base_w = stroke.pen_width

        if len(stroke.points) == 1:
            # 单个点 - 画一个小圆
            pt = stroke.points[0]
            w = max(self.min_pen_width,
                    min(self.max_pen_width,
                        base_w * (pt.pressure * 2.0 + 0.3)))
            painter.setPen(Qt.NoPen)
            color.setAlphaF(min(1.0, pt.pressure * 1.2))
            painter.setBrush(QBrush(color))
            painter.drawEllipse(QPointF(pt.x, pt.y), w / 2, w / 2)
        else:
            # 多个点 - 逐段绘制
            for i in range(1, len(stroke.points)):
                p0 = stroke.points[i - 1]
                p1 = stroke.points[i]

                # 线宽由压感决定
                avg_pressure = (p0.pressure + p1.pressure) * 0.5
                w = max(self.min_pen_width,
                        min(self.max_pen_width,
                            base_w * (avg_pressure * 3.0 + 0.2)))

                # 透明度也由压感影响
                alpha = min(1.0, avg_pressure * 1.3 + 0.1)

                pen = QPen(color, w, Qt.SolidLine,
                           Qt.RoundCap, Qt.RoundJoin)
                color.setAlphaF(alpha)
                pen.setColor(color)
                painter.setPen(pen)
                painter.drawLine(
                    QPointF(int(p0.x), int(p0.y)),
                    QPointF(int(p1.x), int(p1.y))
                )

        painter.restore()

    def _draw_hint(self, painter: QPainter):
        """绘制提示文字"""
        painter.save()
        painter.setPen(QColor(180, 180, 180))
        font = QFont("Microsoft YaHei", 16)
        painter.setFont(font)
        painter.drawText(
            self.rect(), Qt.AlignCenter,
            "在此区域用手写笔书写\n(Deco 640)"
        )
        painter.restore()

    # ---- 公开方法 ----

    def undo(self) -> bool:
        """撤回上一个笔画"""
        if self._undo_stack:
            prev_state = self._undo_stack.pop()
            self.strokes = prev_state
            self.update()
            return True
        return False

    def clear(self):
        """清空所有笔画"""
        self._save_undo_state()
        self.strokes.clear()
        self._current_stroke = None
        self.update()

    def set_pen_color(self, color: QColor):
        """设置画笔颜色"""
        self.pen_color = color

    def set_pen_width(self, width: float):
        """设置基础笔宽"""
        self.base_pen_width = max(0.5, min(20.0, width))

    def load_strokes(self, strokes: List[Stroke]):
        """加载笔画（用于打开文件）"""
        self._save_undo_state()
        self.strokes = strokes
        self.update()

    def get_all_strokes(self) -> List[Stroke]:
        """获取所有笔画（包括当前未完成的）"""
        result = list(self.strokes)
        if self._current_stroke and len(self._current_stroke.points) > 0:
            result.append(self._current_stroke)
        return result

    def get_stroke_count(self) -> int:
        """获取笔画数量"""
        return len(self.strokes)

    def get_total_points(self) -> int:
        """获取总采样点数"""
        return sum(len(s.points) for s in self.strokes)

    def can_undo(self) -> bool:
        """是否可以撤回"""
        return len(self._undo_stack) > 0
