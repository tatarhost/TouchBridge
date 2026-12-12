from __future__ import annotations

import io
import os
import queue
import shutil
import struct
import subprocess
import sys
import threading
import time
import tkinter as tk
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tkinter import messagebox, ttk
from typing import Optional

from PIL import Image, ImageTk

APP_TITLE = "TouchBridge PC"
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
MAX_PNG_BYTES = 96 * 1024 * 1024


def app_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def bundled_path(name: str) -> Optional[Path]:
    temp_root = Path(getattr(sys, "_MEIPASS", app_root()))
    for candidate in (temp_root / name, app_root() / name, app_root() / "platform-tools" / name):
        if candidate.is_file():
            return candidate
    return None


def find_adb() -> Optional[str]:
    path = bundled_path("adb.exe")
    if path:
        return str(path)
    return shutil.which("adb")


def run_process(args: list[str], timeout: float = 8.0) -> subprocess.CompletedProcess:
    return subprocess.run(
        args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        timeout=timeout, creationflags=CREATE_NO_WINDOW, check=False,
    )


def is_input_permission_error(detail: str) -> bool:
    lowered = detail.casefold()
    return "inject_events" in lowered or "injecting input events" in lowered


def make_input_denied_message(detail: str) -> str:
    fields = {}
    for line in detail.splitlines():
        if ":" in line:
            key, value = line.split(":", 1)
            fields[key.strip().casefold()] = value.strip()
    manufacturer = fields.get("производитель", "").casefold()
    model = fields.get("модель", "")
    android = fields.get("android", "")

    if any(name in manufacturer for name in ("xiaomi", "redmi", "poco")):
        device = "Xiaomi / Redmi / POCO"
        steps = (
            "Проверь дополнительный переключатель «USB debugging (Security settings)» "
            "в Настройки → Дополнительные настройки → Для разработчиков. Обычная "
            "«Отладка по USB» уже работает, но на некоторых прошивках Xiaomi для "
            "управления нужен отдельный переключатель.\n\n"
            "Если пункт есть — включи его, подтверди системный запрос, переподключи "
            "кабель и снова нажми «Проверить управление». Если пункта нет, прошивка "
            "может не разрешать ввод через ADB. Не пытайся выдавать INJECT_EVENTS "
            "командой pm grant: это привилегированное системное разрешение."
        )
    else:
        device = manufacturer or "Android"
        steps = (
            "ADB подключён, но Android запрещает ввод. Проверь документацию "
            "производителя на предмет отдельного разрешения для управления через USB. "
            "INJECT_EVENTS — привилегированное системное разрешение; обычный ADB shell "
            "не может выдать его командой pm grant."
        )

    identity = f"Устройство: {device}"
    if model:
        identity += f" / {model}"
    if android:
        identity += f" / Android {android}"
    return (
        "ЭКРАН ПЕРЕДАЁТСЯ, НО ANDROID ОТКЛОНИЛ УПРАВЛЕНИЕ.\n\n"
        + identity + "\n\n" + steps
        + "\n\nТекущая диагностика:\n" + detail[:900]
    )


def read_exact(stream, count: int, stop_event: Optional[threading.Event] = None) -> Optional[bytes]:
    data = bytearray()
    while len(data) < count:
        if stop_event and stop_event.is_set():
            return None
        chunk = stream.read(count - len(data))
        if not chunk:
            return None
        data.extend(chunk)
    return bytes(data)


