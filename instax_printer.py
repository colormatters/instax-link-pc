"""
instax_printer.py - Bluetooth LE driver for Fujifilm Instax Link printers.

Protocol details are based on the reverse-engineering work in
https://github.com/javl/InstaxBLE (MIT License, (c) 2023 Jasper van Loenen).
This is an independent asyncio implementation using the `bleak` library,
which runs on Windows 10/11, macOS and Linux.

Packet layout (client -> printer):
    'Ab' (0x41 0x62) | length (uint16 BE, whole packet) | op1 | op2 | payload | checksum
    checksum = (255 - (sum(all previous bytes) & 255)) & 255
Printer -> client packets start with 'aB' (0x61 0x42), same layout.
"""

import asyncio
from struct import pack, unpack_from
from io import BytesIO

from bleak import BleakClient, BleakScanner
from PIL import Image

SERVICE_UUID = "70954782-2d83-473d-9e5f-81e1d02d5273"
WRITE_UUID = "70954783-2d83-473d-9e5f-81e1d02d5273"
NOTIFY_UUID = "70954784-2d83-473d-9e5f-81e1d02d5273"

# Opcodes (op1, op2)
SUPPORT_FUNCTION_INFO = (0x00, 0x02)
PRINT_DOWNLOAD_START = (0x10, 0x00)
PRINT_DOWNLOAD_DATA = (0x10, 0x01)
PRINT_DOWNLOAD_END = (0x10, 0x02)
PRINT_DOWNLOAD_CANCEL = (0x10, 0x03)
PRINT_IMAGE = (0x10, 0x80)
LED_PATTERN = (0x30, 0x01)

# Info types for SUPPORT_FUNCTION_INFO
INFO_IMAGE_SUPPORT = 0
INFO_BATTERY = 1
INFO_PRINTER_FUNCTION = 2

MODELS = {
    (600, 800): {"name": "Instax Mini Link", "chunk": 900},
    (800, 800): {"name": "Instax Square Link", "chunk": 1808},
    (1260, 840): {"name": "Instax Wide Link", "chunk": 900},
}

MAX_JPEG_BYTES = 105 * 1024
BLE_WRITE_SIZE = 182  # each protocol packet is split into BLE writes of this size


def checksum(data: bytes) -> int:
    return (255 - (sum(data) & 255)) & 255


def make_packet(op, payload: bytes = b"") -> bytes:
    pkt = b"\x41\x62" + pack(">H", 7 + len(payload)) + bytes(op) + payload
    return pkt + bytes([checksum(pkt)])


def encode_jpeg(img: Image.Image, max_bytes: int = MAX_JPEG_BYTES) -> bytes:
    """Encode an RGB image as the highest-quality JPEG that fits max_bytes."""
    img = img.convert("RGB")
    best = None
    lo, hi = 10, 100
    while lo <= hi:
        q = (lo + hi) // 2
        buf = BytesIO()
        img.save(buf, format="JPEG", quality=q, optimize=True)
        if buf.tell() <= max_bytes:
            best = buf.getvalue()
            lo = q + 1
        else:
            hi = q - 1
    if best is None:
        buf = BytesIO()
        img.save(buf, format="JPEG", quality=5)
        best = buf.getvalue()
    return best


class PrinterError(Exception):
    pass


