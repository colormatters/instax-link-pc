"""
Instax Link PC - desktop printing app for Fujifilm Instax Mini/Square/Wide Link.

Run:  python instax_app.py [optional_image_path]
"""

import asyncio
import os
import queue
import sys
import threading
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

from PIL import Image, ImageEnhance, ImageOps, ImageTk

from instax_printer import InstaxPrinter, encode_jpeg

try:  # optional HEIC/HEIF support (iPhone photos)
    from pillow_heif import register_heif_opener
    register_heif_opener()
except ImportError:
    pass

APP_VERSION = "1.0.0"
PREVIEW_SCALE = 0.5
MAX_SOURCE_EDGE = 3000
LED_RAINBOW = [(0, 0, 255), (0, 128, 255), (0, 255, 255), (0, 255, 0),
               (255, 255, 0), (255, 0, 0), (255, 0, 128)]  # BGR


def resource_path(rel):
    """Locate bundled files both when run from source and when frozen."""
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, rel)


class AsyncWorker:
    """Runs an asyncio loop in a background thread; results come back to
    Tk through a queue polled on the main thread."""

    def __init__(self, root):
        self.root = root
        self.loop = asyncio.new_event_loop()
        self.q = queue.Queue()
        threading.Thread(target=self.loop.run_forever, daemon=True).start()
        self._poll()

    def submit(self, coro, on_ok=None, on_err=None):
        fut = asyncio.run_coroutine_threadsafe(coro, self.loop)

        def done(f):
            try:
                res = f.result()
                self.q.put((on_ok, res))
            except Exception as e:  # noqa: BLE001
                self.q.put((on_err, e))
        fut.add_done_callback(done)

    def call_soon(self, fn, *args):
        self.q.put((fn, args))

    def _poll(self):
        try:
            while True:
                fn, arg = self.q.get_nowait()
                if fn:
                    fn(*arg) if isinstance(arg, tuple) else fn(arg)
        except queue.Empty:
            pass
        self.root.after(40, self._poll)


