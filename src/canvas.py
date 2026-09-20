"""
canvas.py - 绘图画布

核心画布组件，负责：
1. 接收并处理手写笔 QTabletEvent（位置/压感/倾斜）
2. 渲染所有笔画（压感影响线宽和透明度）
3. 实时流式发送指令到机械臂（可选）
4. 速度自适应连续密度插值：目标点间距 = f(书写速度)，
   快写→密间距→多点，慢写→疏间距→少点，输出密度连续变化
"""

import math
from collections import deque
from PyQt5.QtWidgets import QWidget, QSizePolicy
from PyQt5.QtCore import Qt, QPointF, QRectF, pyqtSignal, QTimer
from PyQt5.QtGui import (
    QPainter, QPen, QBrush, QColor, QPainterPath,
    QPaintEvent, QTabletEvent, QMouseEvent, QFont
)

from .stroke import Stroke
from typing import List, Optional, Callable, Tuple, Any, Dict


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

        # 速度自适应连续密度采样
        # ─────────────────────────────
        # 原理：目标点间距 = f(书写速度)，f 是 C¹ 连续单调递减函数。
        #
        #   慢写（精雕、顿笔）→ spacing_max → 硬件原始密度，不插值
        #   快写（连笔、飞白）→ spacing_min → 密集采样捕捉细节
        #
        # 插值数量 n = round(相邻硬件点距离 / 目标间距) - 1
        # 该值随速度和距离连续变化，不存在离散"倍率"。
        #
        # 速度估算：滑动窗口移动平均，消除逐点抖动。
        # ─────────────────────────────
        self.target_spacing_min = 0.4    # 最高密度时的目标点间距 (px)
        self.target_spacing_max = 2.0    # 最低密度时的目标点间距 (px)
        self.interp_speed_low = 25.0     # 低于此速度(px/s)使用最大间距（不插值）
        self.interp_speed_high = 400.0   # 达到此速度(px/s)时使用最小间距
        self.max_interp_per_seg = 10     # 单段最多插入点数（安全上限）
        self._speed_window = deque(maxlen=8)  # 瞬时速度滑动窗口（≈40-60ms）
        self._last_raw_point: Optional[Dict] = None

        # 批量重绘定时器 — 避免高频点导致渲染卡顿
        self._needs_repaint = False
        self._repaint_timer = QTimer(self)
        self._repaint_timer.setInterval(16)  # ~60fps
        self._repaint_timer.timeout.connect(self._do_repaint)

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
        # 记录首点，清空速度历史，供后续插值使用
        self._speed_window.clear()
        self._last_raw_point = {
            'x': pos.x(), 'y': pos.y(),
            'pressure': pressure, 'timestamp': timestamp,
            'x_tilt': x_tilt, 'y_tilt': y_tilt, 'rotation': rotation,
        }
        # 启动批量重绘定时器
        self._repaint_timer.start()
        self._needs_repaint = False
        self.stroke_started.emit()

    def _calc_target_spacing(self, smoothed_speed: float) -> float:
        """
        将平滑速度连续映射到目标点间距。

        映射管道：
          smoothed_speed → clamp → [0,1] → 余弦缓出 → [spacing_max, spacing_min]

        速度区间（800px 画布 ≈ 100mm 实际尺寸）：
          ≤ 25 px/s   : 停笔/极慢精雕 → spacing_max (3.0 px) → 不插值
          25 ~ 200    : 正常书写      → 间距平滑收缩
          200 ~ 400   : 快速连笔      → 间距快速缩小 → 密集插值
          ≥ 400 px/s  : 极速飞白      → spacing_min (0.5 px) → 最高密度

        C¹ 连续保证：在 low/high 两端一阶导数均为 0，间距变化无突变。

        Returns:
            目标点间距（像素），调用方用 距离/间距 得出插值数
        """
        if smoothed_speed <= self.interp_speed_low:
            return self.target_spacing_max
        if smoothed_speed >= self.interp_speed_high:
            return self.target_spacing_min

        # 归一化到 [0, 1]
        t = (smoothed_speed - self.interp_speed_low) / (
            self.interp_speed_high - self.interp_speed_low
        )
        # 余弦缓出：C¹ 连续，两端导数为 0
        smooth_t = 0.5 - 0.5 * math.cos(t * math.pi)

        # 连续映射：spacing_max（慢速）→ spacing_min（快速）
        spacing = self.target_spacing_max - smooth_t * (
            self.target_spacing_max - self.target_spacing_min
        )
        return spacing

    def _add_point_to_stroke(self, pos: QPointF, pressure: float,
                             timestamp: float, x_tilt: float, y_tilt: float,
                             rotation: float):
        """向当前笔画添加采样点 — 连续密度插值，每点携带书写速度"""
        if self._current_stroke is None:
            return

        prev = self._last_raw_point
        if prev is not None:
            # ── 1. 瞬时速度 + 滑动窗口平滑 ──
            dt = timestamp - prev['timestamp']
            dx = pos.x() - prev['x']
            dy = pos.y() - prev['y']
            if dt > 0.0005:
                instant_speed = math.sqrt(dx * dx + dy * dy) / dt
            else:
                instant_speed = 0.0

            self._speed_window.append(instant_speed)
            smoothed_speed = sum(self._speed_window) / len(self._speed_window)

            # ── 2. 平滑速度 → 目标点间距（连续函数） ──
            target_spacing = self._calc_target_spacing(smoothed_speed)

            # ── 3. 距离 ÷ 间距 → 插值段数（连续变化） ──
            dist = math.sqrt(dx * dx + dy * dy)
            if target_spacing > 0.0 and dist > target_spacing:
                n_segments = max(1, round(dist / target_spacing))
                n_interp = min(n_segments - 1, self.max_interp_per_seg)
            else:
                n_interp = 0

            # ── 4. 生成插值点，每个点携带平滑后的书写速度 ──
            if n_interp > 0:
                n_segments = n_interp + 1  # 总段数（含最终硬件点）
                px, py = prev['x'], prev['y']
                pp, pts = prev['pressure'], prev['timestamp']
                pxt, pyt, pr = prev['x_tilt'], prev['y_tilt'], prev['rotation']

                for i in range(1, n_segments):
                    t = i / n_segments
                    ix = px + dx * t
                    iy = py + dy * t
                    ip = pp + (pressure - pp) * t
                    its = pts + dt * t
                    ixt = pxt + (x_tilt - pxt) * t
                    iyt = pyt + (y_tilt - pyt) * t
                    ir = pr + (rotation - pr) * t

                    self._current_stroke.add_point(
                        ix, iy, ip, its, ixt, iyt, ir,
                        speed=smoothed_speed
                    )

        # ── 5. 硬件采样点（同样携带平滑速度） ──
        # 重新计算 smoothed_speed（如果 prev 为 None 则用 0）
        if prev is not None:
            s = sum(self._speed_window) / len(self._speed_window)
        else:
            s = 0.0

        self._current_stroke.add_point(
            pos.x(), pos.y(), pressure, timestamp,
            x_tilt, y_tilt, rotation,
            speed=s
        )

        # 更新上一个硬件事件记录
        self._last_raw_point = {
            'x': pos.x(), 'y': pos.y(),
            'pressure': pressure, 'timestamp': timestamp,
            'x_tilt': x_tilt, 'y_tilt': y_tilt, 'rotation': rotation,
        }

        self.stroke_updated.emit()
        self._needs_repaint = True

    def _end_stroke(self):
        """结束当前笔画"""
        self._repaint_timer.stop()
        self._last_raw_point = None
        self._needs_repaint = False
        if self._current_stroke and len(self._current_stroke.points) > 0:
            self.strokes.append(self._current_stroke)
        self._current_stroke = None
        self.stroke_finished.emit()
        self.update()  # 最终完整重绘

    def _do_repaint(self):
        """定时器驱动的批量重绘 — 约 60fps，避免高频采样时渲染卡顿"""
        if self._needs_repaint:
            self._needs_repaint = False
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
        self._last_raw_point = None
        self._speed_window.clear()
        self._needs_repaint = False
        self._repaint_timer.stop()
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
