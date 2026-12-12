from __future__ import annotations

import io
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


def bundled_path(name: str) -> Optional[Path]:
    root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    candidate = root / name
    return candidate if candidate.exists() else None


def find_adb() -> Optional[str]:
    bundled = bundled_path("adb.exe")
    if bundled:
        return str(bundled)
    local = Path(__file__).resolve().parent / "platform-tools" / "adb.exe"
    if local.exists():
        return str(local)
    return shutil.which("adb")


def read_exact(stream, count: int) -> Optional[bytes]:
    parts = bytearray()
    while len(parts) < count:
        block = stream.read(count - len(parts))
        if not block:
            return None
        parts.extend(block)
    return bytes(parts)


def read_png_frame(stream) -> Optional[bytes]:
    signature = read_exact(stream, 8)
    if signature is None:
        return None
    if signature != PNG_SIGNATURE:
        window = bytearray(signature)
        while bytes(window[-8:]) != PNG_SIGNATURE:
            next_byte = stream.read(1)
            if not next_byte:
                return None
            window.extend(next_byte)
        signature = PNG_SIGNATURE

    frame = bytearray(signature)
    while True:
        header = read_exact(stream, 8)
        if header is None:
            return None
        length = struct.unpack(">I", header[:4])[0]
        chunk_type = header[4:8]
        if length > 64 * 1024 * 1024:
            return None
        payload_and_crc = read_exact(stream, length + 4)
        if payload_and_crc is None:
            return None
        frame.extend(header)
        frame.extend(payload_and_crc)
        if chunk_type == b"IEND":
            return bytes(frame)


class ScreenStream(threading.Thread):
    def __init__(self, adb: str, serial: str, output: queue.Queue, status_queue: queue.Queue):
        super().__init__(daemon=True)
        self.adb = adb
        self.serial = serial
        self.output = output
        self.status_queue = status_queue
        self.stop_event = threading.Event()
        self.process: Optional[subprocess.Popen] = None

    def stop(self):
        self.stop_event.set()
        if self.process and self.process.poll() is None:
            try:
                self.process.terminate()
            except OSError:
                pass

    def run(self):
        command = [
            self.adb, "-s", self.serial, "exec-out", "sh", "-c",
            "while true; do screencap -p; sleep 0.12; done",
        ]
        while not self.stop_event.is_set():
            try:
                self.process = subprocess.Popen(
                    command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                    bufsize=0, creationflags=CREATE_NO_WINDOW,
                )
                self.status_queue.put("Трансляция подключена")
                assert self.process.stdout is not None
                while not self.stop_event.is_set():
                    frame = read_png_frame(self.process.stdout)
                    if frame is None:
                        break
                    try:
                        while True:
                            self.output.get_nowait()
                    except queue.Empty:
                        pass
                    self.output.put(frame)
            except Exception as exc:
                self.status_queue.put(f"Поток остановлен: {exc}")
            finally:
                if self.process and self.process.poll() is None:
                    self.process.terminate()
                if self.process:
                    try:
                        self.process.wait(timeout=1)
                    except Exception:
                        self.process.kill()
                self.process = None
            if not self.stop_event.is_set():
                self.status_queue.put("Переподключение к экрану…")
                self.stop_event.wait(1.0)