def read_png_frame(stream, stop_event: threading.Event) -> Optional[bytes]:
    # Find the PNG header even if the remote shell emitted startup text.
    window = bytearray()
    while not stop_event.is_set():
        byte = read_exact(stream, 1, stop_event)
        if byte is None:
            return None
        window.extend(byte)
        if len(window) > 8:
            del window[0]
        if len(window) == 8 and bytes(window) == PNG_SIGNATURE:
            break
    if stop_event.is_set():
        return None

    frame = bytearray(PNG_SIGNATURE)
    while not stop_event.is_set():
        header = read_exact(stream, 8, stop_event)
        if header is None:
            return None
        length = struct.unpack(">I", header[:4])[0]
        chunk_type = header[4:8]
        if length > MAX_PNG_BYTES or len(frame) + length + 12 > MAX_PNG_BYTES:
            return None
        payload_crc = read_exact(stream, length + 4, stop_event)
        if payload_crc is None:
            return None
        frame.extend(header)
        frame.extend(payload_crc)
        if chunk_type == b"IEND":
            return bytes(frame)
    return None


class LatestFrame:
    """A one-frame mailbox: slow UI never builds an unbounded frame backlog."""
    def __init__(self):
        self._lock = threading.Lock()
        self._frame: Optional[bytes] = None

    def put(self, value: bytes) -> None:
        with self._lock:
            self._frame = value

    def take(self) -> Optional[bytes]:
        with self._lock:
            value = self._frame
            self._frame = None
            return value


class ScreenStream(threading.Thread):
    def __init__(self, adb: str, serial: str, output: LatestFrame, status: queue.Queue):
        super().__init__(daemon=True, name="TouchBridge-screen")
        self.adb = adb
        self.serial = serial
        self.output = output
        self.status = status
        self.stop_event = threading.Event()
        self._process_lock = threading.Lock()
        self.process: Optional[subprocess.Popen] = None
        self.frames = 0
        self.last_fps_time = time.monotonic()

    def stop(self) -> None:
        self.stop_event.set()
        with self._process_lock:
            process = self.process
        if process and process.poll() is None:
            try:
                process.terminate()
            except OSError:
                pass

    def run(self) -> None:
        remote = "while true; do screencap -p; sleep 0.10; done"
        command = [self.adb, "-s", self.serial, "exec-out", "sh", "-c", remote]
        retry_delay = 0.5
        while not self.stop_event.is_set():
            process = None
            try:
                process = subprocess.Popen(
                    command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL, bufsize=0, creationflags=CREATE_NO_WINDOW,
                )
                with self._process_lock:
                    self.process = process
                if process.stdout is None:
                    raise RuntimeError("ADB не создал поток экрана")
                self.status.put("Поток экрана подключён")
                retry_delay = 0.5
                while not self.stop_event.is_set():
                    frame = read_png_frame(process.stdout, self.stop_event)
                    if frame is None:
                        break
                    self.output.put(frame)
                    self.frames += 1
                    now = time.monotonic()
                    if now - self.last_fps_time >= 2.0:
                        fps = self.frames / (now - self.last_fps_time)
                        self.status.put(f"Трансляция • {fps:.1f} кадр/с")
                        self.frames = 0
                        self.last_fps_time = now
            except Exception as exc:
                self.status.put(f"Ошибка трансляции: {exc}")
            finally:
                if process:
                    if process.poll() is None:
                        try:
                            process.terminate()
                            process.wait(timeout=1.0)
                        except Exception:
                            try:
                                process.kill()
                            except OSError:
                                pass
                    if process.stdout:
                        try:
                            process.stdout.close()
                        except OSError:
                            pass
                with self._process_lock:
                    if self.process is process:
                        self.process = None
            if not self.stop_event.is_set():
                self.status.put("Поток прерван • переподключение…")
                self.stop_event.wait(retry_delay)
                retry_delay = min(retry_delay * 1.5, 3.0)


