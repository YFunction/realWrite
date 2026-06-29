"""
settings_dialog.py - GCode 导出设置对话框

允许用户设置：
- 文字/图形尺寸 (scale缩放)
- 左下角原点位置
- 安全高度、最大深度、进给速率
"""

from PyQt5.QtWidgets import (
    QDialog, QFormLayout, QDoubleSpinBox, QDialogButtonBox,
    QVBoxLayout, QLabel, QGroupBox, QHBoxLayout
)
from PyQt5.QtCore import Qt


class SettingsDialog(QDialog):
    """GCode 导出参数设置对话框"""

    def __init__(self, parent=None,
                 scale: float = 1.0,
                 origin_x: float = 0.0,
                 origin_y: float = 0.0,
                 safe_z: float = 5.0,
                 surface_z: float = 0.0,
                 max_depth: float = -2.0,
                 feed_rate: float = 1000.0,
                 travel_feed: float = 3000.0):
        super().__init__(parent)

        self.setWindowTitle("GCode 导出设置")
        self.setMinimumWidth(420)
        self.setModal(True)

        layout = QVBoxLayout(self)

        # --- 尺寸与位置 ---
        size_group = QGroupBox("尺寸与位置")
        size_form = QFormLayout()

        self.scale_spin = QDoubleSpinBox()
        self.scale_spin.setRange(0.1, 100.0)
        self.scale_spin.setValue(scale)
        self.scale_spin.setSingleStep(0.1)
        self.scale_spin.setDecimals(2)
        self.scale_spin.setSuffix("x")
        self.scale_spin.setToolTip(
            "缩放比例。1.0 = 100×100mm 绘图区域"
        )
        size_form.addRow("缩放比例:", self.scale_spin)

        # 显示实际尺寸
        self.size_hint_label = QLabel("实际尺寸: 100.0 × 100.0 mm")
        self.scale_spin.valueChanged.connect(self._update_size_hint)
        size_form.addRow("", self.size_hint_label)

        self.origin_x_spin = QDoubleSpinBox()
        self.origin_x_spin.setRange(-1000.0, 1000.0)
        self.origin_x_spin.setValue(origin_x)
        self.origin_x_spin.setDecimals(2)
        self.origin_x_spin.setSuffix(" mm")
        self.origin_x_spin.setToolTip("GCode 原点的 X 坐标偏移")
        size_form.addRow("原点 X:", self.origin_x_spin)

        self.origin_y_spin = QDoubleSpinBox()
        self.origin_y_spin.setRange(-1000.0, 1000.0)
        self.origin_y_spin.setValue(origin_y)
        self.origin_y_spin.setDecimals(2)
        self.origin_y_spin.setSuffix(" mm")
        self.origin_y_spin.setToolTip("GCode 原点的 Y 坐标偏移")
        size_form.addRow("原点 Y:", self.origin_y_spin)

        size_group.setLayout(size_form)
        layout.addWidget(size_group)

        # --- Z轴与进给参数 ---
        z_group = QGroupBox("Z轴与进给参数")
        z_form = QFormLayout()

        self.safe_z_spin = QDoubleSpinBox()
        self.safe_z_spin.setRange(0.0, 100.0)
        self.safe_z_spin.setValue(safe_z)
        self.safe_z_spin.setDecimals(2)
        self.safe_z_spin.setSuffix(" mm")
        self.safe_z_spin.setToolTip("抬刀/空行程时的安全高度（独立于雕刻深度）")
        z_form.addRow("安全高度:", self.safe_z_spin)

        self.surface_z_spin = QDoubleSpinBox()
        self.surface_z_spin.setRange(-10.0, 10.0)
        self.surface_z_spin.setValue(surface_z)
        self.surface_z_spin.setDecimals(2)
        self.surface_z_spin.setSuffix(" mm")
        self.surface_z_spin.setToolTip("下笔最轻时的起始深度（通常为 0 或微负）")
        z_form.addRow("表面深度:", self.surface_z_spin)

        self.max_depth_spin = QDoubleSpinBox()
        self.max_depth_spin.setRange(-50.0, 10.0)
        self.max_depth_spin.setValue(max_depth)
        self.max_depth_spin.setDecimals(2)
        self.max_depth_spin.setSuffix(" mm")
        self.max_depth_spin.setToolTip("最大压力时的最深雕刻深度")
        z_form.addRow("最深深度:", self.max_depth_spin)

        self.feed_rate_spin = QDoubleSpinBox()
        self.feed_rate_spin.setRange(10.0, 50000.0)
        self.feed_rate_spin.setValue(feed_rate)
        self.feed_rate_spin.setDecimals(0)
        self.feed_rate_spin.setSuffix(" mm/min")
        self.feed_rate_spin.setToolTip("默认雕刻进给速率")
        z_form.addRow("默认进给:", self.feed_rate_spin)

        self.travel_feed_spin = QDoubleSpinBox()
        self.travel_feed_spin.setRange(10.0, 50000.0)
        self.travel_feed_spin.setValue(travel_feed)
        self.travel_feed_spin.setDecimals(0)
        self.travel_feed_spin.setSuffix(" mm/min")
        self.travel_feed_spin.setToolTip("空行程（抬刀移动）进给速率")
        z_form.addRow("空行程进给:", self.travel_feed_spin)

        z_group.setLayout(z_form)
        layout.addWidget(z_group)

        # 高级信息提示
        info_label = QLabel(
            "提示：\n"
            "• 压感 0→1 映射到 [表面深度, 最深深度] 区间\n"
            "• 安全高度仅在抬刀/空行程（G0）时使用\n"
            "• 书写速度越快 → 进给速率越高\n"
            "• 画布左上角映射到 GCode 的 (originX, originY+size)"
        )
        info_label.setStyleSheet("color: #666; font-size: 11px;")
        info_label.setWordWrap(True)
        layout.addWidget(info_label)

        # 按钮
        buttons = QDialogButtonBox(
            QDialogButtonBox.Ok |
            QDialogButtonBox.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _update_size_hint(self, value: float):
        size_mm = value * 100.0
        self.size_hint_label.setText(f"实际尺寸: {size_mm:.1f} × {size_mm:.1f} mm")

    def get_values(self) -> dict:
        """获取所有设置值"""
        return {
            "scale": self.scale_spin.value(),
            "origin_x": self.origin_x_spin.value(),
            "origin_y": self.origin_y_spin.value(),
            "safe_z": self.safe_z_spin.value(),
            "surface_z": self.surface_z_spin.value(),
            "max_depth": self.max_depth_spin.value(),
            "feed_rate": self.feed_rate_spin.value(),
            "travel_feed": self.travel_feed_spin.value(),
        }
