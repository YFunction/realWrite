"""
RealWrite Editor — GCode 点云书法编辑器

基于离散 GCode 点云的深度艺术化编辑工具。
所有操作严格限制在对原始 GCode 点云数组 (X, Y, Z, F) 的
增删改查与矩阵运算上，不依赖第三方几何拟合内核。
"""

from .gcode_document import GCodePoint, GCodeStroke, GCodeDocument
from .editor_core import EditorCore, Command
from .transform import TransformManager
from .selection import SelectionManager
from .tools import EditTools
from .editor_widget import EditorWidget
from .editor_window import EditorWindow

__all__ = [
    "GCodePoint", "GCodeStroke", "GCodeDocument",
    "EditorCore", "Command",
    "TransformManager",
    "SelectionManager",
    "EditTools",
    "EditorWidget",
    "EditorWindow",
]