class ADBCommandWorker:
    """Serializes input commands so taps/swipes cannot overtake one another."""
    def __init__(self, adb: str, status: queue.Queue):
        self.adb = adb
        self.status = status
        self.tasks: queue.Queue = queue.Queue()
        self.thread = threading.Thread(target=self._run, daemon=True, name="TouchBridge-adb")
        self.thread.start()

    def submit(self, serial: str, *args: str, report_success: bool = False) -> None:
        self.tasks.put((serial, tuple(args), report_success))

    def _device_diagnostics(self, serial: str) -> str:
        fields = []
        checks = [
            ("ADB shell", ["id"]),
            ("Производитель", ["getprop", "ro.product.manufacturer"]),
            ("Модель", ["getprop", "ro.product.model"]),
            ("Android", ["getprop", "ro.build.version.release"]),
        ]
        for label, command in checks:
            try:
                result = run_process([self.adb, "-s", serial, "shell", *command], timeout=4)
                value = (result.stdout + result.stderr).decode("utf-8", "replace").strip()
                if value:
                    fields.append(f"{label}: {value[:180]}")
            except Exception as exc:
                fields.append(f"{label}: {exc}")

        # Read package metadata rather than using the unsupported
        # "cmd package check-permission" subcommand.
        try:
            result = run_process(
                [self.adb, "-s", serial, "shell", "dumpsys", "package", "com.android.shell"],
                timeout=6,
            )
            dump = (result.stdout + result.stderr).decode("utf-8", "replace")
            matches = [line.strip() for line in dump.splitlines()
                       if "INJECT_EVENTS" in line.upper()]
            fields.append("INJECT_EVENTS package metadata: " +
                          (" | ".join(matches[:6]) if matches else "not exposed by dumpsys"))
        except Exception as exc:
            fields.append(f"INJECT_EVENTS package metadata: unavailable ({exc})")
        return "\\n".join(fields)

    def _run(self) -> None:
        while True:
            task = self.tasks.get()
            if task is None:
                return
            serial, args, report_success = task
            try:
                result = run_process([self.adb, "-s", serial, "shell", *args], timeout=6)
                detail = (result.stderr + result.stdout).decode("utf-8", "replace").strip()
                if result.returncode != 0:
                    if is_input_permission_error(detail):
                        diagnostics = self._device_diagnostics(serial)
                        self.status.put(("input_denied", diagnostics + "\n\n" + detail[:700]))
                    else:
                        self.status.put(("command_error", detail[:500] or "Команда ADB отклонена"))
                elif report_success:
                    self.status.put(("input_ok", "ADB разрешил тестовое событие"))
            except Exception as exc:
                self.status.put(("command_error", f"Ошибка ADB-команды: {exc}"))

    def close(self) -> None:
        self.tasks.put(None)


def calculate_transform(source_w: int, source_h: int, canvas_w: int, canvas_h: int,
                        mode: str = "Обычный", dead_side: str = "Снизу",
                        dead_percent: int = 18, crop=(0, 0, 0, 0)):
    """Return source and destination rectangles for the screen preview."""
    view_x, view_y = 12.0, 12.0
    view_w, view_h = max(1.0, canvas_w - 24.0), max(1.0, canvas_h - 24.0)
    sx, sy, sw, sh = 0.0, 0.0, float(source_w), float(source_h)
    safe_x, safe_y, safe_w, safe_h = view_x, view_y, view_w, view_h

    if mode == "Сжатие Dead Zone":
        p = max(5, min(45, int(dead_percent))) / 100.0
        if dead_side == "Сверху":
            safe_y += view_h * p
            safe_h *= 1.0 - p
        elif dead_side == "Снизу":
            safe_h *= 1.0 - p
        elif dead_side == "Слева":
            safe_x += view_w * p
            safe_w *= 1.0 - p
        elif dead_side == "Справа":
            safe_w *= 1.0 - p
    elif mode == "Обрезка краёв":
        left, right, top, bottom = (max(0, min(40, int(v))) for v in crop)
        right = min(right, 80 - left)
        bottom = min(bottom, 80 - top)
        sx = source_w * left / 100.0
        sy = source_h * top / 100.0
        sw = source_w * (100 - left - right) / 100.0
        sh = source_h * (100 - top - bottom) / 100.0

    scale = min(safe_w / sw, safe_h / sh)
    dest_w, dest_h = sw * scale, sh * scale
    dest_x = safe_x + (safe_w - dest_w) / 2.0
    dest_y = safe_y + (safe_h - dest_h) / 2.0
    return (sx, sy, sw, sh, dest_x, dest_y, dest_w, dest_h)


