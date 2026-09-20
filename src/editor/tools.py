"""
tools.py — 编辑工具集

原子级编辑操作，直接修改 GCodeDocument。
所有方法设计为无副作用函数（输入→输出），
由 Command 包装进行 undo/redo 管理。

覆盖 CLAUDE.md 中的所有高级编辑需求：
- 增删点、Z 塑形、拆分/合并
- 路径反转、F 塑形、重采样
- 样式刷、端点磁吸
"""

import math
from typing import List, Tuple, Optional, Dict
from dataclasses import dataclass

from .gcode_document import GCodePoint, GCodeStroke, GCodeDocument
from .transform import TransformManager


class EditTools:
    """原子编辑操作集合 — 全静态方法"""

    # ──── 增删点 ────

    @staticmethod
    def insert_point_between(prev_pt: GCodePoint,
                              next_pt: GCodePoint) -> GCodePoint:
        """
        在两点之间线性插值生成新点。

        Returns:
            新 GCodePoint，坐标和 F 值均为 50% 插值
        """
        return prev_pt.lerp(next_pt, 0.5)

    @staticmethod
    def delete_points(stroke: GCodeStroke,
                      indices: List[int]) -> List[GCodePoint]:
        """
        删除指定索引的点。

        Args:
            stroke: 目标笔画
            indices: 要删除的点索引列表（会排序+dereverse）

        Returns:
            被删除的点列表（用于 undo）
        """
        to_delete = sorted(indices, reverse=True)
        deleted = []

        for idx in to_delete:
            if 0 <= idx < len(stroke.points):
                deleted.append(stroke.points.pop(idx))

        # 检查端点删除
        if any(i in [0, len(stroke.points)] for i in to_delete):
            print("⚠ 警告：端点被删除，路径已重连")

        stroke.rebuild_indices()
        return deleted

    # ──── Z 轴塑形 ────

    @staticmethod
    def set_z_absolute(points: List[GCodePoint], value: float):
        """批量设定 Z 绝对值"""
        for pt in points:
            pt.z = value

    @staticmethod
    def set_z_delta(points: List[GCodePoint], delta: float):
        """批量增量 Z"""
        for pt in points:
            pt.z += delta

    @staticmethod
    def z_ramp(points: List[GCodePoint],
               z_start: float, z_end: float,
               curve: str = "linear"):
        """
        Z 值斜坡渐变（委托给 TransformManager）。
        """
        TransformManager.z_gradient(points, z_start, z_end, curve)

    # ──── 拆分/合并笔画 ────

    @staticmethod
    def split_stroke(doc: GCodeDocument,
                     stroke_id: int,
                     split_index: int) -> Optional[Tuple[int, int]]:
        """
        在指定索引处拆分笔画。

        拆分后自动插入 G00 抬刀标记。
        如果 split_index 在端点（0 或末尾），拒绝拆分。

        Args:
            doc: 文档
            stroke_id: 要拆分的笔画ID
            split_index: 拆分位置（在该点之后插入G00）

        Returns:
            (原stroke_id, 新stroke_id) 或 None
        """
        # 找到目标 stroke
        target_idx = None
        for i, s in enumerate(doc.strokes):
            if s.stroke_id == stroke_id:
                target_idx = i
                break

        if target_idx is None:
            return None

        stroke = doc.strokes[target_idx]
        n = len(stroke.points)

        if split_index <= 0 or split_index >= n - 1:
            return None  # 不能在端点拆分

        # 分割点集
        left_pts = stroke.points[:split_index + 1]
        right_pts = stroke.points[split_index + 1:]

        # 标记拆分点的最后一个为抬刀
        if left_pts:
            left_pts[-1].is_lift = True

        # 重建右半笔画
        new_stroke = GCodeStroke(
            points=right_pts,
            stroke_id=-1,
            color=stroke.color,
            label=f"{stroke.label}_split",
        )

        # 更新原笔画
        stroke.points = left_pts

        # 插入新笔画
        doc.strokes.insert(target_idx + 1, new_stroke)
        doc.rebuild_all_indices()

        return (stroke.stroke_id, new_stroke.stroke_id)

    @staticmethod
    def merge_strokes(doc: GCodeDocument,
                      stroke_id_a: int,
                      stroke_id_b: int,
                      smooth_window: int = 3) -> bool:
        """
        合并两个笔画，衔接处做 Z 轴平滑。

        Args:
            doc: 文档
            stroke_id_a: 第一个笔画（在前）
            stroke_id_b: 第二个笔画（在后）
            smooth_window: 衔接处平滑窗口大小（点数）

        Returns:
            是否成功
        """
        # 查找两个笔画
        s_a = None
        s_b = None
        for s in doc.strokes:
            if s.stroke_id == stroke_id_a:
                s_a = s
            if s.stroke_id == stroke_id_b:
                s_b = s

        if s_a is None or s_b is None:
            return False

        if not s_a.points or not s_b.points:
            return False

        # 计算两点集端点间距离，决定连接方式
        end_a = s_a.points[-1]
        start_b = s_b.points[0]

        # 在两个端点间插入过渡点（线性插值）
        interp_count = min(smooth_window, 5)
        for i in range(1, interp_count + 1):
            t = i / (interp_count + 1)
            interp_pt = end_a.lerp(start_b, t)
            interp_pt.is_lift = False
            s_a.points.append(interp_pt)

        # Z 平滑：对衔接区域做滑动平均
        smooth_zone = s_a.points[-smooth_window * 2:]
        if len(smooth_zone) >= 3:
            zs = [p.z for p in smooth_zone]
            for _ in range(2):  # 2 轮平滑
                new_zs = list(zs)
                for i in range(1, len(zs) - 1):
                    new_zs[i] = (zs[i - 1] + zs[i] + zs[i + 1]) / 3.0
                zs = new_zs
            for i, pt in enumerate(smooth_zone):
                pt.z = zs[i]

        # 追加 s_b 的点（跳过第一个，避免重复）
        for pt in s_b.points[1:]:
            s_a.points.append(pt)

        # 移除 s_b
        doc.strokes = [s for s in doc.strokes if s.stroke_id != stroke_id_b]
        doc.rebuild_all_indices()

        return True

    # ──── 路径反转 ────

    @staticmethod
    def reverse_path(stroke: GCodeStroke):
        """反转笔画点序（倒着写）"""
        stroke.reverse()

    @staticmethod
    def reverse_selected(doc: GCodeDocument,
                         stroke_ids: List[int]):
        """反转选中笔画"""
        for s in doc.strokes:
            if s.stroke_id in stroke_ids:
                s.reverse()
        doc.rebuild_all_indices()

    # ──── F 值塑形 ────

    @staticmethod
    def f_s_curve(points: List[GCodePoint],
                  f_start: float, f_end: float):
        """
        S 型加减速：开始加速→中间匀速→结束减速。

        Args:
            f_start: 起始进给速率
            f_end: 结束进给速率
        """
        n = len(points)
        if n < 2:
            return

        for i, pt in enumerate(points):
            t = i / (n - 1)  # [0, 1]

            # S 曲线（sigmoid 变体）
            if t < 0.2:
                # 加速段
                local_t = t / 0.2
                factor = 0.5 * (1.0 - math.cos(local_t * math.pi))
            elif t > 0.8:
                # 减速段
                local_t = (t - 0.8) / 0.2
                factor = 0.5 * (1.0 + math.cos(local_t * math.pi))
            else:
                factor = 1.0

            pt.f = f_start + (f_end - f_start) * factor

    @staticmethod
    def f_sine_jitter(points: List[GCodePoint],
                      amplitude: float = 100.0,
                      frequency: float = 2.0,
                      base_f: Optional[float] = None):
        """
        施加正弦波 F 值抖动，消除机械感。

        Args:
            amplitude: 抖动幅度 (mm/min)
            frequency: 抖动频率（笔画全程几个周期）
            base_f: 基础 F 值（None=使用各点现有F值）
        """
        n = len(points)
        if n < 2:
            return

        for i, pt in enumerate(points):
            t = i / (n - 1)
            jitter = amplitude * math.sin(t * 2.0 * math.pi * frequency)
            current_base = base_f if base_f is not None else pt.f
            pt.f = max(50.0, current_base + jitter)

    # ──── 智能重采样 ────

    @staticmethod
    def resample_adaptive(stroke: GCodeStroke,
                          max_angle_deg: float = 10.0,
                          min_spacing: float = 0.1,
                          max_spacing: float = 5.0) -> List[GCodePoint]:
        """
        基于曲率的自适应重采样。

        - 曲率大（转角急）→ 保留/加密点
        - 曲率小（直线）→ 抽稀冗余点

        Args:
            stroke: 要重采样的笔画
            max_angle_deg: 转角超过此值则保留
            min_spacing: 最小点间距 (mm)，近于此值则抽稀
            max_spacing: 最大点间距 (mm)，远于此值则加密

        Returns:
            新点列表
        """
        old_pts = stroke.points
        n = len(old_pts)
        if n < 3:
            return list(old_pts)

        new_pts: List[GCodePoint] = [old_pts[0].copy()]

        for i in range(1, n - 1):
            prev_pt = old_pts[i - 1]
            curr_pt = old_pts[i]
            next_pt = old_pts[i + 1]

            # 计算转角
            v1 = (curr_pt.x - prev_pt.x, curr_pt.y - prev_pt.y)
            v2 = (next_pt.x - curr_pt.x, next_pt.y - curr_pt.y)
            len1 = math.hypot(*v1)
            len2 = math.hypot(*v2)

            angle = 0.0
            if len1 > 0.001 and len2 > 0.001:
                dot = (v1[0] * v2[0] + v1[1] * v2[1]) / (len1 * len2)
                dot = max(-1.0, min(1.0, dot))
                angle = math.degrees(math.acos(dot))

            # 到上一个保留点的距离
            dist_to_last = curr_pt.distance_xy(new_pts[-1])

            should_keep = (
                angle > max_angle_deg or          # 转角大 → 保留
                dist_to_last > max_spacing or      # 间距过大 → 保留
                (dist_to_last >= min_spacing)      # 间距正常 → 保留
            )

            if should_keep:
                new_pt = curr_pt.copy()
                new_pts.append(new_pt)

            # 如果间距过大，插入插值点
            if dist_to_last > max_spacing:
                mid_pt = new_pts[-2].lerp(new_pts[-1], 0.5)
                new_pts.insert(-1, mid_pt)

        # 保留最后一个点
        last = old_pts[-1].copy()
        if len(new_pts) >= 1 and last.distance_xy(new_pts[-1]) >= min_spacing:
            new_pts.append(last)

        # 重新编号
        for i, pt in enumerate(new_pts):
            pt.index = i

        return new_pts

    # ──── 样式刷 ────

    @staticmethod
    def style_brush(source: GCodeStroke,
                    target: GCodeStroke,
                    copy_z: bool = True,
                    copy_f: bool = True):
        """
        将源笔画的 Z/F 波形克隆到目标笔画。

        算法：归一化源波形 → 按目标点数插值 → 应用到目标点。

        Args:
            source: 源笔画（提取样式）
            target: 目标笔画（应用样式）
            copy_z: 是否复制 Z 值波形
            copy_f: 是否复制 F 值波形
        """
        if not source.points or not target.points:
            return

        sn = len(source.points)
        tn = len(target.points)

        # 构建源波形
        src_z = [p.z for p in source.points]
        src_f = [p.f for p in source.points]

        # 线性插值函数
        def _sample_waveform(waveform: List[float], frac: float) -> float:
            """从波形中按 [0,1] 位置采样"""
            pos = frac * (len(waveform) - 1)
            idx_lo = int(pos)
            idx_hi = min(idx_lo + 1, len(waveform) - 1)
            t = pos - idx_lo
            return waveform[idx_lo] + (waveform[idx_hi] - waveform[idx_lo]) * t

        # 应用到目标
        for i, pt in enumerate(target.points):
            frac = i / (tn - 1) if tn > 1 else 0.0

            if copy_z:
                pt.z = _sample_waveform(src_z, frac)
            if copy_f:
                pt.f = _sample_waveform(src_f, frac)

    # ──── 端点磁吸 ────

    @staticmethod
    def endpoint_snap(doc: GCodeDocument, snap_distance: float = 1.0) -> int:
        """
        将距离在 snap_distance 内的端点自动吸附合并。

        遍历所有笔画端点，如果两端点距离 < snap_distance，
        则将其中一点移动到另一点的位置。

        Args:
            doc: 文档
            snap_distance: 吸附距离 (mm)

        Returns:
            吸附合并的次数
        """
        endpoints: List[Tuple[int, int, GCodePoint]] = []
        # 收集所有端点（首、尾）
        for s in doc.strokes:
            if s.points:
                endpoints.append((s.stroke_id, 0, s.points[0]))
                if len(s.points) > 1:
                    endpoints.append((s.stroke_id, len(s.points) - 1,
                                      s.points[-1]))

        snap_count = 0
        merged = set()

        for i in range(len(endpoints)):
            sid_a, idx_a, pt_a = endpoints[i]
            for j in range(i + 1, len(endpoints)):
                sid_b, idx_b, pt_b = endpoints[j]

                if sid_a == sid_b:
                    continue  # 同一笔画不吸附
                if (sid_a, idx_a) in merged or (sid_b, idx_b) in merged:
                    continue

                if pt_a.distance_xy(pt_b) <= snap_distance:
                    # 吸附：将 B 移动到 A 的位置
                    avg_x = (pt_a.x + pt_b.x) / 2.0
                    avg_y = (pt_a.y + pt_b.y) / 2.0
                    avg_z = (pt_a.z + pt_b.z) / 2.0

                    pt_a.x = avg_x
                    pt_a.y = avg_y
                    pt_a.z = avg_z

                    pt_b.x = avg_x
                    pt_b.y = avg_y
                    pt_b.z = avg_z

                    merged.add((sid_a, idx_a))
                    merged.add((sid_b, idx_b))
                    snap_count += 1

        return snap_count
