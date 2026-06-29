"""
file_manager.py - 文件管理器

负责项目的保存、加载、导入、导出。
使用自定义 .rw (RealWrite) JSON 格式存储。
"""

import json
import os
from typing import List, Optional

from .stroke import Stroke


class FileManager:
    """管理 RealWrite 项目文件的读写"""

    # 项目元数据
    METADATA_VERSION = "1.0"
    FILE_EXTENSION = ".rw"

    @staticmethod
    def save_project(filepath: str, strokes: List[Stroke],
                     canvas_width: int, canvas_height: int,
                     scale: float = 1.0, origin_x: float = 0.0,
                     origin_y: float = 0.0) -> bool:
        """
        保存项目到 .rw 文件

        Args:
            filepath: 保存路径
            strokes: 笔画列表
            canvas_width: 画布宽度
            canvas_height: 画布高度
            scale: GCode 缩放比例
            origin_x: GCode 原点X(mm)
            origin_y: GCode 原点Y(mm)

        Returns:
            是否保存成功
        """
        try:
            # 确保扩展名正确
            if not filepath.endswith(FileManager.FILE_EXTENSION):
                filepath += FileManager.FILE_EXTENSION

            data = {
                "version": FileManager.METADATA_VERSION,
                "canvas": {
                    "width": canvas_width,
                    "height": canvas_height,
                },
                "gcode_settings": {
                    "scale": scale,
                    "origin_x": origin_x,
                    "origin_y": origin_y,
                },
                "strokes": [s.to_dict() for s in strokes],
            }

            with open(filepath, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)

            return True
        except Exception as e:
            print(f"保存失败: {e}")
            return False

    @staticmethod
    def load_project(filepath: str) -> Optional[dict]:
        """
        从 .rw 文件加载项目

        Returns:
            dict 包含 strokes, canvas_width, canvas_height,
                 scale, origin_x, origin_y
            或 None (加载失败)
        """
        try:
            with open(filepath, "r", encoding="utf-8") as f:
                data = json.load(f)

            strokes = [Stroke.from_dict(sd) for sd in data.get("strokes", [])]
            canvas_info = data.get("canvas", {})
            gcode_settings = data.get("gcode_settings", {})

            return {
                "strokes": strokes,
                "canvas_width": canvas_info.get("width", 800),
                "canvas_height": canvas_info.get("height", 800),
                "scale": gcode_settings.get("scale", 1.0),
                "origin_x": gcode_settings.get("origin_x", 0.0),
                "origin_y": gcode_settings.get("origin_y", 0.0),
            }
        except Exception as e:
            print(f"加载失败: {e}")
            return None

    @staticmethod
    def export_gcode(filepath: str, gcode_text: str) -> bool:
        """
        导出 GCode 文本到文件

        Args:
            filepath: 导出路径 (.gcode 或 .nc)
            gcode_text: GCode 文本内容

        Returns:
            是否成功
        """
        try:
            if not (filepath.endswith(".gcode") or
                    filepath.endswith(".nc") or
                    filepath.endswith(".ngc")):
                filepath += ".gcode"

            with open(filepath, "w", encoding="utf-8") as f:
                f.write(gcode_text)
            return True
        except Exception as e:
            print(f"导出失败: {e}")
            return False

    @staticmethod
    def import_svg(filepath: str) -> Optional[List[Stroke]]:
        """
        导入 SVG 文件（简单路径支持）

        Returns:
            解析出的笔画列表，或 None
        """
        try:
            import xml.etree.ElementTree as ET

            tree = ET.parse(filepath)
            root = tree.getroot()

            # SVG 命名空间
            ns = {"svg": "http://www.w3.org/2000/svg"}

            strokes = []
            # 解析 path 元素
            for path_elem in root.findall(".//svg:path", ns) + \
                             root.findall(".//path"):
                d_attr = path_elem.get("d", "")
                if d_attr:
                    # 简单的路径解析（只支持 M 和 L 命令）
                    stroke = Stroke()
                    parts = d_attr.replace(",", " ").split()
                    i = 0
                    current_x, current_y = 0.0, 0.0
                    while i < len(parts):
                        cmd = parts[i].upper() if parts[i].isalpha() else None
                        if cmd in ("M", "L"):
                            i += 1
                            if i + 1 < len(parts):
                                try:
                                    x = float(parts[i])
                                    y = float(parts[i + 1])
                                    current_x, current_y = x, y
                                    if cmd == "M" and stroke.points:
                                        strokes.append(stroke)
                                        stroke = Stroke()
                                    stroke.add_point(x, y, 0.5, 0)
                                    i += 2
                                except ValueError:
                                    i += 1
                            else:
                                break
                        else:
                            i += 1
                    if stroke.points:
                        strokes.append(stroke)
            return strokes if strokes else None
        except Exception as e:
            print(f"SVG 导入失败: {e}")
            return None

    @staticmethod
    def export_svg(filepath: str, strokes: List[Stroke],
                   width: int, height: int) -> bool:
        """
        导出为 SVG 文件
        """
        try:
            if not filepath.endswith(".svg"):
                filepath += ".svg"

            svg_parts = [
                '<?xml version="1.0" encoding="UTF-8"?>',
                f'<svg xmlns="http://www.w3.org/2000/svg" '
                f'width="{width}" height="{height}" '
                f'viewBox="0 0 {width} {height}">',
                f'<rect width="{width}" height="{height}" fill="white"/>',
            ]

            for stroke in strokes:
                if len(stroke.points) < 2:
                    continue
                path_d = []
                for i, pt in enumerate(stroke.points):
                    cmd = "M" if i == 0 else "L"
                    path_d.append(f"{cmd} {pt.x:.1f} {pt.y:.1f}")
                d_attr = " ".join(path_d)
                svg_parts.append(
                    f'<path d="{d_attr}" fill="none" '
                    f'stroke="{stroke.color}" '
                    f'stroke-width="{stroke.pen_width}" '
                    f'stroke-linecap="round" stroke-linejoin="round"/>'
                )

            svg_parts.append("</svg>")

            with open(filepath, "w", encoding="utf-8") as f:
                f.write("\n".join(svg_parts))
            return True
        except Exception as e:
            print(f"SVG 导出失败: {e}")
            return False
