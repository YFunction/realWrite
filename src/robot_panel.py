"""
robot_panel.py - 机械臂控制面板

包含：串口连接、工作高度校准、Home/急停、状态显示
"""

from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGroupBox,
    QPushButton, QComboBox, QLabel, QDoubleSpinBox,
    QTextEdit, QGridLayout, QMessageBox, QFrame, QSizePolicy
)
from PyQt5.QtCore import Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QFont, QColor

from .robot_controller import RobotController
from .log_manager import LogManager, LogEntry


class RobotPanel(QWidget):
    """机械臂控制面板"""

    # 信号
    robot_connected = pyqtSignal(bool)      # 连接状态变化
    work_height_changed = pyqtSignal(float)  # 工作高度变化
    calibration_complete = pyqtSignal()      # 校准完成
    _log_received = pyqtSignal(str)          # 日志条目（线程安全）

    STEPS = [0.1, 0.5, 1.0, 5.0, 10.0]     # Z轴步长选项 (mm)

    def __init__(self, controller: RobotController, parent=None):
        super().__init__(parent)
        self._controller = controller
        self._calibrated = False
        self._current_z = 0.0      # 当前累积 Z 位置（相对）
        self._step_index = 1       # 默认 0.5mm 步长

        self._init_ui()
        self._connect_signals()
        self._refresh_ports()

    def _init_ui(self):
        """初始化界面"""
        self.setMinimumWidth(280)
        self.setMaximumWidth(350)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(6)

        # ---- 1. 连接区域 ----
        conn_group = QGroupBox("1. 连接机械臂")
        conn_layout = QVBoxLayout()
        conn_layout.setSpacing(4)

        # 端口选择
        port_row = QHBoxLayout()
        port_row.addWidget(QLabel("串口:"))
        self.port_combo = QComboBox()
        self.port_combo.setMinimumWidth(120)
        self.port_combo.setToolTip("选择 DexArm 串口")
        port_row.addWidget(self.port_combo, 1)

        self.refresh_btn = QPushButton("⟳")
        self.refresh_btn.setFixedWidth(35)
        self.refresh_btn.setToolTip("刷新串口列表")
        self.refresh_btn.clicked.connect(self._refresh_ports)
        port_row.addWidget(self.refresh_btn)
        conn_layout.addLayout(port_row)

        # 连接按钮
        self.connect_btn = QPushButton("🔌 连接")
        self.connect_btn.setStyleSheet(
            "QPushButton { background: #4CAF50; color: white; "
            "font-weight: bold; padding: 6px; border-radius: 4px; }"
            "QPushButton:hover { background: #45a049; }"
            "QPushButton:disabled { background: #ccc; }"
        )
        self.connect_btn.clicked.connect(self._toggle_connection)
        conn_layout.addWidget(self.connect_btn)

        # 状态
        self.conn_status = QLabel("⚪ 未连接")
        self.conn_status.setAlignment(Qt.AlignCenter)
        self.conn_status.setStyleSheet("font-weight: bold; padding: 2px;")
        conn_layout.addWidget(self.conn_status)

        conn_group.setLayout(conn_layout)
        layout.addWidget(conn_group)

        # ---- 2. 工作高度校准 ----
        self.calib_group = QGroupBox("2. 工作高度校准")
        self.calib_group.setEnabled(False)
        calib_layout = QVBoxLayout()
        calib_layout.setSpacing(4)

        # 方向键网格 (XY平面 + Z) + 步长
        self.step_buttons = []

        #        Y+
        #   X-    ▲    X+
        #        Y-
        move_grid = QGridLayout()
        move_grid.setSpacing(2)

        # --- 步长选择 ---
        step_label = QLabel("步长:")
        move_grid.addWidget(step_label, 0, 0)
        for i, s in enumerate(self.STEPS):
            btn = QPushButton(f"{s}")
            btn.setCheckable(True)
            btn.setFixedWidth(40)
            btn.clicked.connect(lambda checked, idx=i: self._select_step(idx))
            if i == self._step_index:
                btn.setChecked(True)
                btn.setStyleSheet(
                    "QPushButton:checked { background: #2196F3; color: white; "
                    "font-weight: bold; border-radius: 3px; }"
                )
            self.step_buttons.append(btn)
            move_grid.addWidget(btn, 0, i + 1)
        move_grid.addWidget(QLabel("mm"), 0, len(self.STEPS) + 1)

        # XY 四方向
        self.btn_y_plus = self._make_dir_btn("↑ Y+", "#4CAF50", self._move_y_plus)
        move_grid.addWidget(self.btn_y_plus, 1, 3)

        self.btn_x_minus = self._make_dir_btn("← X-", "#2196F3", self._move_x_minus)
        move_grid.addWidget(self.btn_x_minus, 2, 2)

        self.btn_home_xy = QPushButton("●")
        self.btn_home_xy.setFixedSize(44, 44)
        self.btn_home_xy.setStyleSheet(
            "QPushButton { background: #ccc; border-radius: 22px; }"
        )
        self.btn_home_xy.setEnabled(False)
        move_grid.addWidget(self.btn_home_xy, 2, 3)

        self.btn_x_plus = self._make_dir_btn("→ X+", "#2196F3", self._move_x_plus)
        move_grid.addWidget(self.btn_x_plus, 2, 4)

        self.btn_y_minus = self._make_dir_btn("↓ Y-", "#4CAF50", self._move_y_minus)
        move_grid.addWidget(self.btn_y_minus, 3, 3)

        calib_layout.addLayout(move_grid)

        # Z轴上下控制
        z_move_row = QHBoxLayout()
        self.z_up_btn = QPushButton("▲ Z+ (抬)")
        self.z_up_btn.setStyleSheet(
            "QPushButton { padding: 8px; border-radius: 4px; background: #e3f2fd; }"
            "QPushButton:hover { background: #bbdefb; }"
        )
        self.z_up_btn.clicked.connect(self._move_z_plus)
        z_move_row.addWidget(self.z_up_btn)

        self.z_down_btn = QPushButton("▼ Z- (降)")
        self.z_down_btn.setStyleSheet(
            "QPushButton { padding: 8px; border-radius: 4px; background: #fff3e0; }"
            "QPushButton:hover { background: #ffe0b2; }"
        )
        self.z_down_btn.clicked.connect(self._move_z_minus)
        z_move_row.addWidget(self.z_down_btn)
        calib_layout.addLayout(z_move_row)

        # 当前 Z 显示 & 设为工作高度
        z_info_row = QHBoxLayout()
        self.z_display = QLabel("当前 Z: 0.00 mm")
        self.z_display.setAlignment(Qt.AlignCenter)
        self.z_display.setStyleSheet(
            "font-size: 14px; font-weight: bold; padding: 4px; "
            "background: #f5f5f5; border-radius: 4px;"
        )
        z_info_row.addWidget(self.z_display)
        calib_layout.addLayout(z_info_row)

        self.set_origin_btn = QPushButton("📌 设为工作高度")
        self.set_origin_btn.setStyleSheet(
            "QPushButton { background: #FF9800; color: white; "
            "font-weight: bold; padding: 8px; border-radius: 4px; }"
            "QPushButton:hover { background: #F57C00; }"
        )
        self.set_origin_btn.setToolTip("将当前 Z 位置设为工作平面原点 (surface_z)")
        self.set_origin_btn.clicked.connect(self._set_work_height)
        calib_layout.addWidget(self.set_origin_btn)

        # 手动输入
        input_row = QHBoxLayout()
        input_row.addWidget(QLabel("高度:"))
        self.work_height_spin = QDoubleSpinBox()
        self.work_height_spin.setRange(-200, 200)
        self.work_height_spin.setValue(0.0)
        self.work_height_spin.setDecimals(1)
        self.work_height_spin.setSuffix(" mm")
        self.work_height_spin.setToolTip("手动输入工作高度偏移")
        self.work_height_spin.valueChanged.connect(self._on_work_height_changed)
        input_row.addWidget(self.work_height_spin)
        calib_layout.addLayout(input_row)

        self.calib_status = QLabel("⚠ 请先校准工作高度")
        self.calib_status.setAlignment(Qt.AlignCenter)
        self.calib_status.setStyleSheet("color: #FF9800; font-weight: bold;")
        calib_layout.addWidget(self.calib_status)

        self.calib_group.setLayout(calib_layout)
        layout.addWidget(self.calib_group)

        # ---- 3. 急停 & Home ----
        self.ctrl_group = QGroupBox("3. 控制")
        self.ctrl_group.setEnabled(False)
        ctrl_layout = QHBoxLayout()
        ctrl_layout.setSpacing(8)

        self.home_btn = QPushButton("🏠 Home")
        self.home_btn.setStyleSheet(
            "QPushButton { background: #2196F3; color: white; "
            "font-weight: bold; padding: 10px; border-radius: 4px; }"
            "QPushButton:hover { background: #1976D2; }"
        )
        self.home_btn.setToolTip("机械臂回 Home 位置")
        self.home_btn.clicked.connect(self._home)
        ctrl_layout.addWidget(self.home_btn)

        self.estop_btn = QPushButton("🛑 急停")
        self.estop_btn.setStyleSheet(
            "QPushButton { background: #F44336; color: white; "
            "font-weight: bold; padding: 10px; border-radius: 4px; "
            "font-size: 14px; }"
            "QPushButton:hover { background: #D32F2F; }"
        )
        self.estop_btn.setToolTip("紧急停止！立即停止所有运动")
        self.estop_btn.clicked.connect(self._emergency_stop)
        ctrl_layout.addWidget(self.estop_btn)

        self.ctrl_group.setLayout(ctrl_layout)
        layout.addWidget(self.ctrl_group)

        # ---- 4. 实时日志 ----
        log_group = QGroupBox("通信日志")
        log_layout = QVBoxLayout()
        self.log_text = QTextEdit()
        self.log_text.setReadOnly(True)
        self.log_text.document().setMaximumBlockCount(500)
        self.log_text.setFont(QFont("Consolas", 9))
        self.log_text.setStyleSheet(
            "QTextEdit { background: #1e1e1e; color: #d4d4d4; "
            "border: 1px solid #333; border-radius: 4px; padding: 4px; }"
        )
        self.log_text.setMinimumHeight(120)
        log_layout.addWidget(self.log_text)
        log_group.setLayout(log_layout)
        layout.addWidget(log_group)

        layout.addStretch()

    def _connect_signals(self):
        """连接控制器信号"""
        self._controller.on_connected = self._on_connected
        self._controller.on_disconnected = self._on_disconnected
        self._controller.on_error = self._on_error
        self._controller.on_response = self._on_response
        # 日志通过 Qt 信号安全跨线程传递
        self._log_received.connect(self._append_log_html)
        LogManager().subscribe(self._on_log_entry)

    def _add_log(self, msg: str):
        """添加简单状态日志（主线程安全）"""
        self._log_received.emit(f'<span style="color:#aaa">{msg}</span>')

    def _on_log_entry(self, entry: LogEntry):
        """从任意线程接收日志 → 通过信号转到主线程"""
        self._log_received.emit(entry.format_ui())

    def _append_log_html(self, html: str):
        """在主线程中安全更新 UI"""
        self.log_text.append(html)

    # ---- 连接 ----

    def _refresh_ports(self):
        """刷新串口列表"""
        self.port_combo.clear()
        ports = RobotController.list_ports()
        if ports:
            for device, desc in ports:
                self.port_combo.addItem(f"{device} - {desc}", device)
        else:
            self.port_combo.addItem("(未检测到串口)", "")

    def _toggle_connection(self):
        """切换连接/断开"""
        if self._controller.is_connected:
            self._controller.disconnect()
        else:
            port = self.port_combo.currentData()
            if not port:
                QMessageBox.warning(self, "错误", "请选择有效的串口")
                return
            self.connect_btn.setEnabled(False)
            self.connect_btn.setText("⏳ 连接中...")
            self.conn_status.setText("🟡 正在连接...")
            QTimer.singleShot(100, lambda: self._do_connect(port))

    def _do_connect(self, port: str):
        """执行连接"""
        success = self._controller.connect(port)
        if not success:
            self.connect_btn.setEnabled(True)
            self.connect_btn.setText("🔌 连接")
            self.conn_status.setText("🔴 连接失败")

    def _on_connected(self, port: str):
        """连接成功回调"""
        self.connect_btn.setText("🔌 断开")
        self.connect_btn.setStyleSheet(
            "QPushButton { background: #F44336; color: white; "
            "font-weight: bold; padding: 6px; border-radius: 4px; }"
            "QPushButton:hover { background: #D32F2F; }"
        )
        self.connect_btn.setEnabled(True)
        self.conn_status.setText(f"🟢 已连接: {port}")
        self.conn_status.setStyleSheet("color: #4CAF50; font-weight: bold; padding: 2px;")
        self.calib_group.setEnabled(True)
        self.ctrl_group.setEnabled(True)
        self._add_log("✅ 机械臂已连接。请校准工作高度。")
        self.robot_connected.emit(True)

    def _on_disconnected(self):
        """断开回调"""
        self.connect_btn.setText("🔌 连接")
        self.connect_btn.setStyleSheet(
            "QPushButton { background: #4CAF50; color: white; "
            "font-weight: bold; padding: 6px; border-radius: 4px; }"
            "QPushButton:hover { background: #45a049; }"
            "QPushButton:disabled { background: #ccc; }"
        )
        self.connect_btn.setEnabled(True)
        self.conn_status.setText("⚪ 未连接")
        self.conn_status.setStyleSheet("font-weight: bold; padding: 2px;")
        self.calib_group.setEnabled(False)
        self.ctrl_group.setEnabled(False)
        self._calibrated = False
        self.calib_status.setText("⚠ 请先校准工作高度")
        self._add_log("机械臂已断开。")
        self.robot_connected.emit(False)

    def _on_error(self, msg: str):
        """错误回调"""
        self._add_log(f"❌ {msg}")

    def _on_response(self, line: str):
        """响应回调"""
        self._add_log(f"← {line}")

    # ---- 步长选择 ----

    def _select_step(self, idx: int):
        """选择步长"""
        self._step_index = idx
        for btn in self.step_buttons:
            btn.setChecked(False)
            btn.setStyleSheet("")
        self.step_buttons[idx].setChecked(True)
        self.step_buttons[idx].setStyleSheet(
            "QPushButton:checked { background: #2196F3; color: white; "
            "font-weight: bold; border-radius: 3px; }"
        )

    @property
    def current_step(self) -> float:
        return self.STEPS[self._step_index]

    def _make_dir_btn(self, text: str, color: str, handler):
        """创建方向按钮"""
        btn = QPushButton(text)
        btn.setFixedSize(44, 44)
        btn.setStyleSheet(
            f"QPushButton {{ background: {color}; color: white; "
            f"font-weight: bold; border-radius: 4px; font-size: 11px; }}"
            f"QPushButton:hover {{ background: {self._darken(color)}; }}"
        )
        btn.clicked.connect(handler)
        return btn

    @staticmethod
    def _darken(hex_color: str) -> str:
        """颜色加深 15%"""
        c = QColor(hex_color)
        return c.darker(115).name()

    # ---- XY 移动 ----

    def _move_x_plus(self):
        s = self.current_step
        self._controller.send_command("G91")
        self._controller.send_command(f"G1 X{s:.1f} Y0 Z0 F3000")
        self._controller.send_command("G90")
        self._add_log(f"X+ {s}mm")

    def _move_x_minus(self):
        s = self.current_step
        self._controller.send_command("G91")
        self._controller.send_command(f"G1 X-{s:.1f} Y0 Z0 F3000")
        self._controller.send_command("G90")
        self._add_log(f"X- {s}mm")

    def _move_y_plus(self):
        s = self.current_step
        self._controller.send_command("G91")
        self._controller.send_command(f"G1 X0 Y{s:.1f} Z0 F3000")
        self._controller.send_command("G90")
        self._add_log(f"Y+ {s}mm")

    def _move_y_minus(self):
        s = self.current_step
        self._controller.send_command("G91")
        self._controller.send_command(f"G1 X0 Y-{s:.1f} Z0 F3000")
        self._controller.send_command("G90")
        self._add_log(f"Y- {s}mm")

    # ---- Z 轴移动 ----

    def _move_z_plus(self):
        s = self.current_step
        self._controller.send_command("G91")
        self._controller.send_command(f"G1 X0 Y0 Z{s:.1f} F2000")
        self._controller.send_command("G90")
        self._current_z += s
        self._update_z_display()
        self._add_log(f"Z+ {s}mm")

    def _move_z_minus(self):
        s = self.current_step
        self._controller.send_command("G91")
        self._controller.send_command(f"G1 X0 Y0 Z-{s:.1f} F2000")
        self._controller.send_command("G90")
        self._current_z -= s
        self._update_z_display()
        self._add_log(f"Z- {s}mm")

    def _update_z_display(self):
        self.z_display.setText(f"当前 Z: {self._current_z:.2f} mm")

    # ---- 工作高度 ----

    def _set_work_height(self):
        """设定当前 Z 为工作高度
        G92 之后 DexArm 坐标原点=当前点，后续命令直接用 GCode Z 值。
        工作高度偏移仅用于导出 GCode 文件时加到 Z 坐标上。
        """
        # 记录物理偏移供 GCode 导出使用
        self._controller.work_height_offset = self._current_z
        # G92：告诉 DexArm 当前点就是原点
        self._controller.set_work_origin()
        self._current_z = 0.0
        self._update_z_display()
        self.work_height_spin.setValue(self._controller.work_height_offset)
        self._calibrated = True
        self.calib_status.setText("✅ 工作高度已校准")
        self.calib_status.setStyleSheet("color: #4CAF50; font-weight: bold;")
        self._add_log(
            f"✅ 工作高度校准完成: {self._controller.work_height_offset:.1f} mm"
        )
        self.work_height_changed.emit(self._controller.work_height_offset)
        self.calibration_complete.emit()

    def _on_work_height_changed(self, value: float):
        """手动修改工作高度"""
        self._controller.work_height_offset = value
        self.work_height_changed.emit(value)

    # ---- 控制 ----

    def _home(self):
        """回 Home"""
        reply = QMessageBox.question(
            self, "确认",
            "回 Home 位置将移动机械臂，确认继续？",
            QMessageBox.Yes | QMessageBox.No
        )
        if reply == QMessageBox.Yes:
            self._controller.home()
            self._current_z = 0.0
            self._update_z_display()
            self._add_log("🏠 正在回 Home...")

    def _emergency_stop(self):
        """紧急停止"""
        self._controller.emergency_stop()
        self._add_log("🛑 紧急停止！所有运动已中断")
        # 重置连接状态（急停后需要重新校准）
        self._calibrated = False
        self.calib_status.setText("⚠ 急停后请重新校准工作高度")
        self.calib_status.setStyleSheet("color: #FF9800; font-weight: bold;")

    # ---- 公共属性 ----

    @property
    def is_calibrated(self) -> bool:
        return self._calibrated

    def set_calibrated(self, value: bool):
        self._calibrated = value
