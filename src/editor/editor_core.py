"""
editor_core.py — 编辑器核心

基于 Command 模式的 undo/redo 系统。
每个编辑操作都是一个 Command，保存执行前的快照用于撤销。

设计原则：
- 所有操作针对 GCodePoint 数组
- Command 保存旧状态 → execute 应用新状态 → undo 恢复旧状态
- 支持无限步 undo/redo（内存允许范围内）
"""

import json
from abc import ABC, abstractmethod
from typing import List, Set, Tuple, Optional, Callable, Any
from dataclasses import dataclass, field

from .gcode_document import GCodeDocument, GCodeStroke, GCodePoint
from .selection import SelectionManager


# ──── Command 抽象基类 ────

class Command(ABC):
    """可撤销编辑操作"""

    @abstractmethod
    def execute(self, doc: GCodeDocument) -> bool:
        """执行操作，返回是否成功"""
        ...

    @abstractmethod
    def undo(self, doc: GCodeDocument) -> bool:
        """撤销操作，返回是否成功"""
        ...

    @property
    def description(self) -> str:
        return "未命名操作"


# ──── 具体命令类 ────

class DeletePointsCommand(Command):
    """删除选中点"""

    def __init__(self, deleted_points: List[Tuple[int, int, GCodePoint]]):
        """
        Args:
            deleted_points: [(stroke_id, point_index, GCodePoint), ...]
        """
        self._deleted = deleted_points
        self.description = f"删除 {len(deleted_points)} 个点"

    def execute(self, doc: GCodeDocument) -> bool:
        for stroke_id, pt_idx, _ in self._deleted:
            stroke = self._find_stroke(doc, stroke_id)
            if stroke and 0 <= pt_idx < len(stroke.points):
                # 标记删除（用 None），后续 rebuild
                stroke.points[pt_idx] = None
        self._cleanup(doc)
        doc.rebuild_all_indices()
        return True

    def undo(self, doc: GCodeDocument) -> bool:
        for stroke_id, pt_idx, pt_copy in self._deleted:
            stroke = self._find_stroke(doc, stroke_id)
            if stroke:
                # 还原点
                if pt_idx <= len(stroke.points):
                    stroke.points.insert(pt_idx, pt_copy)
                else:
                    stroke.points.append(pt_copy)
        doc.rebuild_all_indices()
        return True

    def _find_stroke(self, doc: GCodeDocument, stroke_id: int) -> Optional[GCodeStroke]:
        for s in doc.strokes:
            if s.stroke_id == stroke_id:
                return s
        return None

    def _cleanup(self, doc: GCodeDocument):
        """移除标记为 None 的点，清理空 stroke"""
        for s in doc.strokes:
            s.points = [p for p in s.points if p is not None]
        doc.strokes = [s for s in doc.strokes if s.points]


class InsertPointCommand(Command):
    """在两点之间插入新点"""

    def __init__(self, stroke_id: int, after_index: int, new_point: GCodePoint):
        self._stroke_id = stroke_id
        self._after_index = after_index
        self._point = new_point
        self.description = (
            f"在 Stroke#{stroke_id} 第{after_index}点后插入新点"
        )

    def execute(self, doc: GCodeDocument) -> bool:
        for s in doc.strokes:
            if s.stroke_id == self._stroke_id:
                insert_at = self._after_index + 1
                if insert_at <= len(s.points):
                    s.points.insert(insert_at, self._point)
                else:
                    s.points.append(self._point)
                doc.rebuild_all_indices()
                return True
        return False

    def undo(self, doc: GCodeDocument) -> bool:
        for s in doc.strokes:
            if s.stroke_id == self._stroke_id:
                remove_at = self._after_index + 1
                if 0 <= remove_at < len(s.points):
                    s.points.pop(remove_at)
                    doc.rebuild_all_indices()
                    return True
        return False


