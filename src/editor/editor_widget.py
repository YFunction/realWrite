"""
editor_widget.py — 编辑器可视化组件

双视图 + 时间轴 + 属性面板的集成 Widget。
- 2D 俯视图：QGraphicsView 显示笔画布局
- 3D 透视图：QOpenGLWidget 显示 Z 轴深度
- 物理笔触渲染：Z→线宽，F→透明度
"""

import math
from typing import List, Tuple, Optional, Set

from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QSplitter, QPushButton,
    QLabel, QSlider, QGroupBox, QGridLayout, QDoubleSpinBox,
    QComboBox, QCheckBox, QScrollArea, QFrame, QSizePolicy,
    QMessageBox
)
from PyQt5.QtCore import Qt, QPointF, QRectF, pyqtSignal, QTimer, QLineF
from PyQt5.QtGui import (
    QPainter, QPen, QBrush, QColor, QPainterPath,
    QPaintEvent, QMouseEvent, QWheelEvent, QKeyEvent,
    QFont, QTransform, QPolygonF, QFontMetrics
)

from .gcode_document import GCodeDocument, GCodeStroke, GCodePoint
from .editor_core import EditorCore
from .selection import SelectionManager


# ──── 颜色工具 ────

def _z_to_color(z: float, z_min: float, z_max: float) -> QColor:
    """Z 深度 → 颜色热力图（浅刻→灰，深刻→黑）"""
    z_range = z_max - z_min
    if z_range < 0.001:
        t = 0.5
    else:
        t = (z - z_min) / z_range  # 0=最浅，1=最深
    # 从浅灰到深黑
    v = int(200 - t * 180)
    return QColor(v, v, v)


def _f_to_alpha(f: float, f_min: float, f_max: float) -> float:
    """F 进给 → 透明度（快=轻/飞白，慢=浓）"""
    f_range = f_max - f_min
    if f_range < 0.1:
        t = 0.7
    else:
        t = (f - f_min) / f_range  # 0=最慢/浓, 1=最快/轻
    # 慢速 0.9 不透明，快速 0.15 透明
    return max(0.1, 1.0 - t * 0.85)


# ──── 2D 俯视图 ────

