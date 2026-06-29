#!/usr/bin/env python3
"""
RealWrite - 3D GCode Generator from Deco 640 Stylus Input

使用手写笔（如 XP-Pen Deco 640）在画布上书写/绘图，
实时采集位置、压感、速度、倾斜角度等信息，
并导出为三维 GCode 程序用于 CNC 雕刻/加工。

技术栈：Python 3.9+ / PyQt6

运行方式：
    python main.py

依赖安装：
    pip install -r requirements.txt
"""

import sys
import os

# 确保能导入 src 包
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from PyQt5.QtWidgets import QApplication
from PyQt5.QtCore import Qt

from src.main_window import MainWindow


def main():

    app = QApplication(sys.argv)
    app.setApplicationName("RealWrite")
    app.setOrganizationName("RealWrite")

    # 全局样式
    app.setStyleSheet("""
        QToolBar {
            border-bottom: 1px solid #ccc;
            padding: 4px;
            spacing: 6px;
        }
        QToolBar QPushButton {
            padding: 6px 12px;
            border: 1px solid #ccc;
            border-radius: 4px;
            background: #f8f8f8;
        }
        QToolBar QPushButton:hover {
            background: #e0e0e0;
            border-color: #aaa;
        }
        QToolBar QPushButton:pressed {
            background: #d0d0d0;
        }
        QStatusBar {
            border-top: 1px solid #ccc;
            padding: 2px 8px;
        }
    """)

    window = MainWindow()
    window.show()

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
