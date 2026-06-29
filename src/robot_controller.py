"""
robot_controller.py - DexArm 机械臂串口控制器

基于 DexArm GCode 控制协议：
- 串口: 115200-8N1，命令以 \\r\\n 结束
- 响应: ok\\r\\n (成功) / unknow command\\r\\n (失败)
- 上电复位后发送 "start"
"""

import threading
import time
import queue
from typing import Optional, Callable, List

import serial
import serial.tools.list_ports

from .log_manager import log as get_logger


class RobotController:
    """DexArm 机械臂控制器（线程安全）"""

    # ---- 常量 ----
    BAUD_RATE = 115200
    CMD_TERMINATOR = "\r\n"
    RESP_OK = "ok"
    RESP_START = "start"
    RESP_UNKNOWN = "unknow command"

    # GCode 指令
    CMD_HOME = "M1112"           # 回 Home
    CMD_FAST_MODE = "M2001"      # 快速模式
    CMD_LINEAR_MODE = "M2000"    # 直线模式
    CMD_PEN_MODULE = "M888 P0"   # 夹笔模块
    CMD_EMERGENCY_STOP = "M81"   # 急停
    CMD_GET_POS = "M114"         # 获取位置
    CMD_SET_ORIGIN = "G92 X0 Y0 Z0"  # 设定当前点为原点
    CMD_RESET_ORIGIN = "G92.1"   # 重置坐标系
    CMD_ABS_MODE = "G90"         # 绝对定位
    CMD_REL_MODE = "G91"         # 相对定位
    CMD_SOFT_RESTART = "M2007"   # 软重启
    CMD_MOTORS_ON = "M17"        # 电机上电
    CMD_MOTORS_OFF = "M18"       # 电机下电

    def __init__(self):
        self._serial: Optional[serial.Serial] = None
        self._lock = threading.Lock()
        self._cmd_queue: queue.Queue = queue.Queue()
        self._response_queue: queue.Queue = queue.Queue()
        self._running = False
        self._worker_thread: Optional[threading.Thread] = None
        self._connected = False
        self._port_name = ""

        # 回调
        self.on_connected: Optional[Callable[[str], None]] = None
        self.on_disconnected: Optional[Callable[[], None]] = None
        self.on_response: Optional[Callable[[str], None]] = None
        self.on_error: Optional[Callable[[str], None]] = None

        # 工作高度偏移
        self.work_height_offset = 0.0  # mm，加到所有 Z 坐标上

    # ---- 串口管理 ----

    @staticmethod
    def list_ports() -> List[tuple]:
        """列出可用串口，返回 [(device, description), ...]"""
        return [(p.device, p.description or p.device) for p in serial.tools.list_ports.comports()]

    def connect(self, port: str, timeout: float = 10.0) -> bool:
        """
        打开串口并等待 DexArm 启动信号

        DexArm 在不同状态发送不同心跳：
        - 冷启动（串口打开触发复位）→ 发送 "start"
        - 热连接（设备已在运行）  → 每秒发送 "wait"
        两种信号都表示设备存活。

        Args:
            port: 串口名称 (如 "COM3")
            timeout: 等待超时 (秒)

        Returns:
            是否连接成功
        """
        if self._connected:
            self.disconnect()

        get_logger().info(f"正在打开串口 {port} (115200-8N1)")
        try:
            self._serial = serial.Serial(
                port=port,
                baudrate=self.BAUD_RATE,
                bytesize=serial.EIGHTBITS,
                parity=serial.PARITY_NONE,
                stopbits=serial.STOPBITS_ONE,
                timeout=0.5,
                write_timeout=1.0,
                dsrdtr=False,
            )
            self._port_name = port
            get_logger().info(f"串口 {port} 打开成功")
        except serial.SerialException as e:
            get_logger().error(f"无法打开串口 {port}", str(e))
            self._notify_error(f"无法打开串口 {port}: {e}")
            return False

        # 等待设备发来存活信号：start 或 wait
        get_logger().info(f"等待设备存活信号 (超时={timeout}s)...")
        start_time = time.time()
        received_lines: List[str] = []
        device_alive = False

        while time.time() - start_time < timeout:
            try:
                if self._serial.in_waiting:
                    line = self._serial.readline().decode("utf-8", errors="ignore").strip()
                    if line:
                        received_lines.append(line)
                        self._notify_response(f"[连接] {line}")

                        low = line.lower()
                        # 收到 start（冷启动）或 wait（热运行）都表示设备存活
                        if self.RESP_START in low or "wait" in low:
                            get_logger().info(f"检测到存活信号: '{line}'")
                            device_alive = True
                            break
                else:
                    time.sleep(0.1)
            except Exception:
                pass

        if not device_alive:
            get_logger().error(f"连接超时: 未收到存活信号 (收到{len(received_lines)}行)")
            debug_info = "连接失败：未收到 'start' 或 'wait' 信号。"
            if received_lines:
                debug_info += f"\n实际收到: {received_lines[:5]}"
            else:
                debug_info += (
                    "\n未收到任何数据，请检查：\n"
                    "  1. 是否选对了 COM 口？\n"
                    "  2. 设备是否已上电？\n"
                    "  3. USB 线是否支持数据传输？"
                )
            self._notify_error(debug_info)
            self._serial.close()
            self._serial = None
            return False

        # 设备存活，等待就绪后发送初始化指令
        self._connected = True
        time.sleep(0.5)  # 等设备稳定

        # 清空缓冲区中积压的旧数据（start/wait 之后可能还有残留）
        self._serial.reset_input_buffer()

        # 清空缓冲区中积压的旧数据
        self._serial.reset_input_buffer()

        # 初始化
        init_ok = self._init_device()
        if not init_ok:
            self._notify_error("设备初始化失败，请重新连接")
            self._serial.close()
            self._serial = None
            self._connected = False
            return False

        self._start_worker()
        self._notify_connected(port)
        return True

    def _init_device(self) -> bool:
        """初始化设备：模式、模块、坐标系"""
        commands = [
            ("M1112", "归零 Home"),
            ("M2000", "直线模式"),
            ("M888 P0", "夹笔模块"),
            ("G90", "绝对定位"),
            ("G0 F3000", "默认速度"),
            ("G0 X0 Y230 Z100 F3000", "初始位置 X0 Y230 Z100"),
        ]
        for cmd, desc in commands:
            get_logger().send(desc, cmd)
            self._serial.write((cmd + self.CMD_TERMINATOR).encode("utf-8"))
            self._serial.flush()
            # M1112 Home 需要更长时间
            wait = 5.0 if "M1112" in cmd else 0.15
            time.sleep(wait)
            while self._serial.in_waiting:
                resp = self._serial.readline().decode("utf-8", errors="ignore").strip()
                if resp:
                    get_logger().recv(f"{desc} 响应", resp)
                    self._notify_response(f"[初始化] {desc}: {resp}")
            time.sleep(0.05)
        get_logger().info("设备初始化完成")
        return True

    def disconnect(self):
        """断开串口"""
        get_logger().info(f"断开串口 {self._port_name}")
        self._connected = False
        self._running = False

        if self._worker_thread and self._worker_thread.is_alive():
            self._worker_thread.join(timeout=1.0)

        if self._serial and self._serial.is_open:
            try:
                self._serial.close()
            except Exception:
                pass
        self._serial = None
        self._port_name = ""

        # 清空队列
        while not self._cmd_queue.empty():
            self._cmd_queue.get_nowait()
        while not self._response_queue.empty():
            self._response_queue.get_nowait()

        self._notify_disconnected()

    @property
    def is_connected(self) -> bool:
        return self._connected

    @property
    def port_name(self) -> str:
        return self._port_name

    # ---- 工作线程 ----

    def _start_worker(self):
        """启动后台发送/接收线程"""
        self._running = True
        self._worker_thread = threading.Thread(target=self._worker_loop, daemon=True)
        self._worker_thread.start()

    def _worker_loop(self):
        """后台线程：逐条顺序执行，等 ok 再发下一条"""
        get_logger().info("后台通信线程已启动")
        buffer = ""
        while self._running and self._serial and self._serial.is_open:
            try:
                # 消化响应
                buffer = self._drain_responses(buffer)

                # 取一条命令
                try:
                    cmd = self._cmd_queue.get(timeout=0.1)
                except queue.Empty:
                    continue

                if not cmd or not cmd.strip():
                    continue

                # 发送前清空旧响应
                while not self._response_queue.empty():
                    try:
                        self._response_queue.get_nowait()
                    except queue.Empty:
                        break

                # 发送
                self._serial.write((cmd + self.CMD_TERMINATOR).encode("utf-8"))
                self._serial.flush()
                get_logger().info(f"串口已写: {cmd}")

                # 等待 ok（或错误）
                timeout = 5.0
                start = time.time()
                while time.time() - start < timeout:
                    buffer = self._drain_responses(buffer)
                    # 检查是否收到 ok
                    try:
                        resp = self._response_queue.get(timeout=0.05)
                        if resp == self.RESP_OK:
                            break
                        elif "unknow" in resp.lower() or "beyond" in resp.lower():
                            get_logger().warn(f"命令被拒绝: {resp}", cmd)
                            break
                    except queue.Empty:
                        pass

            except serial.SerialException:
                get_logger().error("串口通信异常，连接断开")
                self._connected = False
                self._notify_error("串口通信异常，连接断开")
                break
            except Exception as e:
                get_logger().error(f"通信错误", str(e))
                self._notify_error(f"通信错误: {e}")

    def _drain_responses(self, buffer: str) -> str:
        """读取所有可用的串口响应，返回未处理完的残留"""
        if not self._serial or not self._serial.is_open:
            return buffer
        while self._serial.in_waiting:
            data = self._serial.read(self._serial.in_waiting).decode("utf-8", errors="ignore")
            buffer += data
        while "\n" in buffer:
            line, buffer = buffer.split("\n", 1)
            line = line.strip()
            if line:
                get_logger().recv("收到", line)
                if line.lower() != "wait":
                    self._response_queue.put(line)
                self._notify_response(line)
        return buffer

    # ---- 命令发送 ----

    def _send_raw(self, cmd: str):
        """直接发送原始命令（不排队）"""
        if self._serial and self._serial.is_open and cmd and cmd.strip():
            get_logger().send("直接发送", cmd)
            with self._lock:
                self._serial.write((cmd + self.CMD_TERMINATOR).encode("utf-8"))
                self._serial.flush()

    def send_command(self, cmd: str) -> bool:
        """发送命令到队列（纯异步，不阻塞主线程）"""
        if not self._connected:
            return False
        if not cmd or not cmd.strip():
            return False
        get_logger().send("发送", cmd)
        self._cmd_queue.put(cmd)
        return True

    def send_gcode_line(self, line: str) -> bool:
        """发送单行 GCode（用于实时流式发送）"""
        if not self._connected:
            get_logger().warn("发送失败：设备未连接", line)
            return False
        get_logger().send("流式发送", line)
        self._cmd_queue.put(line)
        return True

    # ---- 高级控制 ----

    def home(self) -> bool:
        """回 Home 位置"""
        get_logger().info("执行 Home")
        return self.send_command(self.CMD_HOME)

    def emergency_stop(self):
        """紧急停止"""
        get_logger().warn("🛑 紧急停止!")
        self._send_raw(self.CMD_EMERGENCY_STOP)
        # 清空待发送队列
        while not self._cmd_queue.empty():
            try:
                self._cmd_queue.get_nowait()
            except queue.Empty:
                break

    def set_work_origin(self):
        """设定当前点为工作原点"""
        self.send_command(self.CMD_SET_ORIGIN)

    def move_relative(self, x: float = 0, y: float = 0, z: float = 0,
                      feed: float = 3000):
        """相对移动（异步）"""
        parts = ["G1"]
        if x != 0:
            parts.append(f"X{x:.3f}")
        if y != 0:
            parts.append(f"Y{y:.3f}")
        if z != 0:
            parts.append(f"Z{z:.3f}")
        parts.append(f"F{feed:.0f}")
        self.send_command(" ".join(parts))

    def move_z_relative(self, dz: float, feed: float = 2000):
        """Z轴相对移动（异步，不阻塞）"""
        get_logger().info(f"Z轴相对移动: {dz:+.1f}mm")
        self.send_command("G91")
        self.send_command(f"G1 Z{dz:.3f} F{feed:.0f}")
        self.send_command("G90")

    def set_pen_down(self, z: float):
        """下笔到指定 Z 高度"""
        self.send_command(f"G1 Z{z:.3f} F2000")

    def set_pen_up(self, safe_z: float = 10.0):
        """抬笔到安全高度"""
        self.send_command(f"G0 Z{safe_z:.3f} F3000")

    def move_to(self, x: float, y: float, z: float, linear: bool = True, feed: float = 3000):
        """
        绝对移动到目标点（应用工作高度偏移）

        Args:
            x, y: 目标坐标 (mm)
            z: 雕刻 Z 坐标 (mm)，实际发送 = work_height_offset + z
            linear: True=G1直线, False=G0快速
            feed: 速度 (mm/min)
        """
        actual_z = self.work_height_offset + z
        cmd_type = "G1" if linear else "G0"
        cmd = f"{cmd_type} X{x:.3f} Y{y:.3f} Z{actual_z:.3f} F{feed:.0f}"
        self.send_command(cmd)

    # ---- 回调通知 ----

    def _notify_connected(self, port: str):
        if self.on_connected:
            self.on_connected(port)

    def _notify_disconnected(self):
        if self.on_disconnected:
            self.on_disconnected()

    def _notify_response(self, line: str):
        if self.on_response:
            self.on_response(line)

    def _notify_error(self, msg: str):
        get_logger().error(msg)
        if self.on_error:
            self.on_error(msg)
