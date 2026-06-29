# RealWrite

使用 **XP-Pen Deco 640** 手写板书写，实时控制 **DexArm 机械臂** 进行三维雕刻/书写。

## 功能

- 🖊 **手写笔采集** — 位置、压感、倾斜角、速度
- 🤖 **机械臂实时跟随** — 书写时同步发送 GCode 指令
- 📐 **Z轴深度映射** — 压感→雕刻深度，速度→进给速率
- ⚙ **导出设置** — 缩放比例、原点偏移、安全高度、雕刻区间
- 💾 **项目文件** — `.rw` 格式保存/加载，支持 SVG 导入/导出

## 依赖

- Python 3.9+
- PyQt5
- pyserial
- numpy

## 安装

```bash
python -m venv .venv
.venv\Scripts\activate      # Windows
source .venv/bin/activate   # Linux/Mac
pip install -r requirements.txt
```

## 运行

```bash
python main.py
```

## 工作流程

1. **连接机械臂** — 选择串口 → 点击连接
2. **校准工作高度** — 使用 Z↑/Z↓ 按钮调整笔尖到纸张表面 → 点击"设为工作高度"
3. **勾选实时发送** — 在工具栏勾选"实时发送机械臂"
4. **书写** — 在手写板上书写，机械臂同步跟随
5. **导出** — `Ctrl+E` 导出带有工作高度偏移的 GCode 文件

## 项目结构

```
realWrite/
├── main.py                    # 入口
├── requirements.txt
└── src/
    ├── canvas.py              # 绘图画布 + 手写笔事件
    ├── stroke.py              # 笔画数据模型
    ├── gcode_generator.py     # GCode 生成引擎
    ├── file_manager.py        # 文件读写
    ├── settings_dialog.py     # 导出设置对话框
    ├── robot_controller.py    # DexArm 串口控制
    ├── robot_panel.py         # 机械臂控制面板
    └── main_window.py         # 主窗口
```

## 快捷键

| 快捷键 | 功能 |
|--------|------|
| `Ctrl+S` | 保存项目 |
| `Ctrl+O` | 打开项目 |
| `Ctrl+Z` | 撤回笔画 |
| `Ctrl+E` | 导出 GCode |
| `Ctrl+P` | 预览 GCode |
| `Ctrl++/-` | 缩放画布 |
