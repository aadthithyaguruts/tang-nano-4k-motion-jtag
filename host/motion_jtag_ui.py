#!/usr/bin/env python3
import io
import wave
import os
import shutil
import sys
import time
import threading
import subprocess
import numpy as np
import cv2
import tkinter as tk
from tkinter import ttk, messagebox
from PIL import Image, ImageTk

sys.path.append(os.path.dirname(os.path.abspath(__file__)))
from gowin_jtag_burst import GowinJTAGBurstBridge


def _build_alarm_wav_bytes(sample_rate=22050, duration_s=0.45):
    t = np.linspace(0, duration_s, int(sample_rate * duration_s), endpoint=False)
    freq = np.where((t * 10).astype(int) % 2 == 0, 980.0, 740.0)
    pcm = (np.sin(2 * np.pi * freq * t) * 28000).astype(np.int16).tobytes()
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm)
    return buf.getvalue()


def _ensure_alarm_wav(path="/tmp/motion_alarm.wav", sample_rate=22050, duration_s=0.6):
    t = np.linspace(0, duration_s, int(sample_rate * duration_s), endpoint=False)
    freq = np.where((t * 10).astype(int) % 2 == 0, 980.0, 740.0)
    pcm = (np.sin(2 * np.pi * freq * t) * 32000).astype(np.int16).tobytes()
    with wave.open(path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm)
    return path


def play_alarm_sound():
    print("[ALARM] play_alarm_sound() invoked", flush=True)

    def _beep():
        wav_path = _ensure_alarm_wav()
        env = os.environ.copy()
        env.setdefault("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")

        pw_bin = shutil.which("pw-play", path=env.get("PATH", "") + ":/usr/bin:/usr/local/bin")
        aplay_bin = shutil.which("aplay", path=env.get("PATH", "") + ":/usr/bin:/usr/local/bin")
        cmds = []
        if pw_bin:
            cmds.append([pw_bin, wav_path])
        if aplay_bin:
            cmds.append([aplay_bin, "-q", wav_path])

        if not cmds:
            print("[WARN] Neither pw-play nor aplay found in PATH", flush=True)
            return

        for cmd in cmds:
            try:
                res = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=4, check=False)
                print(f"[ALARM] Ran {cmd[0]} -> rc={res.returncode} err={res.stderr.strip()}", flush=True)
                if res.returncode == 0:
                    return
            except Exception as exc:
                print(f"[WARN] Alarm audio ({cmd[0]}) exception: {exc}", flush=True)

    threading.Thread(target=_beep, daemon=True).start()


def send_desktop_alert(area_px, proc_list):
    try:
        proc = subprocess.Popen(
            [
                "notify-send",
                "-u",
                "critical",
                "-h",
                "int:transient:1",
                "Tang Nano 4K Hardware Motion Alert",
                f"Motion detected against primary background ({area_px} eroded px)",
            ]
        )
        proc_list.append(proc)
    except Exception:
        pass


