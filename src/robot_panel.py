"""
robot_panel.py - 机械臂控制面板

包含：串口连接、工作高度校准、Home/急停、状态显示
"""

from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGroupBox,
    QPushButton, QComboBox, QLabel, QDoubleSpinBox,
    QGridLayout, QMessageBox, QFrame, QSizePolicy
)
from PyQt5.QtCore import Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QFont, QColor

from .robot_controller import RobotController


class RobotPanel(QWidget):
    """机械臂控制面板"""

    # 信号
    robot_connected = pyqtSignal(bool)      # 连接状态变化
    work_height_changed = pyqtSignal(float)  # 工作高度变化
    calibration_complete = pyqtSignal()      # 校准完成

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

        # 步长选择
        step_row = QHBoxLayout()
        step_row.addWidget(QLabel("步长:"))
        self.step_buttons = []
        for i, s in enumerate(self.STEPS):
            btn = QPushButton(f"{s}")
            btn.setCheckable(True)
            btn.setFixedWidth(45)
            btn.setToolTip(f"Z轴步长 {s} mm")
            btn.clicked.connect(lambda checked, idx=i: self._select_step(idx))
            if i == self._step_index:
                btn.setChecked(True)
                btn.setStyleSheet(
                    "QPushButton:checked { background: #2196F3; color: white; "
                    "font-weight: bold; border-radius: 3px; }"
                )
            self.step_buttons.append(btn)
            step_row.addWidget(btn)
        calib_layout.addLayout(step_row)

        # Z轴上下控制
        z_move_row = QHBoxLayout()

        self.z_up_btn = QPushButton("▲ Z+ (抬)")
        self.z_up_btn.setStyleSheet(
            "QPushButton { padding: 8px; border-radius: 4px; background: #e3f2fd; }"
            "QPushButton:hover { background: #bbdefb; }"
        )
        self.z_up_btn.clicked.connect(self._z_up)
        z_move_row.addWidget(self.z_up_btn)

        self.z_down_btn = QPushButton("▼ Z- (降)")
        self.z_down_btn.setStyleSheet(
            "QPushButton { padding: 8px; border-radius: 4px; background: #fff3e0; }"
            "QPushButton:hover { background: #ffe0b2; }"
        )
        self.z_down_btn.clicked.connect(self._z_down)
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
        ctrl_group = QGroupBox("3. 控制")
        ctrl_group.setEnabled(False)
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

        ctrl_group.setLayout(ctrl_layout)
        layout.addWidget(ctrl_group)

        # ---- 4. 实时日志 ----
        log_group = QGroupBox("状态日志")
        log_layout = QVBoxLayout()
        self.log_label = QLabel("等待连接...")
        self.log_label.setWordWrap(True)
        self.log_label.setStyleSheet(
            "font-size: 11px; color: #666; padding: 4px; "
            "background: #fafafa; border-radius: 3px; "
            "min-height: 30px;"
        )
        log_layout.addWidget(self.log_label)
        log_group.setLayout(log_layout)
        layout.addWidget(log_group)

        layout.addStretch()

    def _connect_signals(self):
        """连接控制器信号"""
        self._controller.on_connected = self._on_connected
        self._controller.on_disconnected = self._on_disconnected
        self._controller.on_error = self._on_error
        self._controller.on_response = self._on_response

    # ---- 连接 ----

    def _refresh_ports(self):
        """刷新串口列表"""
        self.port_combo.clear()
        ports = RobotController.list_ports()
        if ports:
            self.port_combo.addItems(ports)
        else:
            self.port_combo.addItem("(未检测到串口)")

    def _toggle_connection(self):
        """切换连接/断开"""
        if self._controller.is_connected:
            self._controller.disconnect()
        else:
            port = self.port_combo.currentText()
            if not port or port.startswith("("):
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
        self.calib_group.findChild(QGroupBox, "").setEnabled(True)
        # 启用 control group
        for child in self.findChildren(QGroupBox):
            if child.title() == "3. 控制":
                child.setEnabled(True)
        self.log_label.setText("✅ 机械臂已连接。请校准工作高度。")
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
        for child in self.findChildren(QGroupBox):
            if child.title() == "3. 控制":
                child.setEnabled(False)
        self._calibrated = False
        self.calib_status.setText("⚠ 请先校准工作高度")
        self.log_label.setText("机械臂已断开。")
        self.robot_connected.emit(False)

    def _on_error(self, msg: str):
        """错误回调"""
        self.log_label.setText(f"❌ {msg}")
        self.log_label.setStyleSheet(
            "font-size: 11px; color: #F44336; padding: 4px; "
            "background: #fff5f5; border-radius: 3px; min-height: 30px;"
        )

    def _on_response(self, line: str):
        """响应回调"""
        self.log_label.setText(f"← {line}")
        self.log_label.setStyleSheet(
            "font-size: 11px; color: #666; padding: 4px; "
            "background: #fafafa; border-radius: 3px; min-height: 30px;"
        )

    # ---- 步长选择 ----

    def _select_step(self, idx: int):
        """选择 Z 轴步长"""
        self._step_index = idx
        for i, btn in enumerate(self.step_buttons):
            btn.setChecked(i == idx)
            if i == idx:
                btn.setStyleSheet(
                    "QPushButton:checked { background: #2196F3; color: white; "
                    "font-weight: bold; border-radius: 3px; }"
                )
            else:
                btn.setStyleSheet("")

    @property
    def current_step(self) -> float:
        return self.STEPS[self._step_index]

    # ---- Z 轴运动 ----

    def _z_up(self):
        """Z 轴上升"""
        step = self.current_step
        self._controller.move_z_relative(step)
        self._current_z += step
        self._update_z_display()

    def _z_down(self):
        """Z 轴下降"""
        step = self.current_step
        self._controller.move_z_relative(-step)
        self._current_z -= step
        self._update_z_display()

    def _update_z_display(self):
        self.z_display.setText(f"当前 Z: {self._current_z:.2f} mm")

    # ---- 工作高度 ----

    def _set_work_height(self):
        """设定当前 Z 为工作高度"""
        self._controller.work_height_offset = self._current_z
        self._controller.set_work_origin()
        self._current_z = 0.0
        self._update_z_display()
        self.work_height_spin.setValue(self._controller.work_height_offset)
        self._calibrated = True
        self.calib_status.setText("✅ 工作高度已校准")
        self.calib_status.setStyleSheet("color: #4CAF50; font-weight: bold;")
        self.log_label.setText(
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
            self.log_label.setText("🏠 正在回 Home...")

    def _emergency_stop(self):
        """紧急停止"""
        self._controller.emergency_stop()
        self.log_label.setText("🛑 紧急停止！所有运动已中断")
        self.log_label.setStyleSheet(
            "font-size: 12px; color: #F44336; padding: 4px; "
            "background: #ffebee; border-radius: 3px; min-height: 30px; "
            "font-weight: bold;"
        )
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