class TopView2D(QWidget):
    """2D 正交俯视图 — 显示笔画的 XY 平面投影"""

    point_clicked = pyqtSignal(int, int, bool)      # stroke_id, idx, add
    stroke_clicked = pyqtSignal(int, bool)           # stroke_id, add
    rect_selection = pyqtSignal(float, float, float, float, bool)  # x1,y1,x2,y2,add
    view_changed = pyqtSignal()

    MIN_ZOOM = 0.05
    MAX_ZOOM = 20.0
    GRID_MAJOR_MM = 10.0

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(300, 300)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)

        self._doc: Optional[GCodeDocument] = None
        self._selection: Optional[SelectionManager] = None

        # 视口变换
        self._pan_x = 0.0
        self._pan_y = 0.0
        self._zoom = 1.0

        # 渲染选项
        self._show_points = True
        self._show_grid = True
        self._show_labels = True
        self._color_by_z = True
        self._width_by_z = True

        # 交互状态
        self._drag_mode = ""  # '', 'pan', 'select_rect', 'select_lasso'
        self._drag_start: Optional[QPointF] = None
        self._drag_current: Optional[QPointF] = None
        self._lasso_points: List[QPointF] = []
        self._last_mouse_pos: Optional[QPointF] = None

    # ── 数据绑定 ──

    def set_document(self, doc: GCodeDocument):
        self._doc = doc
        self.update()

    def set_selection(self, sel: SelectionManager):
        self._selection = sel
        self.update()

    # ── 坐标变换 ──

    def _world_to_screen(self, wx: float, wy: float) -> QPointF:
        """世界坐标 (mm) → 屏幕坐标 (px)"""
        sx = (wx + self._pan_x) * self._zoom + self.width() / 2.0
        sy = (-wy + self._pan_y) * self._zoom + self.height() / 2.0
        return QPointF(sx, sy)

    def _screen_to_world(self, sx: float, sy: float) -> Tuple[float, float]:
        """屏幕坐标 (px) → 世界坐标 (mm)"""
        wx = (sx - self.width() / 2.0) / self._zoom - self._pan_x
        wy = -((sy - self.height() / 2.0) / self._zoom - self._pan_y)
        return wx, wy

    # ── 渲染 ──

    def paintEvent(self, event: QPaintEvent):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)

        # 背景
        painter.fillRect(self.rect(), QColor(250, 250, 250))

        # 网格
        if self._show_grid:
            self._draw_grid(painter)

        # 笔画
        if self._doc:
            for stroke in self._doc.strokes:
                self._draw_stroke(painter, stroke)

        # 选中高亮
        if self._selection and self._doc:
            self._draw_selection(painter)

        # 框选拖影
        if self._drag_mode == "select_rect" and self._drag_start and self._drag_current:
            self._draw_rubber_band(painter)

        # 套索拖影
        if self._drag_mode == "select_lasso" and len(self._lasso_points) >= 2:
            self._draw_lasso(painter)

        painter.end()

    def _draw_grid(self, painter: QPainter):
        """绘制毫米网格"""
        painter.save()

        # 计算可见范围
        w_bl = self._screen_to_world(0, self.height())
        w_tr = self._screen_to_world(self.width(), 0)
        w_min_x, w_max_y = w_bl
        w_max_x, w_min_y = w_tr

        grid_step = self.GRID_MAJOR_MM
        # 根据 zoom 调整网格间距
        if self._zoom < 0.2:
            grid_step = 50.0
        elif self._zoom < 0.5:
            grid_step = 20.0
        elif self._zoom > 3.0:
            grid_step = 1.0

        # 大网格
        pen = QPen(QColor(220, 220, 220), 0.5)
        painter.setPen(pen)

        x_start = int(w_min_x / grid_step) * grid_step
        x = x_start
        while x <= w_max_x:
            sp = self._world_to_screen(x, 0)
            painter.drawLine(
                QPointF(sp.x(), 0), QPointF(sp.x(), self.height())
            )
            x += grid_step

        y_start = int(w_min_y / grid_step) * grid_step
        y = y_start
        while y <= w_max_y:
            sp = self._world_to_screen(0, y)
            painter.drawLine(
                QPointF(0, sp.y()), QPointF(self.width(), sp.y())
            )
            y += grid_step

        # 坐标轴（青色）
        axis_pen = QPen(QColor(180, 200, 220), 1.5)
        painter.setPen(axis_pen)
        origin = self._world_to_screen(0, 0)
        painter.drawLine(QPointF(origin.x(), 0), QPointF(origin.x(), self.height()))
        painter.drawLine(QPointF(0, origin.y()), QPointF(self.width(), origin.y()))

        painter.restore()

    def _draw_stroke(self, painter: QPainter, stroke: GCodeStroke):
        """绘制单个笔画 — 物理笔触效果"""
        if len(stroke.points) < 1:
            return

        painter.save()

        # 计算 Z 和 F 范围
        all_z = [p.z for p in stroke.points]
        z_min, z_max = min(all_z), max(all_z)
        all_f = [p.f for p in stroke.points if p.f > 0]
        f_min, f_max = (min(all_f), max(all_f)) if all_f else (500, 3000)

        base_color = QColor(stroke.color)

        for i in range(1, len(stroke.points)):
            p0 = stroke.points[i]
            p1 = stroke.points[i - 1]

            s0 = self._world_to_screen(p0.x, p0.y)
            s1 = self._world_to_screen(p1.x, p1.y)

            avg_z = (p0.z + p1.z) * 0.5
            avg_f = (p0.f + p1.f) * 0.5 if (p0.f > 0 or p1.f > 0) else 1000

            # 线宽 = Z 映射
            if self._width_by_z:
                w = 1.0 + abs(avg_z) * 4.0
            else:
                w = 2.0
            w = max(0.5, min(15.0, w))

            # 颜色和透明度
            if self._color_by_z:
                color = _z_to_color(avg_z, z_min, z_max)
            else:
                color = base_color

            alpha = _f_to_alpha(avg_f, f_min, f_max)
            color.setAlphaF(alpha)

            pen = QPen(color, w, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
            painter.setPen(pen)
            painter.drawLine(s0, s1)

        # 端点标记
        if self._show_points and self._zoom > 0.3:
            pt_color = QColor(100, 100, 255, 120)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QBrush(pt_color))
            for pt in stroke.points:
                sp = self._world_to_screen(pt.x, pt.y)
                r = max(2.0, 3.0 * self._zoom)
                painter.drawEllipse(sp, r, r)

        painter.restore()

    def _draw_selection(self, painter: QPainter):
        """高亮选中点"""
        if not self._doc:
            return

        painter.save()
        painter.setPen(Qt.NoPen)

        stroke_map = {s.stroke_id: s for s in self._doc.strokes}

        for stroke_id, pt_idx in self._selection.selected_indices:
            stroke = stroke_map.get(stroke_id)
            if stroke:
                pt = stroke.get_point(pt_idx)
                if pt:
                    sp = self._world_to_screen(pt.x, pt.y)
                    # 外圈
                    painter.setBrush(QColor(0, 120, 255, 80))
                    painter.drawEllipse(sp, 6, 6)
                    # 内圈
                    painter.setBrush(QColor(0, 120, 255, 200))
                    painter.drawEllipse(sp, 3, 3)

        painter.restore()

    def _draw_rubber_band(self, painter: QPainter):
        """框选虚线框"""
        painter.save()
        pen = QPen(QColor(0, 120, 255), 1.5, Qt.DashLine)
        painter.setPen(pen)
        painter.setBrush(QColor(0, 120, 255, 30))
        rect = QRectF(self._drag_start, self._drag_current).normalized()
        painter.drawRect(rect)
        painter.restore()

    def _draw_lasso(self, painter: QPainter):
        """套索路径"""
        painter.save()
        pen = QPen(QColor(255, 100, 0), 2, Qt.SolidLine)
        painter.setPen(pen)
        path = QPainterPath()
        path.moveTo(self._lasso_points[0])
        for pt in self._lasso_points[1:]:
            path.lineTo(pt)
        path.closeSubpath()
        painter.drawPath(path)
        painter.restore()

    # ── 交互 ──

    def mousePressEvent(self, event: QMouseEvent):
        pos = event.pos()

        if event.button() == Qt.MiddleButton or \
           (event.button() == Qt.LeftButton and event.modifiers() & Qt.ControlModifier):
            self._drag_mode = "pan"
            self._drag_start = QPointF(pos)
            self.setCursor(Qt.ClosedHandCursor)
            return

        if event.button() == Qt.LeftButton:
            if event.modifiers() & Qt.ShiftModifier:
                add = True
            else:
                add = False

            # 命中测试 → 点击选点
            wx, wy = self._screen_to_world(pos.x(), pos.y())
            hit = self._hit_test(wx, wy)
            if hit:
                sid, pidx = hit
                self.point_clicked.emit(sid, pidx, add)
                return

            # 命中测试 → 笔画级选
            stroke_hit = self._hit_test_stroke(wx, wy)
            if stroke_hit is not None:
                self.stroke_clicked.emit(stroke_hit, add)
                return

            # 否则开始框选
            self._drag_mode = "select_rect"
            self._drag_start = QPointF(pos)
            self._drag_current = QPointF(pos)

    def mouseMoveEvent(self, event: QMouseEvent):
        pos = event.pos()

        if self._drag_mode == "pan" and self._drag_start:
            delta = QPointF(pos) - self._drag_start
            self._pan_x += delta.x() / self._zoom
            self._pan_y -= delta.y() / self._zoom
            self._drag_start = QPointF(pos)
            self.update()

        elif self._drag_mode == "select_rect":
            self._drag_current = QPointF(pos)
            self.update()

        elif self._drag_mode == "select_lasso":
            self._lasso_points.append(QPointF(pos))
            self.update()

    def mouseReleaseEvent(self, event: QMouseEvent):
        if self._drag_mode == "pan":
            self._drag_mode = ""
            self.setCursor(Qt.ArrowCursor)

        elif self._drag_mode == "select_rect" and self._drag_start:
            add = bool(event.modifiers() & Qt.ShiftModifier)
            sp1 = self._drag_start
            sp2 = QPointF(event.pos())
            w1 = self._screen_to_world(sp1.x(), sp1.y())
            w2 = self._screen_to_world(sp2.x(), sp2.y())
            x1, x2 = min(w1[0], w2[0]), max(w1[0], w2[0])
            y1, y2 = min(w1[1], w2[1]), max(w1[1], w2[1])
            self.rect_selection.emit(x1, y1, x2, y2, add)
            self._drag_mode = ""
            self._drag_start = None
            self._drag_current = None
            self.update()

    def wheelEvent(self, event: QWheelEvent):
        """滚轮缩放"""
        factor = 1.1 if event.angleDelta().y() > 0 else 0.9
        new_zoom = self._zoom * factor
        if self.MIN_ZOOM <= new_zoom <= self.MAX_ZOOM:
            # 以鼠标位置为中心缩放
            mx, my = event.pos().x(), event.pos().y()
            wx_before = self._screen_to_world(mx, my)
            self._zoom = new_zoom
            wx_after = self._screen_to_world(mx, my)
            self._pan_x += wx_before[0] - wx_after[0]
            self._pan_y += wx_before[1] - wx_after[1]
            self.view_changed.emit()
            self.update()

    def keyPressEvent(self, event: QKeyEvent):
        if event.key() == Qt.Key_Space:
            self.setCursor(Qt.OpenHandCursor)
        elif event.key() == Qt.Key_Escape:
            self._drag_mode = ""
            self._lasso_points.clear()
            self.update()
        super().keyPressEvent(event)

    def keyReleaseEvent(self, event: QKeyEvent):
        if event.key() == Qt.Key_Space:
            self.setCursor(Qt.ArrowCursor)
        super().keyReleaseEvent(event)

    def _hit_test(self, wx: float, wy: float, radius: float = 2.0) -> Optional[Tuple[int, int]]:
        """点命中测试 → (stroke_id, point_index)"""
        if not self._doc:
            return None
        best = None
        best_dist = float("inf")
        for s in self._doc.strokes:
            for pt in s.points:
                d = math.hypot(pt.x - wx, pt.y - wy)
                screen_d = d * self._zoom
                if screen_d < radius * 3 and d < best_dist:
                    best_dist = d
                    best = (s.stroke_id, pt.index)
        return best

    def _hit_test_stroke(self, wx: float, wy: float, radius: float = 5.0) -> Optional[int]:
        """笔画命中测试 → stroke_id"""
        if not self._doc:
            return None
        for s in self._doc.strokes:
            for i in range(1, len(s.points)):
                p0, p1 = s.points[i - 1], s.points[i]
                d = self._dist_to_segment(wx, wy, p0.x, p0.y, p1.x, p1.y)
                if d < radius / self._zoom:
                    return s.stroke_id
        return None

    @staticmethod
    def _dist_to_segment(px, py, x1, y1, x2, y2):
        """点到线段的最短距离"""
        dx, dy = x2 - x1, y2 - y1
        if dx == 0 and dy == 0:
            return math.hypot(px - x1, py - y1)
        t = max(0, min(1, ((px - x1) * dx + (py - y1) * dy) / (dx * dx + dy * dy)))
        nx, ny = x1 + t * dx, y1 + t * dy
        return math.hypot(px - nx, py - ny)

    def fit_view(self):
        """自适应视图：显示所有笔画"""
        if not self._doc:
            return
        bbox = self._doc.get_bounding_box()
        mnx, mny, mxx, mxy = bbox
        ww = mxx - mnx or 100.0
        wh = mxy - mny or 100.0

        # 确保有边距
        ww *= 1.2
        wh *= 1.2

        self._zoom = min(
            self.width() / max(ww, 1),
            self.height() / max(wh, 1),
        )
        cx = (mnx + mxx) / 2.0
        cy = (mny + mxy) / 2.0
        self._pan_x = -cx
        self._pan_y = -cy
        self.view_changed.emit()
        self.update()


