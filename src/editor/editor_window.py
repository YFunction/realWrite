"""
editor_window.py — GCode 点云编辑器窗口

可作为独立窗口打开，也可嵌入到 MainWindow 中。
提供完整的菜单栏、工具栏和快捷键支持。
"""

import os
from typing import Optional

from PyQt5.QtWidgets import (
    QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QMenuBar, QMenu, QAction, QFileDialog, QMessageBox,
    QToolBar, QStatusBar, QLabel, QInputDialog, QDialog,
    QDoubleSpinBox, QFormLayout, QDialogButtonBox, QGroupBox,
    QComboBox, QPushButton, QCheckBox, QSpinBox, QSplitter
)
from PyQt5.QtCore import Qt, QSize, pyqtSignal
from PyQt5.QtGui import QKeySequence, QIcon

from .editor_widget import EditorWidget, TopView2D, GLView3D
from .editor_core import EditorCore, Command, TransformPointsCommand
from .gcode_document import GCodeDocument
from .transform import TransformManager
from .tools import EditTools


# ──── 辅助对话框 ────

class ZGradientDialog(QDialog):
    """Z 轴渐变对话框"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Z 轴渐变")
        self.setModal(True)

        layout = QFormLayout(self)

        self.z_start = QDoubleSpinBox()
        self.z_start.setRange(-50, 10)
        self.z_start.setValue(0.0)
        self.z_start.setDecimals(2)
        self.z_start.setSuffix(" mm")
        layout.addRow("起始 Z:", self.z_start)

        self.z_end = QDoubleSpinBox()
        self.z_end.setRange(-50, 10)
        self.z_end.setValue(-2.0)
        self.z_end.setDecimals(2)
        self.z_end.setSuffix(" mm")
        layout.addRow("终止 Z:", self.z_end)

        self.curve = QComboBox()
        self.curve.addItems(["linear", "ease_in", "ease_out", "ease_in_out"])
        layout.addRow("曲线:", self.curve)

        btn = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        btn.accepted.connect(self.accept)
        btn.rejected.connect(self.reject)
        layout.addRow(btn)

    def get_values(self) -> dict:
        return {
            "z_start": self.z_start.value(),
            "z_end": self.z_end.value(),
            "curve": self.curve.currentText(),
        }


class TransformDialog(QDialog):
    """空间变换对话框"""

    def __init__(self, parent=None, title="空间变换"):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setModal(True)
        self.setMinimumWidth(350)

        self._mode = title
        layout = QVBoxLayout(self)

        if "平移" in title or "移动" in title:
            self._build_translate(layout)
        elif "旋转" in title:
            self._build_rotate(layout)
        elif "缩放" in title:
            self._build_scale(layout)
        elif "镜像" in title:
            self._build_mirror(layout)

        btn = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        btn.accepted.connect(self.accept)
        btn.rejected.connect(self.reject)
        layout.addWidget(btn)

    def _build_translate(self, layout):
        form = QFormLayout()
        self.dx = QDoubleSpinBox()
        self.dx.setRange(-1000, 1000); self.dx.setValue(0); self.dx.setSuffix(" mm")
        form.addRow("Δ X:", self.dx)
        self.dy = QDoubleSpinBox()
        self.dy.setRange(-1000, 1000); self.dy.setValue(0); self.dy.setSuffix(" mm")
        form.addRow("Δ Y:", self.dy)
        layout.addLayout(form)

    def _build_rotate(self, layout):
        form = QFormLayout()
        self.angle = QDoubleSpinBox()
        self.angle.setRange(-360, 360); self.angle.setValue(0); self.angle.setSuffix("°")
        form.addRow("角度:", self.angle)
        self.cx = QDoubleSpinBox()
        self.cx.setRange(-1000, 1000); self.cx.setValue(50); self.cx.setSuffix(" mm")
        form.addRow("中心 X:", self.cx)
        self.cy = QDoubleSpinBox()
        self.cy.setRange(-1000, 1000); self.cy.setValue(50); self.cy.setSuffix(" mm")
        form.addRow("中心 Y:", self.cy)
        layout.addLayout(form)

    def _build_scale(self, layout):
        form = QFormLayout()
        self.sx = QDoubleSpinBox()
        self.sx.setRange(0.01, 100); self.sx.setValue(1.0); self.sx.setDecimals(3)
        form.addRow("缩放 X:", self.sx)
        self.sy = QDoubleSpinBox()
        self.sy.setRange(0.01, 100); self.sy.setValue(1.0); self.sy.setDecimals(3)
        form.addRow("缩放 Y:", self.sy)
        layout.addLayout(form)

    def _build_mirror(self, layout):
        form = QFormLayout()
        self.axis = QComboBox()
        self.axis.addItems(["沿 X 轴 (左右翻转)", "沿 Y 轴 (上下翻转)",
                             "沿 X=0 线", "沿 Y=0 线"])
        form.addRow("镜像轴:", self.axis)
        self.reverse_cb = QCheckBox("同时反转路径时序")
        form.addRow("", self.reverse_cb)
        layout.addLayout(form)


class FShapingDialog(QDialog):
    """F 值塑形对话框"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("F 值塑形")
        self.setModal(True)

        layout = QVBoxLayout(self)

        self.mode = QComboBox()
        self.mode.addItems(["S 型加减速", "正弦波抖动"])
        layout.addWidget(QLabel("模式:"))
        layout.addWidget(self.mode)

        self.amplitude = QDoubleSpinBox()
        self.amplitude.setRange(10, 5000)
        self.amplitude.setValue(300)
        self.amplitude.setSuffix(" mm/min")
        layout.addWidget(QLabel("幅度:"))
        layout.addWidget(self.amplitude)

        self.frequency = QDoubleSpinBox()
        self.frequency.setRange(0.5, 20)
        self.frequency.setValue(3.0)
        self.frequency.setDecimals(1)
        layout.addWidget(QLabel("频率:"))
        layout.addWidget(self.frequency)

        btn = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        btn.accepted.connect(self.accept)
        btn.rejected.connect(self.reject)
        layout.addWidget(btn)