def map_preview_point(transform, source_w: int, source_h: int,
                      x: float, y: float, clamp: bool = False):
    if not transform:
        return None
    sx, sy, sw, sh, dx, dy, dw, dh = transform
    if dw <= 0 or dh <= 0:
        return None
    if not clamp and (x < dx or y < dy or x >= dx + dw or y >= dy + dh):
        return None
    x = max(dx, min(dx + dw - 1, x))
    y = max(dy, min(dy + dh - 1, y))
    px = int(sx + (x - dx) * sw / dw)
    py = int(sy + (y - dy) * sh / dh)
    return (max(0, min(source_w - 1, px)), max(0, min(source_h - 1, py)))


class TouchBridgePC:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title(APP_TITLE)
        self.root.geometry("1280x820")
        self.root.minsize(940, 620)
        self.root.configure(bg="#080808")

        self.adb = find_adb()
        self.devices: dict[str, tuple[str, str]] = {}
        self.stream: Optional[ScreenStream] = None
        self.frames = LatestFrame()
        self.status_queue: queue.Queue = queue.Queue()
        self.current_image: Optional[Image.Image] = None
        self.photo: Optional[ImageTk.PhotoImage] = None
        self.image_item: Optional[int] = None
        self.transform: Optional[tuple[float, ...]] = None
        self.press_point: Optional[tuple[int, int]] = None
        self.press_time = 0.0
        self.closing = False
        self.input_blocked = False
        self.commands = ADBCommandWorker(self.adb, self.status_queue) if self.adb else None

        self.mode = tk.StringVar(value="Сжатие Dead Zone")
        self.dead_side = tk.StringVar(value="Снизу")
        self.dead_percent = tk.IntVar(value=18)
        self.crop_left = tk.IntVar(value=0)
        self.crop_right = tk.IntVar(value=0)
        self.crop_top = tk.IntVar(value=0)
        self.crop_bottom = tk.IntVar(value=0)
        self.device_choice = tk.StringVar(value="")
        self.status_text = tk.StringVar(value="ADB не найден" if not self.adb else "Подключи Android по USB")

        self._build_ui()
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.refresh_devices()
        self.root.after(25, self._poll)

    def _build_ui(self) -> None:
        style = ttk.Style()
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("TB.TCombobox", fieldbackground="#202020", background="#202020",
                        foreground="#eeeeee", arrowcolor="#ffffff")
        header = tk.Frame(self.root, bg="#080808")
        header.pack(fill="x", padx=22, pady=(18, 12))
        tk.Label(header, text="TOUCHBRIDGE", fg="#ffffff", bg="#080808",
                 font=("Segoe UI", 19, "bold")).pack(side="left")
        tk.Label(header, text="PC CONTROLLER / USB", fg="#858585", bg="#080808",
                 font=("Segoe UI", 9)).pack(side="left", padx=(14, 0), pady=(8, 0))
        tk.Label(header, textvariable=self.status_text, fg="#c5c5c5", bg="#080808",
                 font=("Segoe UI", 9)).pack(side="right", pady=(8, 0))

        body = tk.Frame(self.root, bg="#080808")
        body.pack(fill="both", expand=True, padx=22, pady=(0, 20))
        panel = tk.Frame(body, bg="#111111", width=290)
        panel.pack(side="left", fill="y", padx=(0, 14))
        panel.pack_propagate(False)
        viewer = tk.Frame(body, bg="#111111")
        viewer.pack(side="left", fill="both", expand=True)

        self._section(panel, "ПОДКЛЮЧЕНИЕ")
        self.device_box = ttk.Combobox(panel, textvariable=self.device_choice,
                                       state="readonly", style="TB.TCombobox")
        self.device_box.pack(fill="x", padx=14, pady=(4, 8))
        row = tk.Frame(panel, bg="#111111")
        row.pack(fill="x", padx=14)
        self._button(row, "ОБНОВИТЬ", self.refresh_devices).pack(side="left", fill="x", expand=True)
        self._button(row, "СТАРТ", self.start_stream, bright=True).pack(
            side="left", fill="x", expand=True, padx=(7, 0))
        self._button(panel, "ОСТАНОВИТЬ", self.stop_stream).pack(fill="x", padx=14, pady=(8, 5))

        self._section(panel, "УПРАВЛЕНИЕ")
        row2 = tk.Frame(panel, bg="#111111")
        row2.pack(fill="x", padx=14, pady=(4, 6))
        for label, key in [("НАЗАД", "4"), ("HOME", "3"), ("ОКНА", "187")]:
            self._button(row2, label, lambda k=key: self.send_key(k)).pack(
                side="left", expand=True, fill="x", padx=(0, 4))
        self._button(panel, "ПРОВЕРИТЬ УПРАВЛЕНИЕ", self.test_input_access).pack(
            fill="x", padx=14, pady=(0, 7))
        row3 = tk.Frame(panel, bg="#111111")
        row3.pack(fill="x", padx=14, pady=(0, 8))
        self._button(row3, "VOL −", lambda: self.send_key("25")).pack(
            side="left", expand=True, fill="x", padx=(0, 4))
        self._button(row3, "VOL +", lambda: self.send_key("24")).pack(
            side="left", expand=True, fill="x")
        tk.Label(panel, text="Клик мышью — касание. Зажми и веди — свайп.",
                 fg="#888888", bg="#111111", justify="left", wraplength=250,
                 font=("Segoe UI", 9)).pack(fill="x", padx=14, pady=(0, 10))

        self._section(panel, "DEAD ZONE / ОБРЕЗКА")
        self._label(panel, "РЕЖИМ ЭКРАНА")
        mode_box = ttk.Combobox(panel, textvariable=self.mode, state="readonly",
                                values=["Обычный", "Сжатие Dead Zone", "Обрезка краёв"],
                                style="TB.TCombobox")
        mode_box.pack(fill="x", padx=14, pady=(2, 8))
        mode_box.bind("<<ComboboxSelected>>", lambda _e: self.redraw())

        self._label(panel, "НЕРАБОЧАЯ СТОРОНА")
        side_box = ttk.Combobox(panel, textvariable=self.dead_side, state="readonly",
                                values=["Сверху", "Снизу", "Слева", "Справа"],
                                style="TB.TCombobox")
        side_box.pack(fill="x", padx=14, pady=(2, 4))
        side_box.bind("<<ComboboxSelected>>", lambda _e: self.redraw())
        self._label(panel, "РАЗМЕР ПУСТОЙ ЗОНЫ (%)")
        tk.Scale(panel, from_=5, to=45, orient="horizontal", variable=self.dead_percent,
                 command=lambda _v: self.redraw(), bg="#111111", fg="#eeeeee",
                 troughcolor="#333333", highlightthickness=0, activebackground="#ffffff"
                 ).pack(fill="x", padx=10, pady=(0, 5))

        self._label(panel, "ОБРЕЗКА Л / П / В / Н (%)")
        crop_row = tk.Frame(panel, bg="#111111")
        crop_row.pack(fill="x", padx=14, pady=(2, 8))
        for label, variable in [("Л", self.crop_left), ("П", self.crop_right),
                                ("В", self.crop_top), ("Н", self.crop_bottom)]:
            cell = tk.Frame(crop_row, bg="#111111")
            cell.pack(side="left", fill="x", expand=True, padx=(0, 4))
            tk.Label(cell, text=label, fg="#999999", bg="#111111",
                     font=("Segoe UI", 8)).pack()
            spin = tk.Spinbox(cell, from_=0, to=40, width=4, textvariable=variable,
                              command=self.redraw, bg="#222222", fg="#ffffff",
                              insertbackground="#ffffff", buttonbackground="#333333", relief="flat")
            spin.pack(fill="x")
            spin.bind("<KeyRelease>", lambda _e: self.redraw())
        self._button(panel, "СБРОСИТЬ", self.reset_crop).pack(fill="x", padx=14, pady=(0, 10))
        tk.Label(panel, text="Преобразование действует в окне ПК. Android на самом телефоне не изменяется.",
                 fg="#777777", bg="#111111", justify="left", wraplength=250,
                 font=("Segoe UI", 8)).pack(fill="x", padx=14, pady=(0, 14))

        viewer_head = tk.Frame(viewer, bg="#111111")
        viewer_head.pack(fill="x", padx=14, pady=12)
        tk.Label(viewer_head, text="ЭКРАН УСТРОЙСТВА", fg="#eeeeee", bg="#111111",
                 font=("Segoe UI", 10, "bold")).pack(side="left")
        tk.Label(viewer_head, text="ADB / USB", fg="#777777", bg="#111111",
                 font=("Segoe UI", 8)).pack(side="right")
        self.canvas = tk.Canvas(viewer, bg="#050505", highlightthickness=0, cursor="crosshair")
        self.canvas.pack(fill="both", expand=True, padx=12, pady=(0, 12))
        self.canvas.bind("<Configure>", lambda _e: self.redraw())
        self.canvas.bind("<ButtonPress-1>", self.on_mouse_down)
        self.canvas.bind("<ButtonRelease-1>", self.on_mouse_up)

    @staticmethod
    def _section(parent: tk.Widget, text: str) -> None:
        tk.Label(parent, text=text, fg="#aaaaaa", bg="#111111",
                 font=("Segoe UI", 8, "bold")).pack(anchor="w", padx=14, pady=(15, 5))

    @staticmethod
    def _label(parent: tk.Widget, text: str) -> None:
        tk.Label(parent, text=text, fg="#888888", bg="#111111",
                 font=("Segoe UI", 8)).pack(anchor="w", padx=14, pady=(4, 0))

    @staticmethod
    def _button(parent: tk.Widget, text: str, command, bright: bool = False) -> tk.Button:
        return tk.Button(parent, text=text, command=command,
                         fg="#080808" if bright else "#eeeeee",
                         bg="#eeeeee" if bright else "#242424",
                         activebackground="#cccccc", activeforeground="#080808",
                         relief="flat", bd=0, padx=8, pady=9,
                         font=("Segoe UI", 8, "bold"), cursor="hand2")

    def _run_adb(self, args: list[str], timeout: float = 8.0) -> subprocess.CompletedProcess:
        if not self.adb:
            raise RuntimeError("ADB не найден")
        return run_process([self.adb, *args], timeout)

    def refresh_devices(self) -> None:
        self.input_blocked = False
        if not self.adb:
            self.status_text.set("ADB не найден")
            messagebox.showerror(APP_TITLE, "ADB не найден. Переустанови программу целиком.")
            return
        try:
            start = self._run_adb(["start-server"], timeout=10)
            if start.returncode != 0:
                raise RuntimeError(start.stderr.decode("utf-8", "replace")[:200])
            result = self._run_adb(["devices", "-l"], timeout=8)
            if result.returncode != 0:
                raise RuntimeError(result.stderr.decode("utf-8", "replace")[:200])
            self.devices.clear()
            options = []
            for line in result.stdout.decode("utf-8", "replace").splitlines()[1:]:
                parts = line.split()
                if len(parts) < 2:
                    continue
                serial, state = parts[0], parts[1]
                if state in ("device", "unauthorized", "offline"):
                    suffix = {"device": "готов", "unauthorized": "разреши USB", "offline": "offline"}[state]
                    label = f"{serial}  ·  {suffix}"
                    self.devices[label] = (serial, state)
                    options.append(label)
            self.device_box["values"] = options
            if options:
                current = self.device_choice.get()
                self.device_choice.set(current if current in options else options[0])
                self.status_text.set(f"Устройств найдено: {len(options)}")
            else:
                self.device_choice.set("")
                self.status_text.set("Телефон не найден • проверь кабель и USB debugging")
        except Exception as exc:
            self.status_text.set("Ошибка ADB")
            messagebox.showerror(APP_TITLE, f"Не удалось получить список устройств:\n{exc}")

    def selected_device(self) -> Optional[tuple[str, str]]:
        return self.devices.get(self.device_choice.get())

    def start_stream(self) -> None:
        selected = self.selected_device()
        if not selected:
            self.refresh_devices()
            return
        serial, state = selected
        if state != "device":
            messagebox.showinfo(APP_TITLE,
                "Телефон ещё не разрешил подключение.\nРазблокируй его, подтверди окно «Разрешить USB debugging», затем нажми «Обновить».")
            return
        self.stop_stream(update_status=False)
        self.input_blocked = False
        self.frames = LatestFrame()
        self.current_image = None
        self.redraw()
        self.stream = ScreenStream(self.adb, serial, self.frames, self.status_queue)
        self.stream.start()
        self.status_text.set(f"Подключение к {serial}…")

    def stop_stream(self, update_status: bool = True) -> None:
        stream, self.stream = self.stream, None
        if stream:
            stream.stop()
            stream.join(timeout=2.0)
        if update_status:
            self.status_text.set("Трансляция остановлена")

    def test_input_access(self) -> None:
        selected = self.selected_device()
        if not selected or selected[1] != "device" or not self.commands:
            self.refresh_devices()
            return
        self.status_text.set("Проверяю разрешение на ввод…")
        self.commands.submit(selected[0], "input", "keyevent", "0", report_success=True)

    def send_key(self, keycode: str) -> None:
        selected = self.selected_device()
        if self.input_blocked:
            self.status_text.set("Android запретил управление • нажми «Проверить управление» после изменения настроек")
            return
        if selected and selected[1] == "device" and self.commands:
            self.commands.submit(selected[0], "input", "keyevent", keycode)

    def send_touch(self, start: tuple[int, int], end: tuple[int, int], duration_ms: int) -> None:
        selected = self.selected_device()
        if self.input_blocked:
            self.status_text.set("Android запретил управление • смотри подсказку")
            return
        if not selected or selected[1] != "device" or not self.commands:
            self.status_text.set("Телефон не авторизован для ADB")
            return
        sx, sy = start
        ex, ey = end
        distance = abs(ex - sx) + abs(ey - sy)
        if distance < 14 and duration_ms < 600:
            self.commands.submit(selected[0], "input", "tap", str(sx), str(sy))
        else:
            if distance < 14:
                ex, ey = sx, sy
                duration_ms = max(700, duration_ms)
            self.commands.submit(selected[0], "input", "swipe", str(sx), str(sy),
                                 str(ex), str(ey), str(max(80, min(1500, duration_ms))))

    def reset_crop(self) -> None:
        for variable in (self.crop_left, self.crop_right, self.crop_top, self.crop_bottom):
            variable.set(0)
        self.redraw()

    @staticmethod
    def safe_percent(variable: tk.Variable) -> int:
        try:
            return max(0, min(40, int(variable.get())))
        except (ValueError, tk.TclError):
            return 0

    def _calculate_transform(self, canvas_w: int, canvas_h: int):
        if self.current_image is None:
            return None
        crop = (self.safe_percent(self.crop_left), self.safe_percent(self.crop_right),
                self.safe_percent(self.crop_top), self.safe_percent(self.crop_bottom))
        return calculate_transform(
            self.current_image.width, self.current_image.height, canvas_w, canvas_h,
            self.mode.get(), self.dead_side.get(), self.dead_percent.get(), crop,
        )

    def redraw(self) -> None:
        if not hasattr(self, "canvas"):
            return
        cw, ch = max(1, self.canvas.winfo_width()), max(1, self.canvas.winfo_height())
        self.canvas.delete("screen")
        if self.current_image is None:
            self.transform = None
            self.canvas.create_text(cw / 2, ch / 2, text="Подключи телефон по USB и нажми СТАРТ",
                                    fill="#777777", font=("Segoe UI", 13), tags="screen")
            return
        transform = self._calculate_transform(cw, ch)
        if not transform:
            return
        sx, sy, sw, sh, dx, dy, dw, dh = transform
        self.transform = transform
        try:
            crop_box = (int(sx), int(sy), int(sx + sw), int(sy + sh))
            image = self.current_image.crop(crop_box)
            image = image.resize((max(1, int(dw)), max(1, int(dh))), Image.Resampling.LANCZOS)
            self.photo = ImageTk.PhotoImage(image)
            self.canvas.create_image(dx, dy, anchor="nw", image=self.photo, tags="screen")
            self.canvas.create_rectangle(1, 1, cw - 1, ch - 1, outline="#303030", tags="screen")
            if self.mode.get() == "Сжатие Dead Zone":
                p = max(5, min(45, int(self.dead_percent.get())))
                self.canvas.create_text(20, ch - 18, anchor="sw",
                    text=f"DEAD ZONE • {self.dead_side.get().upper()} • {p}%",
                    fill="#888888", font=("Segoe UI", 8), tags="screen")
        except Exception as exc:
            self.status_queue.put(f"Ошибка отображения: {exc}")

    def map_point(self, x: float, y: float, clamp: bool = False):
        if self.current_image is None:
            return None
        return map_preview_point(
            self.transform, self.current_image.width, self.current_image.height,
            x, y, clamp,
        )

    def on_mouse_down(self, event) -> None:
        self.press_point = self.map_point(event.x, event.y)
        self.press_time = time.monotonic()
        if self.press_point:
            self.canvas.focus_set()

    def on_mouse_up(self, event) -> None:
        if self.press_point is None:
            return
        start = self.press_point
        end = self.map_point(event.x, event.y, clamp=True)
        self.press_point = None
        if end is None:
            return
        duration = int((time.monotonic() - self.press_time) * 1000)
        self.send_touch(start, end, duration)

    def _poll(self) -> None:
        if self.closing:
            return
        frame = self.frames.take()
        if frame:
            try:
                image = Image.open(io.BytesIO(frame))
                image.load()
                self.current_image = image.convert("RGB")
                self.redraw()
            except Exception as exc:
                self.status_queue.put(f"Некорректный кадр экрана: {exc}")
        try:
            while True:
                item = self.status_queue.get_nowait()
                if isinstance(item, tuple):
                    kind, detail = item
                    if kind == "input_denied":
                        self.input_blocked = True
                        self.status_text.set("ЭКРАН ВИДЕН • УПРАВЛЕНИЕ ЗАПРЕЩЕНО")
                        messagebox.showwarning(
                            "ADB: управление заблокировано",
                            make_input_denied_message(detail),
                        )
                    elif kind == "input_ok":
                        self.input_blocked = False
                        self.status_text.set("ADB INPUT OK • управление разрешено")
                        messagebox.showinfo("TouchBridge", "Тестовое событие принято Android. Управление ADB разрешено.")
                    elif kind == "command_error":
                        self.status_text.set("Ошибка команды ADB")
                        messagebox.showwarning("ADB", detail)
                else:
                    if not self.input_blocked or "кадр/с" not in str(item):
                        self.status_text.set(str(item))
        except queue.Empty:
            pass
        self.root.after(20, self._poll)

    def close(self) -> None:
        self.closing = True
        self.stop_stream(update_status=False)
        if self.commands:
            self.commands.close()
        self.root.destroy()


def main() -> None:
    try:
        if os.name == "nt":
            import ctypes
            try:
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:
                pass
        root = tk.Tk()
        TouchBridgePC(root)
        root.mainloop()
    except Exception as exc:
        try:
            messagebox.showerror(APP_TITLE, str(exc))
        except Exception:
            pass
        raise


if __name__ == "__main__":
    main()