# ──── 3D 透视图 ────

class GLView3D(QWidget):
    """
    3D 透视视图 — 使用 QPainter 做伪 3D 投影。

    实现：
    - 球坐标轨道相机（azimuth / elevation / distance）
    - 正交投影 + 透视投影可选
    - 笔画渲染为带状（宽度映射 Z）
    - 地面网格参考面
    """

    stroke_clicked = pyqtSignal(int, bool)
    view_changed = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(300, 300)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)

        self._doc: Optional[GCodeDocument] = None
        self._selection: Optional[SelectionManager] = None

        # 相机参数（球坐标）
        self._cam_dist = 200.0     # 轨道半径
        self._cam_azimuth = 45.0   # 水平角 (度)
        self._cam_elevation = 30.0 # 仰角 (度)
        self._cam_target_x = 50.0   # 观察目标
        self._cam_target_y = 50.0
        self._cam_target_z = -1.0

        # 投影
        self._perspective = True

        # 交互
        self._drag_mode = ""
        self._last_pos: Optional[QPointF] = None

        # 渲染选项
        self._show_grid_3d = True
        self._show_axes = True
        self._ribbon_width_scale = 2.0

    def set_document(self, doc: GCodeDocument):
        self._doc = doc
        self.update()

    def set_selection(self, sel: SelectionManager):
        self._selection = sel
        self.update()

    # ── 3D 投影 ──

    def _world_to_screen_3d(self, wx: float, wy: float, wz: float) -> QPointF:
        """3D 世界坐标 → 2D 屏幕坐标"""
        # 球坐标 → 笛卡尔相机位置
        az = math.radians(self._cam_azimuth)
        el = math.radians(self._cam_elevation)

        cam_x = self._cam_target_x + self._cam_dist * math.cos(el) * math.sin(az)
        cam_y = self._cam_target_y + self._cam_dist * math.cos(el) * math.cos(az)
        cam_z = self._cam_target_z + self._cam_dist * math.sin(el)

        # 简易透视投影
        if self._perspective:
            # 相机看向目标
            dx = wx - cam_x
            dy = wy - cam_y
            dz = wz - cam_z

            # 相机局部坐标系
            forward = (
                self._cam_target_x - cam_x,
                self._cam_target_y - cam_y,
                self._cam_target_z - cam_z,
            )
            f_len = math.sqrt(sum(v * v for v in forward))
            if f_len > 0:
                forward = tuple(v / f_len for v in forward)

            # up 向量
            up = (0, 0, 1)
            # right = cross(forward, up)
            right = (
                forward[1] * up[2] - forward[2] * up[1],
                forward[2] * up[0] - forward[0] * up[2],
                forward[0] * up[1] - forward[1] * up[0],
            )

            # 投影平面距离
            proj_dist = 300.0 / (self._cam_dist + 100.0) * self._cam_dist

            # 内积计算屏幕坐标
            dot_right = dx * right[0] + dy * right[1] + dz * right[2]
            dot_up = dx * up[0] + dy * up[1] + dz * up[2]
            dot_forward = dx * forward[0] + dy * forward[1] + dz * forward[2]

            if dot_forward > 0.1:
                scale = proj_dist / dot_forward
            else:
                scale = proj_dist / 0.1

            sx = self.width() / 2.0 + dot_right * scale
            sy = self.height() / 2.0 - dot_up * scale
        else:
            # 正交投影（俯视简化）
            sx = self.width() / 2.0 + (wx - self._cam_target_x) * 2.0
            sy = self.height() / 2.0 - (wy - self._cam_target_y) * 2.0 - wz * 10.0

        return QPointF(sx, sy)

    # ── 渲染 ──

    def paintEvent(self, event: QPaintEvent):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.fillRect(self.rect(), QColor(35, 35, 40))

        if self._show_grid_3d:
            self._draw_ground_grid(painter)

        if self._doc:
            # 按 Z 排序笔画（远的先画）
            strokes_sorted = sorted(
                self._doc.strokes,
                key=lambda s: s.avg_z,
                reverse=True,
            )
            for stroke in strokes_sorted:
                self._draw_stroke_3d(painter, stroke)

        if self._show_axes:
            self._draw_axes(painter)

        if self._selection and self._doc:
            self._draw_selection_3d(painter)

        painter.end()

    def _draw_ground_grid(self, painter: QPainter):
        """地面网格"""
        painter.save()
        pen = QPen(QColor(60, 60, 65), 0.5)
        painter.setPen(pen)

        for i in range(0, 200, 10):
            p1 = self._world_to_screen_3d(i, 0, 0)
            p2 = self._world_to_screen_3d(i, 200, 0)
            painter.drawLine(p1, p2)

            p1 = self._world_to_screen_3d(0, i, 0)
            p2 = self._world_to_screen_3d(200, i, 0)
            painter.drawLine(p1, p2)

        painter.restore()

    def _draw_axes(self, painter: QPainter):
        """坐标轴指示器"""
        painter.save()
        # 原点
        o = self._world_to_screen_3d(0, 0, 0)
        # X 轴（红）
        painter.setPen(QPen(QColor(255, 80, 80), 2))
        painter.drawLine(o, self._world_to_screen_3d(20, 0, 0))
        # Y 轴（绿）
        painter.setPen(QPen(QColor(80, 255, 80), 2))
        painter.drawLine(o, self._world_to_screen_3d(0, 20, 0))
        # Z 轴（蓝）
        painter.setPen(QPen(QColor(80, 80, 255), 2))
        painter.drawLine(o, self._world_to_screen_3d(0, 0, 10))
        painter.restore()

    def _draw_stroke_3d(self, painter: QPainter, stroke: GCodeStroke):
        """3D 笔画渲染 — 带状效果"""
        if len(stroke.points) < 2:
            # 单点
            if stroke.points:
                pt = stroke.points[0]
                sp = self._world_to_screen_3d(pt.x, pt.y, pt.z)
                painter.setPen(Qt.NoPen)
                painter.setBrush(QColor(200, 200, 200))
                painter.drawEllipse(sp, 3, 3)
            return

        painter.save()

        all_z = [p.z for p in stroke.points]
        z_min, z_max = min(all_z), max(all_z)

        for i in range(1, len(stroke.points)):
            p0, p1 = stroke.points[i - 1], stroke.points[i]
            s0 = self._world_to_screen_3d(p0.x, p0.y, p0.z)
            s1 = self._world_to_screen_3d(p1.x, p1.y, p1.z)

            avg_z = (p0.z + p1.z) * 0.5
            w = 1.5 + abs(avg_z) * self._ribbon_width_scale

            color = _z_to_color(avg_z, z_min, z_max)

            pen = QPen(color, w, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
            painter.setPen(pen)
            painter.drawLine(s0, s1)

        painter.restore()

    def _draw_selection_3d(self, painter: QPainter):
        """3D 选中高亮"""
        if not self._doc:
            return
        painter.save()
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(255, 200, 0, 200))
        stroke_map = {s.stroke_id: s for s in self._doc.strokes}
        for stroke_id, pt_idx in self._selection.selected_indices:
            stroke = stroke_map.get(stroke_id)
            if stroke:
                pt = stroke.get_point(pt_idx)
                if pt:
                    sp = self._world_to_screen_3d(pt.x, pt.y, pt.z)
                    painter.drawEllipse(sp, 4, 4)
        painter.restore()

    # ── 交互 ──

    def mousePressEvent(self, event: QMouseEvent):
        self._last_pos = QPointF(event.pos())
        if event.button() == Qt.LeftButton:
            self._drag_mode = "orbit"
        elif event.button() == Qt.MiddleButton:
            self._drag_mode = "pan"

    def mouseMoveEvent(self, event: QMouseEvent):
        if not self._last_pos:
            return
        delta = QPointF(event.pos()) - self._last_pos
        self._last_pos = QPointF(event.pos())

        if self._drag_mode == "orbit":
            self._cam_azimuth += delta.x() * 0.5
            self._cam_elevation = max(-89.0, min(89.0,
                self._cam_elevation + delta.y() * 0.5))
            self.update()

        elif self._drag_mode == "pan":
            # 平移观察目标
            self._cam_target_x -= delta.x() * 0.5
            self._cam_target_y += delta.y() * 0.5
            self.update()

    def mouseReleaseEvent(self, event: QMouseEvent):
        self._drag_mode = ""

    def wheelEvent(self, event: QWheelEvent):
        if event.angleDelta().y() > 0:
            self._cam_dist *= 0.9
        else:
            self._cam_dist *= 1.1
        self._cam_dist = max(10.0, min(1000.0, self._cam_dist))
        self.update()

    def reset_view(self):
        """重置视角"""
        self._cam_dist = 200.0
        self._cam_azimuth = 45.0
        self._cam_elevation = 30.0
        self._cam_target_x = 50.0
        self._cam_target_y = 50.0
        self._cam_target_z = -1.0
        self.update()