class TransformPointsCommand(Command):
    """通用点变换命令 — 保存变换前后的快照"""

    def __init__(self,
                 description: str,
                 old_snapshot: dict,
                 apply_transform: Callable[[GCodeDocument], None]):
        """
        Args:
            description: 操作描述
            old_snapshot: 变换前的选中点快照（从 document 序列化）
            apply_transform: 应用变换的回调函数
        """
        self.description = description
        self._old_snapshot = old_snapshot
        self._new_snapshot: Optional[dict] = None
        self._apply = apply_transform

    def execute(self, doc: GCodeDocument) -> bool:
        self._apply(doc)
        self._new_snapshot = doc.to_dict()
        return True

    def undo(self, doc: GCodeDocument) -> bool:
        # 从旧快照恢复整个文档
        restored = GCodeDocument.from_dict(self._old_snapshot)
        doc.strokes = restored.strokes
        doc.header_lines = restored.header_lines
        doc.footer_lines = restored.footer_lines
        doc.rebuild_all_indices()
        return True


class DocumentSnapshotCommand(Command):
    """
    全文档快照命令 — 用于批量不可逆操作。
    保存操作前后的完整文档快照。
    """

    def __init__(self, description: str, old_doc: dict, new_doc: dict):
        self.description = description
        self._old_doc = old_doc
        self._new_doc = new_doc

    def execute(self, doc: GCodeDocument) -> bool:
        restored = GCodeDocument.from_dict(self._new_doc)
        doc.strokes = restored.strokes
        doc.header_lines = restored.header_lines
        doc.footer_lines = restored.footer_lines
        doc.rebuild_all_indices()
        return True

    def undo(self, doc: GCodeDocument) -> bool:
        restored = GCodeDocument.from_dict(self._old_doc)
        doc.strokes = restored.strokes
        doc.header_lines = restored.header_lines
        doc.footer_lines = restored.footer_lines
        doc.rebuild_all_indices()
        return True


# ──── 编辑器核心 ────

