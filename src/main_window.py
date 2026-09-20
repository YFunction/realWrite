"""
main_window.py - 主窗口

整合所有组件：菜单栏、工具栏、画布、机械臂面板、状态栏。
"""

import os
import sys

from PyQt5.QtWidgets import (
    QMainWindow, QToolBar, QStatusBar, QMenuBar, QMenu,
    QFileDialog, QMessageBox, QWidget, QVBoxLayout,
    QHBoxLayout, QPushButton, QColorDialog, QSpinBox,
    QDoubleSpinBox, QLabel, QDialog, QTextEdit, QSizePolicy,
    QScrollArea, QSplitter, QAction, QCheckBox
)
from PyQt5.QtCore import Qt, QSize
from PyQt5.QtGui import QKeySequence, QColor, QIcon, QFont

from .canvas import DrawingCanvas
from .stroke import Stroke
from .file_manager import FileManager
from .gcode_generator import GCodeGenerator
from .settings_dialog import SettingsDialog
from .robot_controller import RobotController
from .robot_panel import RobotPanel
from .editor.editor_window import EditorWindow
from .editor.gcode_document import GCodeDocument, GCodeStroke, GCodePoint


class GCodePreviewDialog(QDialog):
    """GCode 预览对话框"""

    def __init__(self, parent, gcode_text: str):
        super().__init__(parent)
        self.setWindowTitle("GCode 预览")
        self.resize(700, 500)

        layout = QVBoxLayout(self)

        self.text_edit = QTextEdit()
        self.text_edit.setReadOnly(True)
        self.text_edit.setPlainText(gcode_text)
        self.text_edit.setFont(QFont("Consolas", 10))
        layout.addWidget(self.text_edit)

        btn_layout = QHBoxLayout()
        save_btn = QPushButton("保存 GCode")
        save_btn.clicked.connect(self._save_gcode)
        close_btn = QPushButton("关闭")
        close_btn.clicked.connect(self.close)
        btn_layout.addStretch()
        btn_layout.addWidget(save_btn)
        btn_layout.addWidget(close_btn)
        layout.addLayout(btn_layout)

    def _save_gcode(self):
        filepath, _ = QFileDialog.getSaveFileName(
            self, "保存 GCode", "",
            "GCode Files (*.gcode *.nc *.ngc);;All Files (*)"
        )
        if filepath:
            FileManager.export_gcode(filepath, self.text_edit.toPlainText())
            QMessageBox.information(self, "成功", f"GCode 已保存到:\n{filepath}")