# ──── 编辑器主 Widget ────

class EditorWidget(QWidget):
    """
    编辑器主 Widget — 整合双视图 + 工具栏 + 属性面板。
    """

    document_modified = pyqtSignal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._core = EditorCore()

        # 连接信号
        self._core.on_modified = self._on_modified
        self._core.on_selection_changed = self._on_selection_changed
        self._core.on_document_loaded = self._on_document_loaded

        self._init_ui()

    def _init_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(4)

        # ── 工具栏 ──
        toolbar = QHBoxLayout()

        self._tool_label = QLabel("工具:")
        toolbar.addWidget(self._tool_label)

        self._btn_select = QPushButton("▶ 选择")
        self._btn_select.setCheckable(True)
        self._btn_select.setChecked(True)
        self._btn_select.clicked.connect(lambda: self._set_tool("select"))
        toolbar.addWidget(self._btn_select)

        self._btn_move = QPushButton("↔ 移动")
        self._btn_move.setCheckable(True)
        self._btn_move.clicked.connect(lambda: self._set_tool("move"))
        toolbar.addWidget(self._btn_move)

        self._btn_add = QPushButton("+ 加点")
        self._btn_add.setCheckable(True)
        self._btn_add.clicked.connect(lambda: self._set_tool("add"))
        toolbar.addWidget(self._btn_add)

        self._btn_delete = QPushButton("− 删点")
        self._btn_delete.setCheckable(True)
        self._btn_delete.clicked.connect(lambda: self._set_tool("delete"))
        toolbar.addWidget(self._btn_delete)

        toolbar.addSpacing(12)

        undo_btn = QPushButton("↩ 撤销")
        undo_btn.clicked.connect(self._core.undo)
        toolbar.addWidget(undo_btn)

        redo_btn = QPushButton("↪ 重做")
        redo_btn.clicked.connect(self._core.redo)
        toolbar.addWidget(redo_btn)

        toolbar.addSpacing(12)

        fit_btn = QPushButton("⊞ 适应")
        fit_btn.setToolTip("自适应视图")
        fit_btn.clicked.connect(lambda: self._top_view.fit_view())
        toolbar.addWidget(fit_btn)

        reset_3d_btn = QPushButton("🔄 重置3D")
        reset_3d_btn.setToolTip("重置3D视角")
        reset_3d_btn.clicked.connect(lambda: self._gl_view.reset_view())
        toolbar.addWidget(reset_3d_btn)

        self._tool_status = QLabel("")
        self._tool_status.setStyleSheet("color: #666;")
        toolbar.addWidget(self._tool_status)
        toolbar.addStretch()

        layout.addLayout(toolbar)

        # ── 双视图 (QSplitter) ──
        splitter = QSplitter(Qt.Horizontal)

        # 左侧：2D 俯视图
        left_widget = QWidget()
        left_layout = QVBoxLayout(left_widget)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_label = QLabel("2D 俯视图")
        left_label.setStyleSheet("font-weight: bold; padding: 2px 4px;")
        left_layout.addWidget(left_label)

        self._top_view = TopView2D()
        self._top_view.set_document(self._core.document)
        self._top_view.set_selection(self._core.selection)
        left_layout.addWidget(self._top_view)
        splitter.addWidget(left_widget)

        # 右侧：3D 透视图
        right_widget = QWidget()
        right_layout = QVBoxLayout(right_widget)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_label = QLabel("3D 透视图")
        right_label.setStyleSheet("font-weight: bold; padding: 2px 4px;")
        right_layout.addWidget(right_label)

        self._gl_view = GLView3D()
        self._gl_view.set_document(self._core.document)
        self._gl_view.set_selection(self._core.selection)
        right_layout.addWidget(self._gl_view)
        splitter.addWidget(right_widget)

        splitter.setSizes([500, 500])
        layout.addWidget(splitter, stretch=1)

        # ── 信息栏 ──
        info_bar = QHBoxLayout()
        self._info_label = QLabel("未加载文档")
        info_bar.addWidget(self._info_label)
        info_bar.addStretch()

        self._sel_label = QLabel("选中: 0")
        info_bar.addWidget(self._sel_label)
        layout.addLayout(info_bar)

        # 连接2D视图交互信号
        self._top_view.point_clicked.connect(self._on_point_clicked)
        self._top_view.stroke_clicked.connect(self._on_stroke_clicked)
        self._top_view.rect_selection.connect(self._on_rect_selection)

        # 连接3D视图交互信号
        self._gl_view.stroke_clicked.connect(self._on_stroke_clicked)

    # ── 公开 API ──

    @property
    def core(self) -> EditorCore:
        return self._core

    def load_gcode(self, filepath: str):
        """加载 GCode 文件"""
        self._core.load_gcode_file(filepath)
        self._top_view.fit_view()

    def load_gcode_text(self, text: str):
        """加载 GCode 文本"""
        self._core.load_gcode_text(text)
        self._top_view.fit_view()

    def export_gcode(self, filepath: str) -> bool:
        return self._core.save_gcode(filepath)

    def undo(self):
        self._core.undo()

    def redo(self):
        self._core.redo()

    # ── 内部 ──

    def _set_tool(self, tool: str):
        """切换工具"""
        for btn, name in [
            (self._btn_select, "select"),
            (self._btn_move, "move"),
            (self._btn_add, "add"),
            (self._btn_delete, "delete"),
        ]:
            btn.setChecked(name == tool)
            if name == tool:
                btn.setStyleSheet(
                    "QPushButton:checked { background: #2196F3; color: white; "
                    "font-weight: bold; border-radius: 3px; }"
                )
            else:
                btn.setStyleSheet("")

    def _on_point_clicked(self, stroke_id: int, point_idx: int, add: bool):
        self._core.selection.select_point(stroke_id, point_idx, add)
        self._core._notify_selection_changed()

    def _on_stroke_clicked(self, stroke_id: int, add: bool):
        self._core.select_stroke(stroke_id)

    def _on_rect_selection(self, x1, y1, x2, y2, add):
        self._core.selection.select_rect(
            self._core.document, x1, y1, x2, y2, add
        )
        self._core._notify_selection_changed()

    def _on_modified(self):
        doc = self._core.document
        self._info_label.setText(
            f"笔画: {doc.stroke_count} | 点: {doc.total_points}"
        )
        self._top_view.update()
        self._gl_view.update()
        self.document_modified.emit(True)

    def _on_selection_changed(self):
        sel = self._core.selection
        self._sel_label.setText(f"选中: {sel.count}")
        self._top_view.update()
        self._gl_view.update()

    def _on_document_loaded(self):
        self._top_view.set_document(self._core.document)
        self._gl_view.set_document(self._core.document)
        self._top_view.fit_view()
        self._on_modified()