# ──── 编辑器窗口 ────

class EditorWindow(QMainWindow):
    """GCode 点云编辑器独立窗口"""

    APP_TITLE = "RealWrite — GCode 点云编辑器"

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(self.APP_TITLE)
        self.setMinimumSize(1100, 700)

        # 编辑器核心 Widget
        self._editor = EditorWidget()
        self.setCentralWidget(self._editor)
        self._core = self._editor.core

        self._create_menus()
        self._create_statusbar()
        self._create_toolbar()

        # 连接修改信号
        self._editor.document_modified.connect(self._update_status)

    def _create_menus(self):
        menubar = self.menuBar()

        # ── 文件 ──
        file_menu = menubar.addMenu("文件(&F)")

        open_action = QAction("打开 GCode...", self)
        open_action.setShortcut(QKeySequence("Ctrl+Shift+O"))
        open_action.triggered.connect(self._open_gcode)
        file_menu.addAction(open_action)

        import_action = QAction("导入 GCode 文本...", self)
        import_action.triggered.connect(self._import_gcode_text)
        file_menu.addAction(import_action)

        file_menu.addSeparator()

        save_action = QAction("导出 GCode...", self)
        save_action.setShortcut(QKeySequence("Ctrl+Shift+E"))
        save_action.triggered.connect(self._export_gcode)
        file_menu.addAction(save_action)

        save_json_action = QAction("保存编辑器文档...", self)
        save_json_action.triggered.connect(self._save_document)
        file_menu.addAction(save_json_action)

        load_json_action = QAction("加载编辑器文档...", self)
        load_json_action.triggered.connect(self._load_document)
        file_menu.addAction(load_json_action)

        file_menu.addSeparator()

        close_action = QAction("关闭编辑器", self)
        close_action.triggered.connect(self.close)
        file_menu.addAction(close_action)

        # ── 编辑 ──
        edit_menu = menubar.addMenu("编辑(&E)")

        undo_action = QAction("撤销", self)
        undo_action.setShortcut(QKeySequence.Undo)
        undo_action.triggered.connect(self._core.undo)
        edit_menu.addAction(undo_action)

        redo_action = QAction("重做", self)
        redo_action.setShortcut(QKeySequence("Ctrl+Y"))
        redo_action.triggered.connect(self._core.redo)
        edit_menu.addAction(redo_action)

        edit_menu.addSeparator()

        select_all_action = QAction("全选", self)
        select_all_action.setShortcut(QKeySequence.SelectAll)
        select_all_action.triggered.connect(self._core.select_all)
        edit_menu.addAction(select_all_action)

        invert_action = QAction("反选", self)
        invert_action.setShortcut(QKeySequence("Ctrl+I"))
        invert_action.triggered.connect(lambda: self._core.selection.invert(self._core.document))
        edit_menu.addAction(invert_action)

        clear_sel_action = QAction("清除选择", self)
        clear_sel_action.setShortcut(QKeySequence("Escape"))
        clear_sel_action.triggered.connect(self._core.selection.clear)
        edit_menu.addAction(clear_sel_action)

        edit_menu.addSeparator()

        del_action = QAction("删除选中点", self)
        del_action.setShortcut(QKeySequence.Delete)
        del_action.triggered.connect(self._delete_selected)
        edit_menu.addAction(del_action)

        # ── 变换 ──
        transform_menu = menubar.addMenu("变换(&T)")

        translate_action = QAction("XY 平移...", self)
        translate_action.setShortcut(QKeySequence("Ctrl+T"))
        translate_action.triggered.connect(lambda: self._show_transform_dialog("平移"))
        transform_menu.addAction(translate_action)

        rotate_action = QAction("旋转...", self)
        rotate_action.setShortcut(QKeySequence("Ctrl+R"))
        rotate_action.triggered.connect(lambda: self._show_transform_dialog("旋转"))
        transform_menu.addAction(rotate_action)

        scale_action = QAction("非均匀缩放...", self)
        scale_action.triggered.connect(lambda: self._show_transform_dialog("缩放"))
        transform_menu.addAction(scale_action)

        mirror_action = QAction("镜像翻转...", self)
        mirror_action.triggered.connect(lambda: self._show_transform_dialog("镜像"))
        transform_menu.addAction(mirror_action)

        transform_menu.addSeparator()

        zg_action = QAction("Z 轴渐变...", self)
        zg_action.triggered.connect(self._show_z_gradient)
        transform_menu.addAction(zg_action)

        # ── 工具 ──
        tools_menu = menubar.addMenu("工具(&L)")

        reverse_action = QAction("路径反转", self)
        reverse_action.triggered.connect(self._reverse_selected)
        tools_menu.addAction(reverse_action)

        tools_menu.addSeparator()

        f_shape_action = QAction("F 值塑形...", self)
        f_shape_action.triggered.connect(self._show_f_shaping)
        tools_menu.addAction(f_shape_action)

        resample_action = QAction("自适应重采样", self)
        resample_action.triggered.connect(self._resample_selected)
        tools_menu.addAction(resample_action)

        tools_menu.addSeparator()

        snap_action = QAction("端点磁吸", self)
        snap_action.triggered.connect(self._snap_endpoints)
        tools_menu.addAction(snap_action)

        # 选择过滤
        sel_menu = menubar.addMenu("选择(&S)")

        sel_z_action = QAction("按 Z 值选取...", self)
        sel_z_action.triggered.connect(self._select_by_z)
        sel_menu.addAction(sel_z_action)

        sel_f_action = QAction("按 F 值选取...", self)
        sel_f_action.triggered.connect(self._select_by_f)
        sel_menu.addAction(sel_f_action)

    def _create_toolbar(self):
        toolbar = QToolBar("编辑器工具栏")
        toolbar.setMovable(False)
        self.addToolBar(toolbar)

        toolbar.addAction(QAction("📂 打开", self, triggered=self._open_gcode))
        toolbar.addAction(QAction("📤 导出", self, triggered=self._export_gcode))
        toolbar.addSeparator()
        toolbar.addAction(QAction("↩ 撤销", self, triggered=self._core.undo))
        toolbar.addAction(QAction("↪ 重做", self, triggered=self._core.redo))

    def _create_statusbar(self):
        self._statusbar = QStatusBar()
        self.setStatusBar(self._statusbar)
        self._status_label = QLabel("就绪")
        self._statusbar.addWidget(self._status_label)

    def _update_status(self):
        doc = self._core.document
        undo_desc = self._core.undo_description or "无"
        self._status_label.setText(
            f"笔画: {doc.stroke_count} | 点: {doc.total_points} | "
            f"选中: {self._core.selection.count} | "
            f"撤销栈: {len(self._core._undo_stack)}"
        )

    # ── 文件操作 ──

    def load_gcode_file(self, filepath: str):
        """从外部直接加载文件"""
        self._editor.load_gcode(filepath)
        self.setWindowTitle(f"{os.path.basename(filepath)} — {self.APP_TITLE}")
        self._status_label.setText(f"已加载: {filepath}")

    def _open_gcode(self):
        filepath, _ = QFileDialog.getOpenFileName(
            self, "打开 GCode 文件", "",
            "GCode Files (*.gcode *.nc *.ngc);;All Files (*)"
        )
        if filepath:
            self.load_gcode_file(filepath)

    def _import_gcode_text(self):
        text, ok = QInputDialog.getMultiLineText(
            self, "导入 GCode 文本", "粘贴 GCode 内容:"
        )
        if ok and text.strip():
            self._editor.load_gcode_text(text)
            self._status_label.setText("已导入 GCode 文本")

    def _export_gcode(self):
        if not self._core.document.strokes:
            QMessageBox.information(self, "提示", "文档为空，无内容可导出")
            return

        filepath, _ = QFileDialog.getSaveFileName(
            self, "导出 GCode", "edited_output.gcode",
            "GCode Files (*.gcode *.nc *.ngc);;All Files (*)"
        )
        if filepath:
            if self._editor.export_gcode(filepath):
                self._status_label.setText(f"已导出: {filepath}")
            else:
                QMessageBox.critical(self, "错误", "导出失败")

    def _save_document(self):
        filepath, _ = QFileDialog.getSaveFileName(
            self, "保存编辑器文档", "editor_doc.json",
            "JSON Files (*.json);;All Files (*)"
        )
        if filepath:
            self._core.save_document_json(filepath)
            self._status_label.setText(f"已保存: {filepath}")

    def _load_document(self):
        filepath, _ = QFileDialog.getOpenFileName(
            self, "加载编辑器文档", "",
            "JSON Files (*.json);;All Files (*)"
        )
        if filepath:
            self._core.load_document_json(filepath)
            self._editor._on_document_loaded()

    # ── 变换 ──

    def _show_transform_dialog(self, mode: str):
        dlg = TransformDialog(self, mode)
        if dlg.exec_() != QDialog.Accepted:
            return

        old_snapshot = self._core.snapshot()
        selected = self._core.get_selected_points()

        if not selected:
            # 如果未选中，应用于全部
            targets = []
            for s in self._core.document.strokes:
                targets.extend(s.points)
        else:
            targets = [pt for _, pt in selected]

        if not targets:
            QMessageBox.information(self, "提示", "没有可变换的点")
            return

        if "平移" in mode:
            TransformManager.translate_xy(targets, dlg.dx.value(), dlg.dy.value())
            desc = f"平移 ΔX={dlg.dx.value():.1f} ΔY={dlg.dy.value():.1f}"
        elif "旋转" in mode:
            TransformManager.rotate(targets,
                (dlg.cx.value(), dlg.cy.value()), dlg.angle.value())
            desc = f"旋转 {dlg.angle.value():.1f}°"
        elif "缩放" in mode:
            TransformManager.scale(targets, dlg.sx.value(), dlg.sy.value())
            desc = f"缩放 X={dlg.sx.value():.2f} Y={dlg.sy.value():.2f}"
        elif "镜像" in mode:
            axis_idx = dlg.axis.currentIndex()
            if axis_idx in (0, 2):  # 沿 X 轴
                bbox = self._core.document.get_bounding_box()
                ax = (bbox[0] + bbox[2]) / 2.0
                TransformManager.mirror_x(targets, ax)
            else:  # 沿 Y 轴
                bbox = self._core.document.get_bounding_box()
                ay = (bbox[1] + bbox[3]) / 2.0
                TransformManager.mirror_y(targets, ay)
            desc = "镜像翻转"

        self._core.document.rebuild_all_indices()
        self._core.execute(TransformPointsCommand(
            desc, old_snapshot, lambda d: None
        ))
        # 手动触发文档修改后的更新
        self._editor._on_modified()

    def _show_z_gradient(self):
        dlg = ZGradientDialog(self)
        if dlg.exec_() != QDialog.Accepted:
            return

        vals = dlg.get_values()
        old_snapshot = self._core.snapshot()

        selected = self._core.get_selected_points()
        if selected:
            targets = [pt for _, pt in selected]
        else:
            targets = []
            for s in self._core.document.strokes:
                targets.extend(s.points)

        if targets:
            EditTools.z_ramp(targets, vals["z_start"], vals["z_end"], vals["curve"])
            desc = f"Z 渐变 [{vals['z_start']:.1f}→{vals['z_end']:.1f}] {vals['curve']}"
            self._core.execute(TransformPointsCommand(desc, old_snapshot, lambda d: None))
            self._editor._on_modified()

    # ── 工具 ──

    def _delete_selected(self):
        selected = self._core.get_selected_points()
        if not selected:
            return

        from .editor_core import DeletePointsCommand
        deleted = []
        for sid, pt in selected:
            deleted.append((sid, pt.index, pt.copy()))

        cmd = DeletePointsCommand(deleted)
        self._core.execute(cmd)
        self._editor._on_modified()

    def _reverse_selected(self):
        stroke_ids = list(self._core.selection.get_stroke_ids())
        if not stroke_ids:
            reply = QMessageBox.question(
                self, "全部反转", "未选中笔画，是否反转所有笔画？",
                QMessageBox.Yes | QMessageBox.No
            )
            if reply == QMessageBox.Yes:
                stroke_ids = [s.stroke_id for s in self._core.document.strokes]
            else:
                return

        old_snapshot = self._core.snapshot()
        EditTools.reverse_selected(self._core.document, stroke_ids)
        self._core.execute(TransformPointsCommand(
            f"反转 {len(stroke_ids)} 个笔画", old_snapshot, lambda d: None
        ))
        self._editor._on_modified()

    def _show_f_shaping(self):
        dlg = FShapingDialog(self)
        if dlg.exec_() != QDialog.Accepted:
            return

        selected = self._core.get_selected_points()
        if selected:
            targets = [pt for _, pt in selected]
        else:
            targets = []
            for s in self._core.document.strokes:
                targets.extend(s.points)

        if not targets:
            return

        old_snapshot = self._core.snapshot()
        mode_idx = dlg.mode.currentIndex()

        if mode_idx == 0:
            # S 型加减速
            f_vals = [p.f for p in targets if p.f > 0]
            f_min = min(f_vals) if f_vals else 500
            f_max = max(f_vals) if f_vals else 3000
            EditTools.f_s_curve(targets, f_min, f_max)
            desc = "F S 型加减速"
        else:
            # 正弦波抖动
            EditTools.f_sine_jitter(targets, dlg.amplitude.value(), dlg.frequency.value())
            desc = f"F 正弦抖动 ±{dlg.amplitude.value():.0f}"

        self._core.execute(TransformPointsCommand(desc, old_snapshot, lambda d: None))
        self._editor._on_modified()

    def _resample_selected(self):
        stroke_ids = list(self._core.selection.get_stroke_ids())
        if not stroke_ids:
            stroke_ids = [s.stroke_id for s in self._core.document.strokes]

        old_snapshot = self._core.snapshot()
        for s in self._core.document.strokes:
            if s.stroke_id in stroke_ids:
                new_pts = EditTools.resample_adaptive(s)
                s.points = new_pts
        self._core.document.rebuild_all_indices()
        self._core.execute(TransformPointsCommand(
            f"重采样 {len(stroke_ids)} 个笔画", old_snapshot, lambda d: None
        ))
        self._editor._on_modified()

    def _snap_endpoints(self):
        old_snapshot = self._core.snapshot()
        count = EditTools.endpoint_snap(self._core.document)
        if count > 0:
            self._core.execute(TransformPointsCommand(
                f"端点磁吸 {count} 处", old_snapshot, lambda d: None
            ))
            self._editor._on_modified()
        else:
            self._status_label.setText("没有需要吸附的端点")

    # ── 选择过滤 ──

    def _select_by_z(self):
        op, ok1 = QInputDialog.getItem(
            self, "按 Z 值选择", "条件:",
            ["Z > 阈值", "Z < 阈值", "Z >= 阈值", "Z <= 阈值"],
            0, False
        )
        if not ok1:
            return

        threshold, ok2 = QInputDialog.getDouble(
            self, "阈值", "Z 阈值 (mm):", -1.0, -50, 10, 2
        )
        if not ok2:
            return

        op_map = {
            "Z > 阈值": "gt", "Z < 阈值": "lt",
            "Z >= 阈值": "gte", "Z <= 阈值": "lte",
        }
        add = QMessageBox.question(
            self, "模式", "追加到当前选择？", QMessageBox.Yes | QMessageBox.No
        ) == QMessageBox.Yes

        self._core.selection.select_by_z(
            self._core.document, op_map[op], threshold, add
        )
        self._editor._on_selection_changed()

    def _select_by_f(self):
        op, ok1 = QInputDialog.getItem(
            self, "按 F 值选择", "条件:",
            ["F > 阈值", "F < 阈值", "F >= 阈值", "F <= 阈值"],
            0, False
        )
        if not ok1:
            return

        threshold, ok2 = QInputDialog.getDouble(
            self, "阈值", "F 阈值 (mm/min):", 1000, 0, 50000, 0
        )
        if not ok2:
            return

        op_map = {
            "F > 阈值": "gt", "F < 阈值": "lt",
            "F >= 阈值": "gte", "F <= 阈值": "lte",
        }
        add = QMessageBox.question(
            self, "模式", "追加到当前选择？", QMessageBox.Yes | QMessageBox.No
        ) == QMessageBox.Yes

        self._core.selection.select_by_f(
            self._core.document, op_map[op], threshold, add
        )
        self._editor._on_selection_changed()