class TouchBridgePC:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title(APP_TITLE)
        self.root.geometry("1280x820")
        self.root.minsize(900, 600)
        self.root.configure(bg="#080808")

        self.adb = find_adb()
        self.devices: dict[str, str] = {}
        self.stream: Optional[ScreenStream] = None
        self.frame_queue: queue.Queue = queue.Queue(maxsize=1)
        self.status_queue: queue.Queue = queue.Queue()
        self.current_image: Optional[Image.Image] = None
        self.photo: Optional[ImageTk.PhotoImage] = None
        self.transform = None
        self.press_point = None
        self.press_time = 0.0
        self.executor = ThreadPoolExecutor(max_workers=2)

        self.mode = tk.StringVar(value="Сжатие Dead Zone")
        self.dead_side = tk.StringVar(value="Снизу")
        self.dead_percent = tk.IntVar(value=18)
        self.crop_left = tk.IntVar(value=0)
        self.crop_right = tk.IntVar(value=0)
        self.crop_top = tk.IntVar(value=0)
        self.crop_bottom = tk.IntVar(value=0)
        self.device_choice = tk.StringVar(value="")
        self.status_text = tk.StringVar(value="ADB не найден" if not self.adb else "Готово к подключению")

        self._build_ui()
        self.refresh_devices()
        self.root.after(70, self._poll_queues)
        self.root.protocol("WM_DELETE_WINDOW", self.close)

    def _build_ui(self):
        header = tk.Frame(self.root, bg="#080808")
        header.pack(fill="x", padx=22, pady=(18, 12))
        tk.Label(header, text="TOUCHBRIDGE", fg="#ffffff", bg="#080808",
                 font=("Segoe UI", 19, "bold")).pack(side="left")
        tk.Label(header, text="PC CONTROLLER  /  USB", fg="#858585", bg="#080808",
                 font=("Segoe UI", 9)).pack(side="left", padx=(14, 0), pady=(8, 0))
        tk.Label(header, textvariable=self.status_text, fg="#bdbdbd", bg="#080808",
                 font=("Segoe UI", 9)).pack(side="right", pady=(8, 0))

        body = tk.Frame(self.root, bg="#080808")
        body.pack(fill="both", expand=True, padx=22, pady=(0, 20))

        panel = tk.Frame(body, bg="#111111", width=280)
        panel.pack(side="left", fill="y", padx=(0, 14))
        panel.pack_propagate(False)
        viewer = tk.Frame(body, bg="#111111")
        viewer.pack(side="left", fill="both", expand=True)

        self._section(panel, "ПОДКЛЮЧЕНИЕ")
        self.device_box = ttk.Combobox(panel, textvariable=self.device_choice, state="readonly", width=27)
        self.device_box.pack(fill="x", padx=14, pady=(4, 8))
        row = tk.Frame(panel, bg="#111111")
        row.pack(fill="x", padx=14)
        self._button(row, "ОБНОВИТЬ", self.refresh_devices).pack(side="left", fill="x", expand=True)
        self._button(row, "СТАРТ", self.start_stream, bright=True).pack(side="left", fill="x", expand=True, padx=(7, 0))
        self._button(panel, "ОСТАНОВИТЬ ТРАНСЛЯЦИЮ", self.stop_stream).pack(fill="x", padx=14, pady=(8, 5))

        self._section(panel, "УПРАВЛЕНИЕ")
        row2 = tk.Frame(panel, bg="#111111")
        row2.pack(fill="x", padx=14, pady=(4, 6))
        for label, key in [("НАЗАД", "4"), ("HOME", "3"), ("ОКНА", "187")]:
            self._button(row2, label, lambda k=key: self.send_key(k)).pack(side="left", expand=True, fill="x", padx=(0, 4))
        row3 = tk.Frame(panel, bg="#111111")
        row3.pack(fill="x", padx=14, pady=(0, 8))
        self._button(row3, "VOL −", lambda: self.send_key("25")).pack(side="left", expand=True, fill="x", padx=(0, 4))
        self._button(row3, "VOL +", lambda: self.send_key("24")).pack(side="left", expand=True, fill="x")
        tk.Label(panel, text="Нажимай и веди мышью по экрану: клик = tap, движение = swipe.",
                 fg="#888888", bg="#111111", justify="left", wraplength=245,
                 font=("Segoe UI", 9)).pack(fill="x", padx=14, pady=(0, 10))

        self._section(panel, "ЭКРАН И DEAD ZONE")
        self._label(panel, "РЕЖИМ")
        mode_box = ttk.Combobox(panel, textvariable=self.mode, state="readonly",
                                values=["Обычный", "Сжатие Dead Zone", "Обрезка краёв"])
        mode_box.pack(fill="x", padx=14, pady=(2, 8))
        mode_box.bind("<<ComboboxSelected>>", lambda _e: self.redraw())

        self._label(panel, "ГДЕ НЕ РАБОТАЕТ СЕНСОР")
        side_box = ttk.Combobox(panel, textvariable=self.dead_side, state="readonly",
                                values=["Сверху", "Снизу", "Слева", "Справа"])
        side_box.pack(fill="x", padx=14, pady=(2, 4))
        side_box.bind("<<ComboboxSelected>>", lambda _e: self.redraw())
        self._label(panel, "РАЗМЕР ПУСТОЙ ЗОНЫ (%)")
        tk.Scale(panel, from_=5, to=45, orient="horizontal", variable=self.dead_percent,
                 command=lambda _v: self.redraw(), bg="#111111", fg="#eeeeee",
                 troughcolor="#333333", highlightthickness=0, activebackground="#ffffff"
                 ).pack(fill="x", padx=10, pady=(0, 5))

        self._label(panel, "ОБРЕЗКА: Л / П / В / Н (%)")
        crop_row = tk.Frame(panel, bg="#111111")
        crop_row.pack(fill="x", padx=14, pady=(2, 8))
        for label, variable in [("Л", self.crop_left), ("П", self.crop_right),
                                ("В", self.crop_top), ("Н", self.crop_bottom)]:
            cell = tk.Frame(crop_row, bg="#111111")
            cell.pack(side="left", fill="x", expand=True, padx=(0, 4))
            tk.Label(cell, text=label, fg="#999999", bg="#111111", font=("Segoe UI", 8)).pack()
            spin = tk.Spinbox(cell, from_=0, to=40, width=4, textvariable=variable,
                              command=self.redraw, bg="#222222", fg="#ffffff",
                              insertbackground="#ffffff", buttonbackground="#333333", relief="flat")
            spin.pack(fill="x")
            spin.bind("<KeyRelease>", lambda _e: self.redraw())

        self._button(panel, "СБРОСИТЬ ОБРЕЗКУ", self.reset_crop).pack(fill="x", padx=14, pady=(0, 12))
        tk.Label(panel, text="Dead Zone меняет только вид и координаты в окне ПК. Android на самом телефоне не перестраивается.",
                 fg="#777777", bg="#111111", justify="left", wraplength=245,
                 font=("Segoe UI", 8)).pack(fill="x", padx=14, pady=(0, 14))

        viewer_head = tk.Frame(viewer, bg="#111111")
        viewer_head.pack(fill="x", padx=14, pady=12)
        tk.Label(viewer_head, text="ЭКРАН УСТРОЙСТВА", fg="#eeeeee", bg="#111111",
                 font=("Segoe UI", 10, "bold")).pack(side="left")
        tk.Label(viewer_head, text="USB DEBUGGING REQUIRED", fg="#777777", bg="#111111",
                 font=("Segoe UI", 8)).pack(side="right")
        self.canvas = tk.Canvas(viewer, bg="#050505", highlightthickness=0, cursor="crosshair")
        self.canvas.pack(fill="both", expand=True, padx=12, pady=(0, 12))
        self.canvas.bind("<Configure>", lambda _e: self.redraw())
        self.canvas.bind("<ButtonPress-1>", self.on_mouse_down)
        self.canvas.bind("<ButtonRelease-1>", self.on_mouse_up)

    @staticmethod
    def _section(parent, title):
        tk.Label(parent, text=title, fg="#aaaaaa", bg="#111111",
                 font=("Segoe UI", 8, "bold")).pack(anchor="w", padx=14, pady=(15, 5))

    @staticmethod
    def _label(parent, text):
        tk.Label(parent, text=text, fg="#888888", bg="#111111",
                 font=("Segoe UI", 8)).pack(anchor="w", padx=14, pady=(4, 0))

    @staticmethod
    def _button(parent, text, command, bright=False):
        return tk.Button(parent, text=text, command=command, fg="#080808" if bright else "#eeeeee",
                         bg="#eeeeee" if bright else "#242424", activebackground="#cccccc",
                         activeforeground="#080808", relief="flat", bd=0, padx=9, pady=9,
                         font=("Segoe UI", 8, "bold"), cursor="hand2")

    def _run_adb(self, args, timeout=6):
        if not self.adb:
            raise RuntimeError("ADB не найден")
        return subprocess.run([self.adb, *args], capture_output=True, timeout=timeout,
                              creationflags=CREATE_NO_WINDOW, check=False)

    def refresh_devices(self):
        if not self.adb:
            self.status_text.set("ADB не найден — установи platform-tools")
            return
        try:
            result = self._run_adb(["devices", "-l"])
            lines = result.stdout.decode("utf-8", "replace").splitlines()[1:]
            self.devices.clear()
            options = []
            for line in lines:
                parts = line.split()
                if len(parts) >= 2:
                    serial, state = parts[0], parts[1]
                    if state == "device":
                        label = f"{serial}  ·  подключён"
                        self.devices[label] = serial
                        options.append(label)
                    elif state == "unauthorized":
                        label = f"{serial}  ·  разреши USB"
                        self.devices[label] = serial
                        options.append(label)
            self.device_box["values"] = options
            if options and self.device_choice.get() not in options:
                self.device_choice.set(options[0])
            if not options:
                self.device_choice.set("")
                self.status_text.set("Телефон не найден — проверь USB и отладку")
            else:
                self.status_text.set(f"Устройств: {len(options)}")
        except Exception as exc:
            self.status_text.set(f"ADB: {exc}")

    def selected_serial(self) -> Optional[str]:
        return self.devices.get(self.device_choice.get())

    def start_stream(self):
        serial = self.selected_serial()
        if not serial:
            self.refresh_devices()
            messagebox.showinfo(APP_TITLE, "Подключи телефон по USB, включи USB debugging и подтверди запрос на экране телефона.")
            return
        self.stop_stream()
        self.stream = ScreenStream(self.adb, serial, self.frame_queue, self.status_queue)
        self.stream.start()
        self.status_text.set(f"Подключение: {serial}")

    def stop_stream(self):
        if self.stream:
            self.stream.stop()
            self.stream = None
        self.status_text.set("Трансляция остановлена")

    def send_adb(self, *args):
        serial = self.selected_serial()
        if not serial:
            return

        def task():
            try:
                result = self._run_adb(["-s", serial, "shell", *args], timeout=4)
                if result.returncode != 0:
                    self.status_queue.put(result.stderr.decode("utf-8", "replace")[:150])
            except Exception as exc:
                self.status_queue.put(f"Команда не выполнена: {exc}")
        self.executor.submit(task)

    def send_key(self, keycode: str):
        self.send_adb("input", "keyevent", keycode)

    def reset_crop(self):
        self.crop_left.set(0)
        self.crop_right.set(0)
        self.crop_top.set(0)
        self.crop_bottom.set(0)
        self.redraw()

    def _poll_queues(self):
        try:
            while True:
                frame = self.frame_queue.get_nowait()
                try:
                    self.current_image = Image.open(io.BytesIO(frame)).convert("RGB")
                    self.redraw()
                except Exception:
                    pass
        except queue.Empty:
            pass
        try:
            while True:
                self.status_text.set(self.status_queue.get_nowait())
        except queue.Empty:
            pass
        self.root.after(70, self._poll_queues)

    @staticmethod
    def _safe_percent(variable) -> int:
        try:
            return max(0, min(40, int(variable.get())))
        except (ValueError, tk.TclError):
            return 0

    def redraw(self):
        if not hasattr(self, "canvas"):
            return
        cw = max(1, self.canvas.winfo_width())
        ch = max(1, self.canvas.winfo_height())
        self.canvas.delete("all")
        if self.current_image is None:
            self.canvas.create_text(cw / 2, ch / 2, text="Подключи Android по USB и нажми СТАРТ",
                                    fill="#777777", font=("Segoe UI", 13))
            self.transform = None
            return

        source = self.current_image
        sw, sh = source.size
        background = Image.new("RGB", (cw, ch), (5, 5, 5))
        mode = self.mode.get()
        src_x, src_y, src_w, src_h = 0, 0, sw, sh

        if mode == "Сжатие Dead Zone":
            percent = max(5, min(45, int(self.dead_percent.get()))) / 100.0
            gap_w, gap_h = int(cw * percent), int(ch * percent)
            side = self.dead_side.get()
            if side == "Сверху":
                dx, dy, dw, dh = 0, gap_h, cw, ch - gap_h
            elif side == "Снизу":
                dx, dy, dw, dh = 0, 0, cw, ch - gap_h
            elif side == "Слева":
                dx, dy, dw, dh = gap_w, 0, cw - gap_w, ch
            else:
                dx, dy, dw, dh = 0, 0, cw - gap_w, ch
            background = Image.new("RGB", (cw, ch), (24, 24, 24))
            scaled = source.resize((max(1, dw), max(1, dh)), Image.Resampling.LANCZOS)
            background.paste(scaled, (dx, dy))
        elif mode == "Обрезка краёв":
            left = self._safe_percent(self.crop_left)
            right = self._safe_percent(self.crop_right)
            top = self._safe_percent(self.crop_top)
            bottom = self._safe_percent(self.crop_bottom)
            if left + right > 80:
                right = 80 - left
            if top + bottom > 80:
                bottom = 80 - top
            src_x = int(sw * left / 100)
            src_y = int(sh * top / 100)
            src_w = max(1, int(sw * (100 - left - right) / 100))
            src_h = max(1, int(sh * (100 - top - bottom) / 100))
            cropped = source.crop((src_x, src_y, src_x + src_w, src_y + src_h))
            scale = min(cw / cropped.width, ch / cropped.height)
            dw, dh = max(1, int(cropped.width * scale)), max(1, int(cropped.height * scale))
            dx, dy = (cw - dw) // 2, (ch - dh) // 2
            background.paste(cropped.resize((dw, dh), Image.Resampling.LANCZOS), (dx, dy))
        else:
            scale = min(cw / sw, ch / sh)
            dw, dh = max(1, int(sw * scale)), max(1, int(sh * scale))
            dx, dy = (cw - dw) // 2, (ch - dh) // 2
            background.paste(source.resize((dw, dh), Image.Resampling.LANCZOS), (dx, dy))

        self.transform = (src_x, src_y, src_w, src_h, dx, dy, dw, dh)
        self.photo = ImageTk.PhotoImage(background)
        self.canvas.create_image(0, 0, anchor="nw", image=self.photo)
        self.canvas.create_rectangle(1, 1, cw - 1, ch - 1, outline="#303030")

    def map_point(self, x: float, y: float):
        if not self.transform or not self.current_image:
            return None
        sx, sy, sw, sh, dx, dy, dw, dh = self.transform
        if dw <= 0 or dh <= 0 or x < dx or y < dy or x > dx + dw or y > dy + dh:
            return None
        px = sx + ((x - dx) / dw) * sw
        py = sy + ((y - dy) / dh) * sh
        width, height = self.current_image.size
        return (max(0, min(width - 1, int(px))), max(0, min(height - 1, int(py))))

    def on_mouse_down(self, event):
        self.press_point = self.map_point(event.x, event.y)
        self.press_time = time.monotonic()

    def on_mouse_up(self, event):
        if not self.press_point:
            return
        start = self.press_point
        end = self.map_point(event.x, event.y)
        self.press_point = None
        if not end:
            return
        distance = abs(end[0] - start[0]) + abs(end[1] - start[1])
        if distance < 12:
            self.send_adb("input", "tap", str(start[0]), str(start[1]))
        else:
            duration = int(max(80, min(900, (time.monotonic() - self.press_time) * 1000)))
            self.send_adb("input", "swipe", str(start[0]), str(start[1]),
                          str(end[0]), str(end[1]), str(duration))

    def close(self):
        self.stop_stream()
        self.executor.shutdown(wait=False, cancel_futures=True)
        self.root.destroy()


def main():
    root = tk.Tk()
    try:
        ttk.Style().theme_use("clam")
    except tk.TclError:
        pass
    TouchBridgePC(root)
    root.mainloop()


if __name__ == "__main__":
    main()