class App:
    def __init__(self, root, initial=None):
        self.root = root
        root.title(f"Instax Link PC {APP_VERSION}")
        root.minsize(760, 560)
        try:
            self._icon = tk.PhotoImage(file=resource_path(os.path.join("assets", "icon.png")))
            root.iconphoto(True, self._icon)
        except tk.TclError:
            pass
        self.worker = AsyncWorker(root)
        self.printer = InstaxPrinter(log=lambda m: self.worker.call_soon(self.status, m))
        self.printer.on_disconnect = lambda: self.worker.call_soon(self._disconnected)
        self.devices = []
        self.source = None
        self.pan = [0.0, 0.0]
        self._drag = None
        self._tkimg = None
        self.busy = False

        self._build_ui()
        self._set_connected(False)
        self.status("Turn on the printer, then click Scan.")
        if initial:
            self.load_image(initial)

    # ------------------------------------------------------------------ UI
    def _build_ui(self):
        main = ttk.Frame(self.root, padding=10)
        main.pack(fill="both", expand=True)
        main.columnconfigure(0, weight=1)
        main.rowconfigure(0, weight=1)

        # preview
        left = ttk.Frame(main)
        left.grid(row=0, column=0, sticky="nsew")
        self.canvas = tk.Canvas(left, width=420, height=520, bg="#2b2b2b",
                                highlightthickness=0, cursor="fleur")
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<ButtonPress-1>", self._drag_start)
        self.canvas.bind("<B1-Motion>", self._drag_move)
        self.canvas.bind("<MouseWheel>", self._wheel)
        self.canvas.bind("<Button-4>", lambda e: self._zoom_step(1.05))
        self.canvas.bind("<Button-5>", lambda e: self._zoom_step(1 / 1.05))
        self.canvas.bind("<Configure>", lambda e: self.refresh())
        ttk.Label(left, text="Drag to reposition • scroll to zoom",
                  foreground="#777").pack(pady=(4, 0))

        # controls
        side = ttk.Frame(main, padding=(12, 0, 0, 0))
        side.grid(row=0, column=1, sticky="ns")

        pf = ttk.LabelFrame(side, text="Printer", padding=8)
        pf.pack(fill="x")
        self.dev_var = tk.StringVar()
        self.dev_combo = ttk.Combobox(pf, textvariable=self.dev_var, state="readonly", width=28)
        self.dev_combo.pack(fill="x")
        row = ttk.Frame(pf)
        row.pack(fill="x", pady=(6, 0))
        self.scan_btn = ttk.Button(row, text="Scan", command=self.scan)
        self.scan_btn.pack(side="left")
        self.conn_btn = ttk.Button(row, text="Connect", command=self.toggle_connect)
        self.conn_btn.pack(side="left", padx=4)
        self.refresh_btn = ttk.Button(row, text="Refresh", command=self.refresh_info)
        self.refresh_btn.pack(side="left")
        self.info_var = tk.StringVar(value="Not connected")
        ttk.Label(pf, textvariable=self.info_var, justify="left").pack(anchor="w", pady=(6, 0))

        imf = ttk.LabelFrame(side, text="Image", padding=8)
        imf.pack(fill="x", pady=8)
        row = ttk.Frame(imf)
        row.pack(fill="x")
        ttk.Button(row, text="Open…", command=self.open_dialog).pack(side="left")
        ttk.Button(row, text="Rotate ⟳", command=self.rotate).pack(side="left", padx=4)
        ttk.Button(row, text="Reset", command=self.reset_adjust).pack(side="left")

        self.mode = tk.StringVar(value="fill")
        row = ttk.Frame(imf)
        row.pack(fill="x", pady=(6, 0))
        ttk.Radiobutton(row, text="Fill (crop)", variable=self.mode, value="fill",
                        command=self._mode_changed).pack(side="left")
        ttk.Radiobutton(row, text="Fit (border)", variable=self.mode, value="fit",
                        command=self._mode_changed).pack(side="left", padx=6)

        self.vars = {}
        for key, label, lo, hi, default in [
            ("zoom", "Zoom", 1.0, 4.0, 1.0),
            ("brightness", "Brightness", 0.5, 1.5, 1.0),
            ("contrast", "Contrast", 0.5, 1.5, 1.0),
            ("saturation", "Saturation", 0.0, 2.0, 1.0),
            ("sharpness", "Sharpness", 0.0, 3.0, 1.0),
        ]:
            ttk.Label(imf, text=label).pack(anchor="w", pady=(6, 0))
            v = tk.DoubleVar(value=default)
            ttk.Scale(imf, from_=lo, to=hi, variable=v,
                      command=lambda _=None: self.refresh()).pack(fill="x")
            self.vars[key] = (v, default)

        self.bw = tk.BooleanVar(value=False)
        self.autocontrast = tk.BooleanVar(value=False)
        ttk.Checkbutton(imf, text="Black & white", variable=self.bw,
                        command=self.refresh).pack(anchor="w", pady=(6, 0))
        ttk.Checkbutton(imf, text="Auto contrast", variable=self.autocontrast,
                        command=self.refresh).pack(anchor="w")

        prf = ttk.LabelFrame(side, text="Print", padding=8)
        prf.pack(fill="x")
        self.test_mode = tk.BooleanVar(value=False)
        self.led = tk.BooleanVar(value=True)
        ttk.Checkbutton(prf, text="Test mode (upload only, no film used)",
                        variable=self.test_mode).pack(anchor="w")
        ttk.Checkbutton(prf, text="Rainbow LED while printing",
                        variable=self.led).pack(anchor="w")
        self.progress = ttk.Progressbar(prf, maximum=100)
        self.progress.pack(fill="x", pady=6)
        row = ttk.Frame(prf)
        row.pack(fill="x")
        self.print_btn = ttk.Button(row, text="Print", command=self.do_print)
        self.print_btn.pack(side="left", fill="x", expand=True)
        ttk.Button(row, text="Save JPEG…", command=self.save_jpeg).pack(side="left", padx=(4, 0))

        self.status_var = tk.StringVar()
        ttk.Label(self.root, textvariable=self.status_var, relief="sunken",
                  anchor="w", padding=(6, 2)).pack(fill="x", side="bottom")

    def status(self, msg):
        self.status_var.set(msg)

    # ------------------------------------------------------- image handling
    def open_dialog(self):
        path = filedialog.askopenfilename(filetypes=[
            ("Images", "*.jpg *.jpeg *.png *.tif *.tiff *.bmp *.webp *.heic *.heif"),
            ("All files", "*.*")])
        if path:
            self.load_image(path)

    def load_image(self, path):
        try:
            img = Image.open(path)
            img = ImageOps.exif_transpose(img)
            if img.mode in ("RGBA", "LA", "P"):
                img = img.convert("RGBA")
                bg = Image.new("RGB", img.size, "white")
                bg.paste(img, mask=img.split()[-1])
                img = bg
            img = img.convert("RGB")
            img.thumbnail((MAX_SOURCE_EDGE, MAX_SOURCE_EDGE), Image.LANCZOS)
        except Exception as e:  # noqa: BLE001
            messagebox.showerror("Open image", f"Could not open image:\n{e}")
            return
        self.source = img
        tw, th = self.printer.image_size
        # auto-rotate to match the print orientation
        if (img.width > img.height) != (tw > th) and tw != th:
            self.source = img.rotate(90, expand=True)
        self.pan = [0.0, 0.0]
        self.vars["zoom"][0].set(1.0)
        self.status(f"Loaded {path}")
        self.refresh()

    def rotate(self):
        if self.source:
            self.source = self.source.rotate(-90, expand=True)
            self.pan = [0.0, 0.0]
            self.refresh()

    def reset_adjust(self):
        for v, d in self.vars.values():
            v.set(d)
        self.bw.set(False)
        self.autocontrast.set(False)
        self.pan = [0.0, 0.0]
        self.refresh()

    def _mode_changed(self):
        self.pan = [0.0, 0.0]
        self.refresh()

    def render(self, size):
        """Compose the final print image at `size` (w, h)."""
        W, H = size
        src = self.source
        zoom = self.vars["zoom"][0].get()
        base = max(W / src.width, H / src.height) if self.mode.get() == "fill" \
            else min(W / src.width, H / src.height)
        s = base * zoom
        sw, sh = max(1, round(src.width * s)), max(1, round(src.height * s))
        scale_ref = W / self.printer.image_size[0]
        x = (W - sw) / 2 + self.pan[0] * scale_ref
        y = (H - sh) / 2 + self.pan[1] * scale_ref
        if self.mode.get() == "fill" or sw > W:
            x = min(0, max(W - sw, x)) if sw >= W else (W - sw) / 2
        if self.mode.get() == "fill" or sh > H:
            y = min(0, max(H - sh, y)) if sh >= H else (H - sh) / 2
        # crop source region first, then resize (fast on big images)
        left, top = -x / s, -y / s
        box = (max(0, left), max(0, top),
               min(src.width, left + W / s), min(src.height, top + H / s))
        region = src.crop(tuple(round(v) for v in box))
        rw = max(1, round((box[2] - box[0]) * s))
        rh = max(1, round((box[3] - box[1]) * s))
        region = region.resize((rw, rh), Image.LANCZOS)
        out = Image.new("RGB", (W, H), "white")
        out.paste(region, (round(x + box[0] * s), round(y + box[1] * s)))

        if self.autocontrast.get():
            out = ImageOps.autocontrast(out, cutoff=1)
        for key, enh in (("brightness", ImageEnhance.Brightness),
                         ("contrast", ImageEnhance.Contrast),
                         ("saturation", ImageEnhance.Color),
                         ("sharpness", ImageEnhance.Sharpness)):
            val = self.vars[key][0].get()
            if abs(val - 1.0) > 0.01:
                out = enh(out).enhance(val)
        if self.bw.get():
            out = ImageOps.grayscale(out).convert("RGB")
        return out

    def refresh(self):
        c = self.canvas
        c.delete("all")
        cw, ch = c.winfo_width(), c.winfo_height()
        tw, th = self.printer.image_size
        pw, ph = int(tw * PREVIEW_SCALE), int(th * PREVIEW_SCALE)
        fit = min((cw - 40) / pw, (ch - 60) / ph, 1.0) if cw > 50 else 1.0
        pw, ph = max(1, int(pw * fit)), max(1, int(ph * fit))
        cx, cy = cw // 2, ch // 2
        # instax-style frame (thicker bottom margin)
        m = max(6, pw // 18)
        c.create_rectangle(cx - pw // 2 - m, cy - ph // 2 - m,
                           cx + pw // 2 + m, cy + ph // 2 + m * 3,
                           fill="#f4f2ee", outline="")
        if not self.source:
            c.create_text(cx, cy, text="Open an image", fill="#999")
            return
        img = self.render((pw, ph))
        self._tkimg = ImageTk.PhotoImage(img)
        c.create_image(cx, cy, image=self._tkimg)
        self._preview_w = pw

    def _drag_start(self, e):
        self._drag = (e.x, e.y)

    def _drag_move(self, e):
        if not self._drag or not self.source:
            return
        dx, dy = e.x - self._drag[0], e.y - self._drag[1]
        self._drag = (e.x, e.y)
        k = self.printer.image_size[0] / getattr(self, "_preview_w", 300)
        self.pan[0] += dx * k
        self.pan[1] += dy * k
        # clamp so pan can't run away beyond the image edges
        lim = self.printer.image_size[0] * 4
        self.pan = [max(-lim, min(lim, p)) for p in self.pan]
        self.refresh()

    def _wheel(self, e):
        self._zoom_step(1.05 if e.delta > 0 else 1 / 1.05)

    def _zoom_step(self, f):
        v = self.vars["zoom"][0]
        v.set(max(1.0, min(4.0, v.get() * f)))
        self.refresh()

    def save_jpeg(self):
        if not self.source:
            return
        path = filedialog.asksaveasfilename(defaultextension=".jpg",
                                            filetypes=[("JPEG", "*.jpg")])
        if path:
            with open(path, "wb") as f:
                f.write(encode_jpeg(self.render(self.printer.image_size)))
            self.status(f"Saved {path}")

    # ------------------------------------------------------------- printer
    def _set_connected(self, on):
        self.conn_btn.config(text="Disconnect" if on else "Connect")
        self.refresh_btn.config(state="normal" if on else "disabled")
        self.print_btn.config(state="normal" if on and not self.busy else "disabled")
        if not on:
            self.info_var.set("Not connected")

    def _show_info(self):
        p = self.printer
        charge = " (charging)" if p.charging else ""
        self.info_var.set(f"{p.model}\nFilm left: {p.photos_left}/10\n"
                          f"Battery: {p.battery}%{charge}\n"
                          f"Print size: {p.image_size[0]}×{p.image_size[1]}")
        self.refresh()

    def scan(self):
        self.scan_btn.config(state="disabled")
        self.status("Scanning for Instax printers…")

        def ok(results):
            self.scan_btn.config(state="normal")
            self.devices = results
            self.dev_combo["values"] = [f"{n}  [{d.address}]" for d, n in results]
            if results:
                self.dev_combo.current(0)
                self.status(f"Found {len(results)} printer(s).")
                if not self.printer.connected:
                    self.toggle_connect()
            else:
                self.status("No printer found. Is it on and not connected to a phone?")

        def err(e):
            self.scan_btn.config(state="normal")
            self.status(f"Scan failed: {e}")
        self.worker.submit(InstaxPrinter.scan(), ok, err)

    def toggle_connect(self):
        if self.printer.connected:
            self.worker.submit(self.printer.disconnect(),
                               lambda _: self._disconnected())
            return
        i = self.dev_combo.current()
        if i < 0 or i >= len(self.devices):
            self.status("Scan and choose a printer first.")
            return
        dev, name = self.devices[i]
        self.status(f"Connecting to {name}…")
        self.conn_btn.config(state="disabled")

        def ok(_):
            self.conn_btn.config(state="normal")
            self._set_connected(True)
            self._show_info()
            self.status(f"Connected to {name}.")

        def err(e):
            self.conn_btn.config(state="normal")
            self._set_connected(False)
            self.status(f"Connection failed: {e}")
        self.worker.submit(self.printer.connect(dev, name), ok, err)

    def _disconnected(self):
        self.busy = False
        self._set_connected(False)
        self.status("Disconnected.")

    def refresh_info(self):
        self.worker.submit(self.printer.refresh_info(), lambda _: self._show_info(),
                           lambda e: self.status(f"Refresh failed: {e}"))

    def do_print(self):
        if not self.source:
            self.status("Open an image first.")
            return
        test = self.test_mode.get()
        if not test and self.printer.photos_left == 0:
            messagebox.showwarning("Print", "The printer reports no film left.")
            return
        jpeg = encode_jpeg(self.render(self.printer.image_size))
        self.busy = True
        self.print_btn.config(state="disabled")
        self.progress["value"] = 0
        self.status(f"Uploading ({len(jpeg) // 1024} KB)…")

        def prog(done, total):
            self.worker.call_soon(self._progress, done, total)

        async def job():
            if self.led.get() and not test:
                try:
                    await self.printer.set_led(LED_RAINBOW, speed=5, repeat=255, when=1)
                except Exception:  # noqa: BLE001
                    pass
            await self.printer.print_jpeg(jpeg, prog, really_print=not test)

        def ok(_):
            self.busy = False
            self._set_connected(self.printer.connected)
            self.progress["value"] = 100
            self._show_info()
            self.status("Test upload complete (nothing printed)." if test
                        else "Printing… the photo ejects in about 15 seconds.")

        def err(e):
            self.busy = False
            self._set_connected(self.printer.connected)
            self.status(f"Print failed: {e}")
            messagebox.showerror("Print failed", str(e))
        self.worker.submit(job(), ok, err)

    def _progress(self, done, total):
        self.progress["value"] = done * 100 / total
        self.status(f"Uploading… {done}/{total}")


def main():
    root = tk.Tk()
    try:
        ttk.Style().theme_use("vista" if sys.platform == "win32" else "clam")
    except tk.TclError:
        pass
    App(root, sys.argv[1] if len(sys.argv) > 1 else None)
    root.mainloop()


if __name__ == "__main__":
    main()