class InstaxPrinter:
    def __init__(self, log=print):
        self.log = log
        self.client = None
        self.name = None
        self.model = None
        self.image_size = (600, 800)
        self.chunk_size = 900
        self.battery = None
        self.photos_left = None
        self.charging = False
        self._rx = bytearray()
        self._waiters = {}
        self._lock = asyncio.Lock()
        self.on_disconnect = None

    # ------------------------------------------------------------ discovery
    @staticmethod
    async def scan(timeout: float = 6.0):
        """Return a list of (BLEDevice, name) for nearby Instax printers.
        Printers advertise as e.g. 'INSTAX-12345678(IOS)' (the BLE endpoint)
        and sometimes also '...(ANDROID)'; the (IOS) entry is preferred."""
        found = await BleakScanner.discover(timeout=timeout, return_adv=True)
        results = []
        for dev, adv in found.values():
            name = adv.local_name or dev.name or ""
            if name.upper().startswith("INSTAX"):
                results.append((dev, name))
        results.sort(key=lambda r: (not r[1].upper().endswith("(IOS)"), r[1]))
        return results

    # ----------------------------------------------------------- connection
    @property
    def connected(self) -> bool:
        return self.client is not None and self.client.is_connected

    async def connect(self, device, name=None):
        self.name = name or getattr(device, "name", None) or str(device)
        self.client = BleakClient(device, disconnected_callback=self._on_disc)
        await self.client.connect(timeout=20.0)
        await self.client.start_notify(NOTIFY_UUID, self._on_notify)
        await self.refresh_info()

    async def disconnect(self):
        if self.client is not None:
            try:
                await self.client.disconnect()
            finally:
                self.client = None

    def _on_disc(self, _client):
        for fut in self._waiters.values():
            if not fut.done():
                fut.set_exception(PrinterError("Printer disconnected"))
        self._waiters.clear()
        if self.on_disconnect:
            self.on_disconnect()

    # ------------------------------------------------------- packet traffic
    def _on_notify(self, _char, data: bytearray):
        self._rx += data
        while len(self._rx) >= 4:
            if self._rx[0:2] != b"\x61\x42":
                self._rx.clear()
                return
            length = unpack_from(">H", self._rx, 2)[0]
            if length < 7 or len(self._rx) < length:
                return
            pkt = bytes(self._rx[:length])
            del self._rx[:length]
            if sum(pkt) & 255 != 255:
                self.log("Warning: response checksum mismatch")
                continue
            op = (pkt[4], pkt[5])
            fut = self._waiters.pop(op, None)
            if fut and not fut.done():
                fut.set_result(pkt)

    async def _send(self, op, payload: bytes = b"", timeout: float = 10.0) -> bytes:
        if not self.connected:
            raise PrinterError("Not connected")
        async with self._lock:
            loop = asyncio.get_running_loop()
            fut = loop.create_future()
            self._waiters[tuple(op)] = fut
            pkt = make_packet(op, payload)
            for i in range(0, len(pkt), BLE_WRITE_SIZE):
                await self.client.write_gatt_char(
                    WRITE_UUID, pkt[i:i + BLE_WRITE_SIZE], response=False)
            try:
                return await asyncio.wait_for(fut, timeout)
            except asyncio.TimeoutError:
                self._waiters.pop(tuple(op), None)
                raise PrinterError(f"No response from printer (op {op[0]:#04x},{op[1]:#04x})")

    # ---------------------------------------------------------- status info
    async def refresh_info(self):
        r = await self._send(SUPPORT_FUNCTION_INFO, bytes([INFO_IMAGE_SUPPORT]))
        w, h = unpack_from(">HH", r, 8)
        self.image_size = (w, h)
        m = MODELS.get((w, h))
        self.model = m["name"] if m else f"Unknown Instax ({w}x{h})"
        self.chunk_size = m["chunk"] if m else 900

        r = await self._send(SUPPORT_FUNCTION_INFO, bytes([INFO_BATTERY]))
        _state, self.battery = unpack_from(">BB", r, 8)

        await self.refresh_status()

    async def refresh_status(self):
        r = await self._send(SUPPORT_FUNCTION_INFO, bytes([INFO_PRINTER_FUNCTION]))
        b = r[8]
        self.photos_left = b & 0x0F
        self.charging = bool(b & 0x80)

    # --------------------------------------------------------------- extras
    async def set_led(self, colors_bgr, speed=5, repeat=255, when=0):
        """when: 0 = now, 1 = while printing, 2 = after printing."""
        payload = pack("BBBB", when, len(colors_bgr), speed, repeat)
        for c in colors_bgr:
            payload += pack("BBB", *c)
        await self._send(LED_PATTERN, payload)

    # ------------------------------------------------------------- printing
    async def print_jpeg(self, jpeg: bytes, progress=None, really_print=True):
        """Upload a JPEG (already sized to self.image_size) and print it.
        progress(sent_chunks, total_chunks) is called during upload.
        With really_print=False everything is sent except the final print
        command, which is useful for testing without using film."""
        if len(jpeg) > MAX_JPEG_BYTES:
            raise PrinterError(f"JPEG is {len(jpeg)} bytes; the limit is {MAX_JPEG_BYTES}")
        if really_print:
            await self.refresh_status()
            if self.photos_left == 0:
                raise PrinterError("No film left in the printer")

        cs = self.chunk_size
        chunks = [jpeg[i:i + cs] for i in range(0, len(jpeg), cs)]
        chunks[-1] = chunks[-1] + bytes(cs - len(chunks[-1]))
        total = len(chunks)

        try:
            r = await self._send(PRINT_DOWNLOAD_START,
                                 b"\x02\x00\x00\x00" + pack(">I", len(jpeg)))
            self._check(r, "start upload")
            for i, chunk in enumerate(chunks):
                r = await self._send(PRINT_DOWNLOAD_DATA, pack(">I", i) + chunk)
                self._check(r, f"chunk {i}")
                if progress:
                    progress(i + 1, total)
            r = await self._send(PRINT_DOWNLOAD_END)
            self._check(r, "finish upload")
        except Exception:
            try:
                await self._send(PRINT_DOWNLOAD_CANCEL, timeout=3)
            except Exception:
                pass
            raise

        if not really_print:
            self.log("Test mode: image uploaded, print command not sent")
            return
        r = await self._send(PRINT_IMAGE, timeout=30)
        self._check(r, "print")
        await asyncio.sleep(1)
        try:
            await self.refresh_status()
        except PrinterError:
            pass

    def _check(self, pkt: bytes, step: str):
        # Byte 6 of a response is the printer's return code (0 = OK).
        if len(pkt) > 7 and pkt[6] != 0:
            self.log(f"Printer returned code {pkt[6]} at step: {step}")