class EditorCore:
    """
    编辑器核心控制器。

    职责：
    - 管理 GCodeDocument 生命周期
    - 执行 Command 并维护 undo/redo 栈
    - 管理选择状态（委托给 SelectionManager）
    - 提供修改通知信号
    """

    MAX_UNDO = 500  # 最大撤销步数

    def __init__(self):
        self._document = GCodeDocument()
        self._selection = SelectionManager()
        self._undo_stack: List[Command] = []
        self._redo_stack: List[Command] = []

        # 状态标志
        self._dirty = False
        self._filepath: str = ""

        # 回调
        self.on_modified: Optional[Callable[[], None]] = None
        self.on_selection_changed: Optional[Callable[[], None]] = None
        self.on_document_loaded: Optional[Callable[[], None]] = None

    # ── 属性 ──

    @property
    def document(self) -> GCodeDocument:
        return self._document

    @property
    def selection(self) -> SelectionManager:
        return self._selection

    @property
    def can_undo(self) -> bool:
        return len(self._undo_stack) > 0

    @property
    def can_redo(self) -> bool:
        return len(self._redo_stack) > 0

    @property
    def is_dirty(self) -> bool:
        return self._dirty

    @property
    def filepath(self) -> str:
        return self._filepath

    @property
    def undo_description(self) -> str:
        return self._undo_stack[-1].description if self._undo_stack else ""

    @property
    def redo_description(self) -> str:
        return self._redo_stack[-1].description if self._redo_stack else ""

    # ── 文档操作 ──

    def load_gcode_text(self, text: str):
        """加载 GCode 文本"""
        self._document.parse_gcode(text)
        self._undo_stack.clear()
        self._redo_stack.clear()
        self._selection.clear()
        self._dirty = False
        self._filepath = ""
        self._notify_document_loaded()

    def load_gcode_file(self, filepath: str):
        """从文件加载 GCode"""
        with open(filepath, "r", encoding="utf-8") as f:
            self.load_gcode_text(f.read())
        self._filepath = filepath

    def save_gcode(self, filepath: str) -> bool:
        """保存 GCode 到文件"""
        try:
            text = self._document.to_gcode()
            with open(filepath, "w", encoding="utf-8") as f:
                f.write(text)
            self._dirty = False
            self._filepath = filepath
            return True
        except Exception as e:
            print(f"保存失败: {e}")
            return False

    def save_document_json(self, filepath: str) -> bool:
        """保存编辑器文档为 JSON（含选择等元数据）"""
        try:
            data = self._document.to_dict()
            data["_editor_selection"] = list(self._selection.selected_indices)
            with open(filepath, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            self._dirty = False
            self._filepath = filepath
            return True
        except Exception as e:
            print(f"保存失败: {e}")
            return False

    def load_document_json(self, filepath: str) -> bool:
        """加载编辑器 JSON 文档"""
        try:
            with open(filepath, "r", encoding="utf-8") as f:
                data = json.load(f)
            sel = data.pop("_editor_selection", [])
            self._document = GCodeDocument.from_dict(data)
            self._selection.clear()
            for item in sel:
                if isinstance(item, list) and len(item) == 2:
                    self._selection.selected_indices.add((item[0], item[1]))
            self._undo_stack.clear()
            self._redo_stack.clear()
            self._dirty = False
            self._filepath = filepath
            self._notify_document_loaded()
            return True
        except Exception as e:
            print(f"加载失败: {e}")
            return False

    # ── 命令执行 ──

    def execute(self, command: Command) -> bool:
        """执行命令并推入 undo 栈"""
        success = command.execute(self._document)
        if not success:
            return False

        self._undo_stack.append(command)
        if len(self._undo_stack) > self.MAX_UNDO:
            self._undo_stack.pop(0)

        self._redo_stack.clear()
        self._dirty = True
        self._notify_modified()
        return True

    def undo(self) -> bool:
        """撤销"""
        if not self._undo_stack:
            return False

        command = self._undo_stack.pop()
        success = command.undo(self._document)
        if not success:
            self._undo_stack.append(command)
            return False

        self._redo_stack.append(command)
        self._dirty = True
        self._selection.clear()
        self._notify_modified()
        return True

    def redo(self) -> bool:
        """重做"""
        if not self._redo_stack:
            return False

        command = self._redo_stack.pop()
        success = command.execute(self._document)
        if not success:
            self._redo_stack.append(command)
            return False

        self._undo_stack.append(command)
        self._dirty = True
        self._notify_modified()
        return True

    def snapshot(self) -> dict:
        """获取文档当前快照"""
        return self._document.to_dict()

    def make_snapshot_command(self, description: str) -> DocumentSnapshotCommand:
        """
        创建一个快照命令（用于批量操作）。

        用法:
            old = core.snapshot()
            # ... 做一系列修改 ...
            new = core.snapshot()
            core.execute(DocumentSnapshotCommand("批量修改", old, new))
        """
        return DocumentSnapshotCommand(description, {}, {})

    # ── 选择代理 ──

    def get_selected_points(self) -> List[Tuple[int, GCodePoint]]:
        """
        获取当前选中的点。
        Returns: [(stroke_id, GCodePoint), ...]
        """
        result = []
        for stroke_id, pt_idx in self._selection.selected_indices:
            for s in self._document.strokes:
                if s.stroke_id == stroke_id:
                    pt = s.get_point(pt_idx)
                    if pt:
                        result.append((stroke_id, pt))
                    break
        return result

    def select_stroke(self, stroke_id: int):
        """选中整个笔画的所有点"""
        self._selection.clear()
        for s in self._document.strokes:
            if s.stroke_id == stroke_id:
                for pt in s.points:
                    self._selection.add(s.stroke_id, pt.index)
                break
        self._notify_selection_changed()

    def select_all(self):
        """全选"""
        self._selection.clear()
        for s in self._document.strokes:
            for pt in s.points:
                self._selection.add(s.stroke_id, pt.index)
        self._notify_selection_changed()

    # ── 通知 ──

    def _notify_modified(self):
        if self.on_modified:
            self.on_modified()

    def _notify_selection_changed(self):
        if self.on_selection_changed:
            self.on_selection_changed()

    def _notify_document_loaded(self):
        if self.on_document_loaded:
            self.on_document_loaded()