class MainWindow(QMainWindow):
    """RealWrite 主窗口"""

    APP_TITLE = "RealWrite - 3D GCode Generator"
    DEFAULT_CANVAS_SIZE = 800

    def __init__(self):
        super().__init__()

        # GCode 生成器
        self.gcode_gen = GCodeGenerator()

        # 机械臂控制器
        self.robot = RobotController()

        # 编辑器窗口引用（延迟创建）
        self._editor_window = None

        # 流式发送去重用
        self._last_stream_x = 0.0
        self._last_stream_y = 0.0
        self._last_stream_z = 0.0

        # 初始化日志文件
        from .log_manager import log
        log().set_log_file(os.path.join(
            os.path.dirname(os.path.dirname(__file__)), "logs", "realwrite.log"
        ))
        log().info("RealWrite 启动")

        # 当前文件路径
        self._current_filepath: str = ""

        # 初始化 UI
        self._init_ui()

        # 更新标题
        self._update_title()

    def _init_ui(self):
        """初始化界面"""
        self.setWindowTitle(self.APP_TITLE)
        self.setMinimumSize(1200, 700)

        # --- 中央部件：QSplitter 分左右 ---
        splitter = QSplitter(Qt.Horizontal)
        self.setCentralWidget(splitter)

        # 左侧：画布区域
        left_widget = QWidget()
        left_layout = QVBoxLayout(left_widget)
        left_layout.setContentsMargins(8, 8, 4, 8)

        scroll_area = QScrollArea()
        scroll_area.setWidgetResizable(True)
        scroll_area.setAlignment(Qt.AlignCenter)
        scroll_area.setStyleSheet("QScrollArea { border: none; background: #e0e0e0; }")

        self.canvas = DrawingCanvas(
            canvas_size=self.DEFAULT_CANVAS_SIZE
        )
        scroll_area.setWidget(self.canvas)

        left_layout.addWidget(scroll_area)
        splitter.addWidget(left_widget)

        # 右侧：机械臂控制面板
        self.robot_panel = RobotPanel(self.robot)
        splitter.addWidget(self.robot_panel)
        splitter.setSizes([950, 300])
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 1)

        # --- 菜单栏 ---
        self._create_menus()

        # --- 工具栏 ---
        self._create_toolbar()

        # --- 连接实时流式信号 ---
        self._connect_streaming()

        # --- 状态栏 ---
        self.status_bar = QStatusBar()
        self.setStatusBar(self.status_bar)
        self.status_label = QLabel("就绪 | 请用手写笔在画布上书写")
        self.status_bar.addWidget(self.status_label)

        # 永久信息
        self.points_label = QLabel("笔画: 0 | 点: 0")
        self.status_bar.addPermanentWidget(self.points_label)

        # 连接信号
        self.canvas.stroke_finished.connect(self._update_status)
        self.canvas.stroke_started.connect(lambda: self.status_label.setText("正在书写..."))

    def _create_menus(self):
        """创建菜单栏"""
        menubar = self.menuBar()

        # ---- 文件菜单 ----
        file_menu = menubar.addMenu("文件(&F)")

        new_action = QAction("新建(&N)", self)
        new_action.setShortcut(QKeySequence.New)
        new_action.triggered.connect(self._new_project)
        file_menu.addAction(new_action)

        open_action = QAction("打开(&O)...", self)
        open_action.setShortcut(QKeySequence.Open)
        open_action.triggered.connect(self._open_project)
        file_menu.addAction(open_action)

        save_action = QAction("保存(&S)", self)
        save_action.setShortcut(QKeySequence.Save)
        save_action.triggered.connect(self._save_project)
        file_menu.addAction(save_action)

        save_as_action = QAction("另存为(&A)...", self)
        save_as_action.setShortcut(QKeySequence.SaveAs)
        save_as_action.triggered.connect(self._save_project_as)
        file_menu.addAction(save_as_action)

        file_menu.addSeparator()

        import_svg_action = QAction("导入 SVG...", self)
        import_svg_action.triggered.connect(self._import_svg)
        file_menu.addAction(import_svg_action)

        export_svg_action = QAction("导出 SVG...", self)
        export_svg_action.triggered.connect(self._export_svg)
        file_menu.addAction(export_svg_action)

        file_menu.addSeparator()

        gcode_settings_action = QAction("GCode 导出设置...", self)
        gcode_settings_action.triggered.connect(self._show_settings)
        file_menu.addAction(gcode_settings_action)

        gcode_preview_action = QAction("预览 GCode", self)
        gcode_preview_action.setShortcut(QKeySequence("Ctrl+P"))
        gcode_preview_action.triggered.connect(self._preview_gcode)
        file_menu.addAction(gcode_preview_action)

        export_gcode_action = QAction("导出 GCode...", self)
        export_gcode_action.setShortcut(QKeySequence("Ctrl+E"))
        export_gcode_action.triggered.connect(self._export_gcode)
        file_menu.addAction(export_gcode_action)

        file_menu.addSeparator()

        exit_action = QAction("退出(&X)", self)
        exit_action.setShortcut(QKeySequence.Quit)
        exit_action.triggered.connect(self.close)
        file_menu.addAction(exit_action)

        # ---- 编辑菜单 ----
        edit_menu = menubar.addMenu("编辑(&E)")

        undo_action = QAction("撤回(&U)", self)
        undo_action.setShortcut(QKeySequence.Undo)
        undo_action.triggered.connect(self._undo)
        edit_menu.addAction(undo_action)

        clear_action = QAction("清空画布(&C)", self)
        clear_action.setShortcut(QKeySequence("Ctrl+Shift+C"))
        clear_action.triggered.connect(self._clear)
        edit_menu.addAction(clear_action)

        edit_menu.addSeparator()

        color_action = QAction("画笔颜色...", self)
        color_action.triggered.connect(self._choose_color)
        edit_menu.addAction(color_action)

        # ---- 视图菜单 ----
        view_menu = menubar.addMenu("视图(&V)")

        zoom_in_action = QAction("放大画布", self)
        zoom_in_action.setShortcut(QKeySequence.ZoomIn)
        zoom_in_action.triggered.connect(self._zoom_in)
        view_menu.addAction(zoom_in_action)

        zoom_out_action = QAction("缩小画布", self)
        zoom_out_action.setShortcut(QKeySequence.ZoomOut)
        zoom_out_action.triggered.connect(self._zoom_out)
        view_menu.addAction(zoom_out_action)

        zoom_reset_action = QAction("重置缩放", self)
        zoom_reset_action.setShortcut(QKeySequence("Ctrl+0"))
        zoom_reset_action.triggered.connect(self._zoom_reset)
        view_menu.addAction(zoom_reset_action)

        # ---- 编辑器菜单 ----
        editor_menu = menubar.addMenu("编辑器(&D)")

        open_editor_action = QAction("GCode 点云编辑器...", self)
        open_editor_action.setShortcut(QKeySequence("Ctrl+Shift+E"))
        open_editor_action.triggered.connect(self._open_editor)
        editor_menu.addAction(open_editor_action)

        editor_menu.addSeparator()

        import_to_editor_action = QAction("将当前笔画发送到编辑器", self)
        import_to_editor_action.triggered.connect(self._send_strokes_to_editor)
        editor_menu.addAction(import_to_editor_action)

        # ---- 帮助菜单 ----
        help_menu = menubar.addMenu("帮助(&H)")

        about_action = QAction("关于 RealWrite", self)
        about_action.triggered.connect(self._show_about)
        help_menu.addAction(about_action)

    def _create_toolbar(self):
        """创建工具栏"""
        toolbar = QToolBar("主工具栏")
        toolbar.setIconSize(QSize(24, 24))
        toolbar.setMovable(False)
        self.addToolBar(toolbar)

        # 新建
        new_btn = QPushButton("📄 新建")
        new_btn.setToolTip("新建项目")
        new_btn.clicked.connect(self._new_project)
        toolbar.addWidget(new_btn)

        # 打开
        open_btn = QPushButton("📂 打开")
        open_btn.setToolTip("打开 .rw 文件")
        open_btn.clicked.connect(self._open_project)
        toolbar.addWidget(open_btn)

        # 保存
        save_btn = QPushButton("💾 保存")
        save_btn.setToolTip("保存项目")
        save_btn.clicked.connect(self._save_project)
        toolbar.addWidget(save_btn)

        toolbar.addSeparator()

        # 撤回
        undo_btn = QPushButton("↩ 撤回")
        undo_btn.setToolTip("撤回上一笔")
        undo_btn.clicked.connect(self._undo)
        toolbar.addWidget(undo_btn)

        # 清空
        clear_btn = QPushButton("🗑 清空")
        clear_btn.setToolTip("清空画布")
        clear_btn.clicked.connect(self._clear)
        toolbar.addWidget(clear_btn)

        toolbar.addSeparator()

        # 颜色选择
        color_btn = QPushButton("🎨 颜色")
        color_btn.setToolTip("选择画笔颜色")
        color_btn.clicked.connect(self._choose_color)
        toolbar.addWidget(color_btn)

        # 笔宽调整
        toolbar.addWidget(QLabel(" 笔宽:"))
        self.pen_width_spin = QSpinBox()
        self.pen_width_spin.setRange(1, 20)
        self.pen_width_spin.setValue(3)
        self.pen_width_spin.setToolTip("基础笔宽 (压感会在此基础上变化)")
        self.pen_width_spin.valueChanged.connect(
            lambda v: self.canvas.set_pen_width(float(v))
        )
        toolbar.addWidget(self.pen_width_spin)
        toolbar.addWidget(QLabel("px"))

        # 进笔深度
        toolbar.addWidget(QLabel(" 深度:"))
        self.depth_spin = QDoubleSpinBox()
        self.depth_spin.setRange(-50, 0)
        self.depth_spin.setValue(self.gcode_gen.max_depth)
        self.depth_spin.setDecimals(1)
        self.depth_spin.setSingleStep(0.5)
        self.depth_spin.setSuffix(" mm")
        self.depth_spin.setToolTip("最大雕刻深度（负值，越负越深）")
        self.depth_spin.valueChanged.connect(self._on_depth_changed)
        toolbar.addWidget(self.depth_spin)

        toolbar.addSeparator()

        # GCode 相关
        gcode_settings_btn = QPushButton("⚙ 设置")
        gcode_settings_btn.setToolTip("GCode 导出设置")
        gcode_settings_btn.clicked.connect(self._show_settings)
        toolbar.addWidget(gcode_settings_btn)

        gcode_export_btn = QPushButton("📤 导出GCode")
        gcode_export_btn.setToolTip("导出为 GCode 文件")
        gcode_export_btn.clicked.connect(self._export_gcode)
        toolbar.addWidget(gcode_export_btn)

        gcode_preview_btn = QPushButton("👁 预览")
        gcode_preview_btn.setToolTip("预览 GCode")
        gcode_preview_btn.clicked.connect(self._preview_gcode)
        toolbar.addWidget(gcode_preview_btn)

        toolbar.addSeparator()

        # 实时发送开关
        self.stream_check = QCheckBox("实时发送机械臂")
        self.stream_check.setToolTip(
            "勾选后，书写时将实时发送指令到机械臂"
        )
        self.stream_check.setEnabled(False)
        self.stream_check.toggled.connect(self._toggle_streaming)
        toolbar.addWidget(self.stream_check)

        # 连接机器人面板信号
        self.robot_panel.robot_connected.connect(self._on_robot_connected)
        self.robot_panel.calibration_complete.connect(self._on_calibration_complete)

    # ---- 文件操作 ----

    def _new_project(self):
        """新建项目"""
        if self.canvas.get_stroke_count() > 0:
            reply = QMessageBox.question(
                self, "新建项目",
                "当前有未保存的内容，是否继续？",
                QMessageBox.Yes |
                QMessageBox.No
            )
            if reply == QMessageBox.No:
                return

        self.canvas.clear()
        self._current_filepath = ""
        self._update_title()
        self._update_status()

    def _open_project(self):
        """打开项目文件"""
        filepath, _ = QFileDialog.getOpenFileName(
            self, "打开项目", "",
            "RealWrite Files (*.rw);;All Files (*)"
        )
        if not filepath:
            return

        data = FileManager.load_project(filepath)
        if data is None:
            QMessageBox.critical(
                self, "错误", "无法打开文件，文件可能已损坏。"
            )
            return

        self.canvas.load_strokes(data["strokes"])
        self._current_filepath = filepath

        # 恢复 GCode 设置
        self.gcode_gen.scale = data.get("scale", 1.0)
        self.gcode_gen.origin_x = data.get("origin_x", 0.0)
        self.gcode_gen.origin_y = data.get("origin_y", 0.0)

        self._update_title()
        self._update_status()

    def _save_project(self):
        """保存项目"""
        if not self._current_filepath:
            return self._save_project_as()
        self._do_save(self._current_filepath)

    def _save_project_as(self):
        """另存为"""
        filepath, _ = QFileDialog.getSaveFileName(
            self, "保存项目", "untitled.rw",
            "RealWrite Files (*.rw);;All Files (*)"
        )
        if not filepath:
            return
        self._do_save(filepath)

    def _do_save(self, filepath: str):
        """执行保存"""
        success = FileManager.save_project(
            filepath,
            self.canvas.get_all_strokes(),
            self.canvas.canvas_size(),
            self.canvas.canvas_size(),
            scale=self.gcode_gen.scale,
            origin_x=self.gcode_gen.origin_x,
            origin_y=self.gcode_gen.origin_y,
        )
        if success:
            self._current_filepath = filepath
            self._update_title()
            self.status_label.setText(f"已保存: {os.path.basename(filepath)}")
        else:
            QMessageBox.critical(self, "错误", "保存失败！")

    def _import_svg(self):
        """导入 SVG"""
        filepath, _ = QFileDialog.getOpenFileName(
            self, "导入 SVG", "",
            "SVG Files (*.svg);;All Files (*)"
        )
        if not filepath:
            return

        strokes = FileManager.import_svg(filepath)
        if strokes:
            self.canvas.load_strokes(self.canvas.get_all_strokes() + strokes)
            self._update_status()
            self.status_label.setText(f"已导入: {os.path.basename(filepath)}")
        else:
            QMessageBox.warning(
                self, "导入失败",
                "无法解析 SVG 文件。\n目前仅支持简单的 M/L 路径命令。"
            )

    def _export_svg(self):
        """导出 SVG"""
        filepath, _ = QFileDialog.getSaveFileName(
            self, "导出 SVG", "",
            "SVG Files (*.svg);;All Files (*)"
        )
        if not filepath:
            return

        success = FileManager.export_svg(
            filepath,
            self.canvas.get_all_strokes(),
            self.canvas.canvas_size(),
            self.canvas.canvas_size(),
        )
        if success:
            self.status_label.setText(f"SVG 已导出: {os.path.basename(filepath)}")
        else:
            QMessageBox.critical(self, "错误", "导出 SVG 失败！")

    # ---- GCode 操作 ----

    def _show_settings(self):
        """显示 GCode 设置对话框"""
        dialog = SettingsDialog(
            self,
            scale=self.gcode_gen.scale,
            origin_x=self.gcode_gen.origin_x,
            origin_y=self.gcode_gen.origin_y,
            safe_z=self.gcode_gen.safe_z,
            surface_z=self.gcode_gen.surface_z,
            max_depth=self.gcode_gen.max_depth,
            feed_rate=self.gcode_gen.feed_rate,
            travel_feed=self.gcode_gen.travel_feed,
        )

        if dialog.exec_() == QDialog.Accepted:
            values = dialog.get_values()
            self.gcode_gen.scale = values["scale"]
            self.gcode_gen.origin_x = values["origin_x"]
            self.gcode_gen.origin_y = values["origin_y"]
            self.gcode_gen.safe_z = values["safe_z"]
            self.gcode_gen.surface_z = values["surface_z"]
            self.gcode_gen.max_depth = values["max_depth"]
            self.gcode_gen.feed_rate = values["feed_rate"]
            self.gcode_gen.travel_feed = values["travel_feed"]
            self.status_label.setText("GCode 设置已更新")

    def _preview_gcode(self):
        """预览 GCode"""
        strokes = self.canvas.get_all_strokes()
        if not strokes:
            QMessageBox.information(
                self, "提示", "画布为空，请先书写内容。"
            )
            return

        gcode_text = self.gcode_gen.generate(
            strokes,
            self.canvas.canvas_size(),
            self.canvas.canvas_size()
        )

        # 同时显示摘要
        summary = self.gcode_gen.preview_gcode_summary(strokes)
        QMessageBox.information(self, "GCode 摘要", summary)

        dialog = GCodePreviewDialog(self, gcode_text)
        dialog.exec_()

    def _export_gcode(self):
        """导出 GCode 文件"""
        strokes = self.canvas.get_all_strokes()
        if not strokes:
            QMessageBox.information(
                self, "提示", "画布为空，请先书写内容。"
            )
            return

        # 先显示设置对话框确认参数
        dialog = SettingsDialog(
            self,
            scale=self.gcode_gen.scale,
            origin_x=self.gcode_gen.origin_x,
            origin_y=self.gcode_gen.origin_y,
            safe_z=self.gcode_gen.safe_z,
            surface_z=self.gcode_gen.surface_z,
            max_depth=self.gcode_gen.max_depth,
            feed_rate=self.gcode_gen.feed_rate,
            travel_feed=self.gcode_gen.travel_feed,
        )

        if dialog.exec_() != QDialog.Accepted:
            return

        values = dialog.get_values()
        self.gcode_gen.scale = values["scale"]
        self.gcode_gen.origin_x = values["origin_x"]
        self.gcode_gen.origin_y = values["origin_y"]
        self.gcode_gen.safe_z = values["safe_z"]
        self.gcode_gen.surface_z = values["surface_z"]
        self.gcode_gen.max_depth = values["max_depth"]
        self.gcode_gen.feed_rate = values["feed_rate"]
        self.gcode_gen.travel_feed = values["travel_feed"]

        # 选择保存路径
        filepath, _ = QFileDialog.getSaveFileName(
            self, "导出 GCode", "output.gcode",
            "GCode Files (*.gcode *.nc *.ngc);;All Files (*)"
        )
        if not filepath:
            return

        gcode_text = self.gcode_gen.generate(
            strokes,
            self.canvas.canvas_size(),
            self.canvas.canvas_size()
        )

        success = FileManager.export_gcode(filepath, gcode_text)
        if success:
            self.status_label.setText(f"GCode 已导出: {os.path.basename(filepath)}")
            QMessageBox.information(
                self, "导出成功",
                f"GCode 已保存到:\n{filepath}"
            )
        else:
            QMessageBox.critical(self, "错误", "导出 GCode 失败！")

    # ---- 编辑操作 ----

    def _undo(self):
        """撤回"""
        if self.canvas.undo():
            self._update_status()
        else:
            self.status_label.setText("没有可撤回的操作")

    def _clear(self):
        """清空画布"""
        if self.canvas.get_stroke_count() > 0:
            reply = QMessageBox.question(
                self, "确认清空",
                "确定要清空画布吗？此操作可以撤回。",
                QMessageBox.Yes |
                QMessageBox.No
            )
            if reply != QMessageBox.Yes:
                return
        self.canvas.clear()
        self._update_status()

    def _choose_color(self):
        """选择画笔颜色"""
        color = QColorDialog.getColor(
            self.canvas.pen_color, self, "选择画笔颜色"
        )
        if color.isValid():
            self.canvas.set_pen_color(color)

    # ---- 实时流式发送 ----

    def _connect_streaming(self):
        """连接画布流式信号到处理函数"""
        self.canvas.raw_stream_down.connect(self._on_stream_down)
        self.canvas.raw_stream_move.connect(self._on_stream_move)
        self.canvas.raw_stream_up.connect(self._on_stream_up)

    def _on_robot_connected(self, connected: bool):
        """机械臂连接状态变化"""
        self.stream_check.setEnabled(connected)
        if not connected:
            self.stream_check.setChecked(False)
            self.canvas.streaming_enabled = False

    def _on_calibration_complete(self):
        """校准完成后自动开启实时发送"""
        self.stream_check.setChecked(True)

    def _on_depth_changed(self, value: float):
        """进笔深度调整"""
        self.gcode_gen.max_depth = value

    def _toggle_streaming(self, enabled: bool):
        """切换实时发送"""
        if enabled and not self.robot_panel.is_calibrated:
            QMessageBox.warning(
                self, "未校准",
                "请先在右侧面板中完成工作高度校准。"
            )
            self.stream_check.setChecked(False)
            return
        self.canvas.streaming_enabled = enabled
        if enabled:
            self.status_label.setText("🔴 实时发送中 — 书写将直接控制机械臂")
            # 发送绝对定位模式
            self.robot.send_command("G90")
            self.robot.send_command("G0 F3000")
        else:
            self.status_label.setText("实时发送已关闭")

    def _on_stream_down(self, x_px: float, y_px: float, pressure: float):
        """笔画开始：移动到起点并下笔"""
        if not self.canvas.streaming_enabled or not self.robot.is_connected:
            return
        cw = self.canvas.canvas_size()
        ch = self.canvas.canvas_size()
        mm_x, mm_y = self.gcode_gen._canvas_to_mm(x_px, y_px, cw, ch)
        z_gcode = self.gcode_gen._pressure_to_z(pressure)

        self._last_stream_x = mm_x
        self._last_stream_y = mm_y
        self._last_stream_z = z_gcode

        # G92后坐标系已对齐，直接用GCode值
        self.robot.send_command(f"G0 X{mm_x:.3f} Y{mm_y:.3f} Z{self.gcode_gen.safe_z:.3f} F3000")
        self.robot.send_command(f"G1 X{mm_x:.3f} Y{mm_y:.3f} Z{z_gcode:.3f} F2000")

    def _on_stream_move(self, x_px: float, y_px: float, pressure: float):
        """笔画进行中：跟随路径（去重：移动<0.3mm不发）"""
        if not self.canvas.streaming_enabled or not self.robot.is_connected:
            return
        cw = self.canvas.canvas_size()
        ch = self.canvas.canvas_size()
        mm_x, mm_y = self.gcode_gen._canvas_to_mm(x_px, y_px, cw, ch)
        z_gcode = self.gcode_gen._pressure_to_z(pressure)

        # 距离去重：太近就不发（0.05mm = 50μm 精度）
        dx = mm_x - self._last_stream_x
        dy = mm_y - self._last_stream_y
        dz = z_gcode - self._last_stream_z
        if dx*dx + dy*dy + dz*dz < 0.0025:  # 0.05mm 阈值
            return

        self._last_stream_x = mm_x
        self._last_stream_y = mm_y
        self._last_stream_z = z_gcode

        self.robot.send_command(f"G1 X{mm_x:.3f} Y{mm_y:.3f} Z{z_gcode:.3f} F3000")

    def _on_stream_up(self):
        """笔画结束：抬笔"""
        if not self.canvas.streaming_enabled or not self.robot.is_connected:
            return
        self.robot.send_command(f"G0 Z{self.gcode_gen.safe_z:.3f} F3000")

    # ---- 视图操作 ----

    def _zoom_in(self):
        """放大画布"""
        new_size = int(self.canvas.canvas_size() * 1.2)
        new_size = min(new_size, 2000)
        self._resize_canvas(new_size)

    def _zoom_out(self):
        """缩小画布"""
        new_size = int(self.canvas.canvas_size() * 0.8)
        new_size = max(new_size, 200)
        self._resize_canvas(new_size)

    def _zoom_reset(self):
        """重置画布大小"""
        self._resize_canvas(self.DEFAULT_CANVAS_SIZE)

    def _resize_canvas(self, size: int):
        """调整画布大小"""
        self.canvas.setFixedSize(size, size)
        self.canvas._canvas_size = size
        self.canvas.update()
        self.status_label.setText(f"画布尺寸: {size}×{size} px")

    # ---- 帮助 ----

    def _show_about(self):
        """关于对话框"""
        QMessageBox.about(
            self,
            "关于 RealWrite",
            "<h2>RealWrite</h2>"
            "<p>3D GCode Generator for Deco 640</p>"
            "<hr>"
            "<p>使用手写笔输入生成三维 GCode 程序。</p>"
            "<p><b>功能：</b></p>"
            "<ul>"
            "<li>✓ 手写笔位置/压感/倾斜采集</li>"
            "<li>✓ 压感映射 Z 轴深度</li>"
            "<li>✓ 速度映射进给速率</li>"
            "<li>✓ 可配置导出尺寸与原点</li>"
            "<li>✓ 保存/加载/导入/导出</li>"
            "<li>✓ SVG 支持</li>"
            "</ul>"
            "<p>© 2026 RealWrite</p>"
        )

    # ---- 辅助方法 ----

    def _update_title(self):
        """更新窗口标题"""
        modified = " *" if self.canvas.get_stroke_count() > 0 else ""
        if self._current_filepath:
            name = os.path.basename(self._current_filepath)
            self.setWindowTitle(f"{name}{modified} - {self.APP_TITLE}")
        else:
            self.setWindowTitle(f"未命名{modified} - {self.APP_TITLE}")

    def _update_status(self):
        """更新状态栏"""
        strokes = self.canvas.get_stroke_count()
        points = self.canvas.get_total_points()
        self.points_label.setText(f"笔画: {strokes} | 点: {points}")
        self.status_label.setText("就绪")
        self._update_title()

    # ---- 编辑器集成 ----

    def _open_editor(self):
        """打开 GCode 点云编辑器"""
        if self._editor_window is None:
            self._editor_window = EditorWindow(self)
        self._editor_window.show()
        self._editor_window.raise_()
        self._editor_window.activateWindow()

    def _send_strokes_to_editor(self):
        """将当前画布上的笔画转换为 GCode 并发送到编辑器"""
        strokes = self.canvas.get_all_strokes()
        if not strokes:
            QMessageBox.information(self, "提示", "画布为空，请先书写内容")
            return

        # 先生成 GCode 文本
        gcode_text = self.gcode_gen.generate(
            strokes,
            self.canvas.canvas_size(),
            self.canvas.canvas_size(),
        )

        # 打开编辑器并加载
        if self._editor_window is None:
            self._editor_window = EditorWindow(self)

        self._editor_window._editor.load_gcode_text(gcode_text)
        self._editor_window.show()
        self._editor_window.raise_()
        self._editor_window.activateWindow()

    def closeEvent(self, event):
        """关闭窗口时检查未保存内容"""
        if self.canvas.get_stroke_count() > 0:
            reply = QMessageBox.question(
                self, "确认退出",
                "有未保存的内容，是否保存后退出？",
                QMessageBox.Save |
                QMessageBox.Discard |
                QMessageBox.Cancel
            )
            if reply == QMessageBox.Save:
                self._save_project()
                event.accept()
            elif reply == QMessageBox.Discard:
                event.accept()
            else:
                event.ignore()
        else:
            event.accept()