class MotionDetectorApp:
    def __init__(self, root):
        self.root = root
        self.root.title("Tang Nano 4K - BSRAM Snapshot Motion Detector")
        self.root.configure(bg="#14181e")

        self.jtag = GowinJTAGBurstBridge()
        self.running = False
        self.cap = None
        self.capture_ref_next = False
        self.primary_locked = False
        self.primary_thumb = None
        self.last_alert_time = 0.0
        self._alert_procs = []

        self._build_ui()
        self._connect_jtag()

    def _build_ui(self):
        top = ttk.Frame(self.root, padding=8)
        top.pack(fill="x")

        ttk.Button(top, text="1. Start Live Preview", command=self.start).pack(side="left", padx=4)
        self.btn_snap = ttk.Button(
            top, text="2. Capture Primary Bg", command=self.capture_primary, state="disabled"
        )
        self.btn_snap.pack(side="left", padx=4)
        ttk.Button(top, text="Stop", command=self.stop).pack(side="left", padx=4)

        ttk.Label(top, text="Cam:").pack(side="left", padx=(6, 2))
        self.cam_src_var = tk.StringVar(value="/dev/video4")
        ttk.Entry(top, textvariable=self.cam_src_var, width=12).pack(side="left", padx=2)

        self.mirror_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(top, text="Flip", variable=self.mirror_var).pack(side="left", padx=4)

        self.jtag_lbl = ttk.Label(top, text="USB-JTAG: Disconnected", font=("Monospace", 9, "bold"))
        self.jtag_lbl.pack(side="right", padx=8)

        ctrl = ttk.Frame(self.root, padding=(8, 2))
        ctrl.pack(fill="x")
        ttk.Label(ctrl, text="Pixel Diff Threshold:").pack(side="left")
        self.diff_var = tk.IntVar(value=28)
        ttk.Scale(ctrl, from_=8, to=90, variable=self.diff_var, orient="horizontal", length=150).pack(
            side="left", padx=6
        )

        ttk.Label(ctrl, text="Alarm Area (px):").pack(side="left", padx=(12, 0))
        self.area_var = tk.IntVar(value=35)
        ttk.Scale(ctrl, from_=10, to=300, variable=self.area_var, orient="horizontal", length=150).pack(
            side="left", padx=6
        )

        self.banner = tk.Label(
            self.root,
            text="DISARMED - CLICK '1. START LIVE PREVIEW'",
            bg="#2b313c",
            fg="#e5e9f0",
            font=("Sans", 11, "bold"),
            pady=6,
        )
        self.banner.pack(fill="x", padx=8, pady=4)

        self.canvas_lbl = tk.Label(self.root, bg="#0d1015", width=640, height=480)
        self.canvas_lbl.pack(padx=8, pady=4)

        self.stats_var = tk.StringVar(value="Idle")
        ttk.Label(self.root, textvariable=self.stats_var, font=("Monospace", 9)).pack(
            fill="x", padx=8, pady=(2, 8)
        )

    def _connect_jtag(self):
        try:
            self.jtag.open()
            self.jtag_lbl.config(text="USB-JTAG: Connected (IR 0x42)")
        except Exception as exc:
            self.jtag_lbl.config(text="USB-JTAG: Error")
            messagebox.showerror("USB-JTAG Connection Error", str(exc))

    def _open_camera(self, raw_src):
        if raw_src.isdigit():
            cap = cv2.VideoCapture(int(raw_src), cv2.CAP_V4L2)
        elif raw_src.startswith("/dev/video") and raw_src[10:].isdigit():
            cap = cv2.VideoCapture(int(raw_src[10:]), cv2.CAP_V4L2)
        else:
            cap = cv2.VideoCapture(raw_src)
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
        return cap

    def start(self):
        if self.running:
            return
        raw_src = self.cam_src_var.get().strip()
        self.cap = self._open_camera(raw_src)
        if not self.cap.isOpened():
            self.cap.release()
            self.cap = None
            messagebox.showerror("Camera Error", f"Cannot open camera source: {raw_src}")
            return
        self.running = True
        self.primary_locked = False
        self.primary_thumb = None
        self.capture_ref_next = False
        self.btn_snap.config(state="normal")
        self.banner.config(
            text="LIVE PREVIEW - FRAME IDLE SCENE & CLICK '2. CAPTURE PRIMARY BG'",
            bg="#005f73",
            fg="white",
        )
        self._loop()

    def capture_primary(self):
        if not self.running:
            return
        self.capture_ref_next = True
        self.banner.config(text="CAPTURING PRIMARY REFERENCE SNAPSHOT TO BSRAM...", bg="#ca6702", fg="white")

    def stop(self):
        self.running = False
        self.primary_locked = False
        self.btn_snap.config(state="disabled")
        if self.cap is not None:
            self.cap.release()
            self.cap = None
        for proc in self._alert_procs:
            if proc.poll() is None:
                proc.terminate()
        self._alert_procs.clear()
        subprocess.run(["pkill", "-f", "notify-send.*Tang Nano 4K Hardware Motion Alert"], check=False)
        self.banner.config(text="DISARMED - CLICK '1. START LIVE PREVIEW'", bg="#2b313c", fg="#e5e9f0")
        self.stats_var.set("Stopped")

    def _pack_frame_words(self, gray_64x48, diff_t, area_t, capture_ref):
        flat = gray_64x48.flatten().tolist()
        start_word = (
            0xC3
            | (0 << 8)
            | ((diff_t & 0xFF) << 10)
            | ((area_t & 0xFFF) << 18)
            | ((1 if capture_ref else 0) << 30)
        )
        words = [start_word]
        for i in range(0, 3072, 6):
            p0, p1, p2, p3, p4, p5 = flat[i : i + 6]
            pix48 = p0 | (p1 << 8) | (p2 << 16) | (p3 << 24) | (p4 << 32) | (p5 << 40)
            words.append(0xC3 | (1 << 8) | (pix48 << 10))
        return words

    def _loop(self):
        if not self.running or self.cap is None:
            return

        t0 = time.perf_counter()
        ok, frame = self.cap.read()
        if ok:
            if self.mirror_var.get():
                frame = cv2.flip(frame, 1)
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            small = cv2.resize(gray, (64, 48), interpolation=cv2.INTER_AREA)

            if self.capture_ref_next or self.primary_locked:
                do_capture = self.capture_ref_next
                if do_capture:
                    self.capture_ref_next = False
                diff_t = int(self.diff_var.get())
                area_t = int(self.area_var.get())
                words = self._pack_frame_words(small, diff_t, area_t, do_capture)
                try:
                    self.jtag.burst_write_u64(words)
                    self.jtag.exchange_u64(0xC3 | (2 << 8))
                    resp = self.jtag.exchange_u64(0xC3 | (3 << 8))
                    for _sh in range(16):
                        if ((resp >> _sh) & 0xFF) == 0x3C:
                            resp = resp >> _sh
                            break
                    dt_ms = (time.perf_counter() - t0) * 1000.0

                    if (resp & 0xFF) == 0x3C:
                        alarm = bool((resp >> 8) & 1)
                        ref_ready = bool((resp >> 9) & 1)
                        m_cnt = (resp >> 10) & 0xFFF
                        xmin = (resp >> 22) & 0x3F
                        xmax = (resp >> 28) & 0x3F
                        ymin = (resp >> 34) & 0x3F
                        ymax = (resp >> 40) & 0x3F
                        hw_frame = (resp >> 46) & 0xFF

                        if do_capture:
                            self.primary_locked = True
                            thumb = cv2.resize(frame, (128, 96), interpolation=cv2.INTER_AREA)
                            cv2.putText(
                                thumb, "PRIMARY BG", (6, 16), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (0, 255, 180), 1
                            )
                            self.primary_thumb = thumb

                        if self.primary_locked and ref_ready:
                            if alarm:
                                self.banner.config(
                                    text=f"ALARM: MOTION DETECTED ({m_cnt} px)", bg="#ae2012", fg="white"
                                )
                                x0, y0 = int(xmin * 10), int(ymin * 10)
                                x1, y1 = int((xmax + 1) * 10), int((ymax + 1) * 10)
                                cv2.rectangle(frame, (x0, y0), (x1, y1), (0, 0, 255), 3)
                                now = time.time()
                                if self.running and (now - self.last_alert_time > 120.0):
                                    self.last_alert_time = now
                                    play_alarm_sound()
                                    send_desktop_alert(m_cnt, self._alert_procs)
                            else:
                                self.banner.config(
                                    text="PRIMARY BG LOCKED - MONITORING CLEAR", bg="#2b9348", fg="white"
                                )

                        self.stats_var.set(
                            f"HW_Frame={hw_frame:3d} | RefReady={int(ref_ready)} | "
                            f"Eroded_Px={m_cnt:4d}/{area_t} | BBox=({xmin},{ymin})-({xmax},{ymax}) | {dt_ms:.1f} ms"
                        )
                    else:
                        self.stats_var.set(f"Waiting for FPGA 0x3C header (rx=0x{resp:016X})")
                except Exception as exc:
                    self.stats_var.set(f"JTAG Error: {exc}")
            else:
                self.stats_var.set("Preview active - click '2. Capture Primary Bg' to lock idle background")

            if self.primary_thumb is not None:
                frame[8:104, 504:632] = self.primary_thumb
                cv2.rectangle(frame, (504, 8), (632, 104), (0, 255, 180), 1)

            rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            img = ImageTk.PhotoImage(Image.fromarray(rgb))
            self.canvas_lbl.imgtk = img
            self.canvas_lbl.configure(image=img)

        self.root.after(15, self._loop)

    def on_close(self):
        self.stop()
        self.jtag.close()
        self.root.destroy()


if __name__ == "__main__":
    root = tk.Tk()
    app = MotionDetectorApp(root)
    root.protocol("WM_DELETE_WINDOW", app.on_close)
    root.mainloop()
