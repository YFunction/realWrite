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


class RobotController:
    """DexArm 机械臂控制器（线程安全）"""

    # ---- 常量 ----
    BAUD_RATE = 115200
    CMD_TERMINATOR = "\r\n"
    RESP_OK = "ok"
    RESP_START = "start"
    RESP_UNKNOWN = "unknow command"

    # GCode 指令
    CMD_HOME = "M1111"           # 回 Home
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
    def list_ports() -> List[str]:
        """列出可用串口"""
        return [p.device for p in serial.tools.list_ports.comports()]

    def connect(self, port: str, timeout: float = 5.0) -> bool:
        """
        打开串口并等待 DexArm 启动信号

        Args:
            port: 串口名称 (如 "COM3")
            timeout: 等待超时 (秒)

        Returns:
            是否连接成功
        """
        if self._connected:
            self.disconnect()

        try:
            self._serial = serial.Serial(
                port=port,
                baudrate=self.BAUD_RATE,
                bytesize=serial.EIGHTBITS,
                parity=serial.PARITY_NONE,
                stopbits=serial.STOPBITS_ONE,
                timeout=0.1,
                write_timeout=1.0,
            )
            self._port_name = port
        except serial.SerialException as e:
            self._notify_error(f"无法打开串口 {port}: {e}")
            return False

        # 等待设备发送 "start"
        start_time = time.time()
        self._serial.reset_input_buffer()
        self._serial.write(b"\r\n")  # 触发唤醒

        while time.time() - start_time < timeout:
            try:
                line = self._serial.readline().decode("utf-8", errors="ignore").strip()
                if self.RESP_START in line.lower():
                    self._connected = True
                    self._start_worker()
                    self._notify_connected(port)
                    # 初始化：直线模式 + 夹笔模块 + 绝对定位
                    self._send_raw("M2000")
                    time.sleep(0.05)
                    self._send_raw("M888 P0")
                    time.sleep(0.05)
                    self._send_raw("G90")
                    time.sleep(0.05)
                    self._send_raw("G0 F3000")
                    return True
            except Exception:
                pass

        self._serial.close()
        self._serial = None
        self._notify_error(f"连接超时：未收到 '{self.RESP_START}' 信号")
        return False

    def disconnect(self):
        """断开串口"""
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
        """后台线程：串行发送命令 & 读取响应"""
        buffer = ""
        while self._running and self._serial and self._serial.is_open:
            try:
                # 发送队列中的命令
                try:
                    cmd = self._cmd_queue.get(timeout=0.05)
                    if cmd:
                        self._serial.write((cmd + self.CMD_TERMINATOR).encode("utf-8"))
                        self._serial.flush()
                except queue.Empty:
                    pass

                # 读取响应
                if self._serial.in_waiting:
                    data = self._serial.read(self._serial.in_waiting).decode("utf-8", errors="ignore")
                    buffer += data
                    while "\n" in buffer:
                        line, buffer = buffer.split("\n", 1)
                        line = line.strip()
                        if line:
                            self._response_queue.put(line)
                            self._notify_response(line)

            except serial.SerialException:
                self._connected = False
                self._notify_error("串口通信异常，连接断开")
                break
            except Exception as e:
                self._notify_error(f"通信错误: {e}")

    # ---- 命令发送 ----

    def _send_raw(self, cmd: str):
        """直接发送原始命令（不排队）"""
        if self._serial and self._serial.is_open:
            with self._lock:
                self._serial.write((cmd + self.CMD_TERMINATOR).encode("utf-8"))
                self._serial.flush()

    def send_command(self, cmd: str, wait_ok: bool = False, timeout: float = 3.0) -> bool:
        """
        发送命令到队列

        Args:
            cmd: GCode 指令
            wait_ok: 是否等待 ok 响应
            timeout: 等待超时

        Returns:
            是否成功（仅在 wait_ok=True 时有意义）
        """
        if not self._connected:
            self._notify_error("机械臂未连接")
            return False

        self._cmd_queue.put(cmd)

        if wait_ok:
            start = time.time()
            while time.time() - start < timeout:
                try:
                    resp = self._response_queue.get(timeout=0.1)
                    if resp == self.RESP_OK:
                        return True
                    elif "unknow" in resp.lower():
                        return False
                except queue.Empty:
                    pass
            return False
        return True

    def send_gcode_line(self, line: str) -> bool:
        """发送单行 GCode（用于实时流式发送）"""
        if not self._connected:
            return False
        self._cmd_queue.put(line)
        return True

    # ---- 高级控制 ----

    def home(self) -> bool:
        """回 Home 位置"""
        return self.send_command(self.CMD_HOME, wait_ok=True)

    def emergency_stop(self):
        """紧急停止"""
        self._send_raw(self.CMD_EMERGENCY_STOP)  # 直接发送，不排队
        # 清空待发送队列
        while not self._cmd_queue.empty():
            try:
                self._cmd_queue.get_nowait()
            except queue.Empty:
                break

    def set_work_origin(self):
        """设定当前点为工作原点"""
        self.send_command(self.CMD_SET_ORIGIN, wait_ok=True)

    def move_relative(self, x: float = 0, y: float = 0, z: float = 0,
                      feed: float = 3000, linear: bool = True):
        """
        相对移动

        Args:
            x, y, z: 各轴位移 (mm)
            feed: 速度 (mm/min)
            linear: True=直线G1, False=快速G0
        """
        cmd_type = "G1" if linear else "G0"
        parts = [cmd_type]
        if x != 0:
            parts.append(f"X{x:.3f}")
        if y != 0:
            parts.append(f"Y{y:.3f}")
        if z != 0:
            parts.append(f"Z{z:.3f}")
        parts.append(f"F{feed:.0f}")
        self.send_command(" ".join(parts), wait_ok=True)

    def move_z_relative(self, dz: float, feed: float = 2000):
        """Z轴相对移动"""
        self.send_command("G91", wait_ok=True)
        self.move_relative(z=dz, feed=feed, linear=True)
        self.send_command("G90", wait_ok=True)

    def set_pen_down(self, z: float):
        """下笔到指定 Z 高度"""
        self.send_command(f"G1 Z{z:.3f} F2000", wait_ok=True)

    def set_pen_up(self, safe_z: float = 10.0):
        """抬笔到安全高度"""
        self.send_command(f"G0 Z{safe_z:.3f} F3000", wait_ok=True)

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
        if self.on_error:
            self.on_error(msg)
