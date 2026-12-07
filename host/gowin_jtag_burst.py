import ctypes
import ctypes.util
import struct


class GowinJTAGBurstBridge:
    VID = 0x0403
    PID = 0x6010
    EP_OUT = 0x02
    EP_IN = 0x81
    IR_USER1 = 0x42

    def __init__(self):
        lib_path = ctypes.util.find_library("usb-1.0") or "libusb-1.0.so.0"
        self.lib = ctypes.CDLL(lib_path)
        self._bind_libusb()
        self.ctx = ctypes.c_void_p()
        self.handle = None

    def _bind_libusb(self):
        self.lib.libusb_init.argtypes = [ctypes.POINTER(ctypes.c_void_p)]
        self.lib.libusb_init.restype = ctypes.c_int
        self.lib.libusb_open_device_with_vid_pid.argtypes = [ctypes.c_void_p, ctypes.c_uint16, ctypes.c_uint16]
        self.lib.libusb_open_device_with_vid_pid.restype = ctypes.c_void_p
        self.lib.libusb_kernel_driver_active.argtypes = [ctypes.c_void_p, ctypes.c_int]
        self.lib.libusb_kernel_driver_active.restype = ctypes.c_int
        self.lib.libusb_detach_kernel_driver.argtypes = [ctypes.c_void_p, ctypes.c_int]
        self.lib.libusb_detach_kernel_driver.restype = ctypes.c_int
        self.lib.libusb_set_auto_detach_kernel_driver.argtypes = [ctypes.c_void_p, ctypes.c_int]
        self.lib.libusb_set_auto_detach_kernel_driver.restype = ctypes.c_int
        self.lib.libusb_claim_interface.argtypes = [ctypes.c_void_p, ctypes.c_int]
        self.lib.libusb_claim_interface.restype = ctypes.c_int
        self.lib.libusb_release_interface.argtypes = [ctypes.c_void_p, ctypes.c_int]
        self.lib.libusb_release_interface.restype = ctypes.c_int
        self.lib.libusb_close.argtypes = [ctypes.c_void_p]
        self.lib.libusb_exit.argtypes = [ctypes.c_void_p]
        self.lib.libusb_control_transfer.argtypes = [
            ctypes.c_void_p, ctypes.c_uint8, ctypes.c_uint8,
            ctypes.c_uint16, ctypes.c_uint16, ctypes.c_char_p, ctypes.c_uint16, ctypes.c_uint
        ]
        self.lib.libusb_control_transfer.restype = ctypes.c_int
        self.lib.libusb_bulk_transfer.argtypes = [
            ctypes.c_void_p, ctypes.c_uint8, ctypes.c_char_p,
            ctypes.c_int, ctypes.POINTER(ctypes.c_int), ctypes.c_uint
        ]
        self.lib.libusb_bulk_transfer.restype = ctypes.c_int

    def open(self):
        if self.lib.libusb_init(ctypes.byref(self.ctx)) != 0:
            raise RuntimeError("Failed to initialize libusb-1.0.")
        self.handle = self.lib.libusb_open_device_with_vid_pid(self.ctx, self.VID, self.PID)
        if not self.handle:
            raise RuntimeError("Tang Nano 4K (0403:6010) not found.")
        self.lib.libusb_set_auto_detach_kernel_driver(self.handle, 1)
        if self.lib.libusb_kernel_driver_active(self.handle, 0) == 1:
            self.lib.libusb_detach_kernel_driver(self.handle, 0)
        rc = self.lib.libusb_claim_interface(self.handle, 0)
        if rc != 0:
            raise RuntimeError(f"Failed to claim FT2232H interface 0 (rc={rc}).")

        self._ctrl(0x00, 0x0000, 1)
        self._ctrl(0x0B, 0x0000, 1)
        self._ctrl(0x0B, 0x020B, 1)
        self._ctrl(0x09, 0x0002, 1)
        self._drain_rx()

        init_mpsse = bytes([0x8A, 0x97, 0x8D, 0x86, 0x05, 0x00, 0x80, 0x08, 0x0B, 0x82, 0x00, 0x00, 0x87])
        self._write(init_mpsse)
        self._load_ir(self.IR_USER1)
    def close(self):
        if self.handle:
            self.lib.libusb_release_interface(self.handle, 0)
            self.lib.libusb_close(self.handle)
            self.handle = None
        if self.ctx:
            self.lib.libusb_exit(self.ctx)
            self.ctx = ctypes.c_void_p()

    def _ctrl(self, req, val, idx):
        if self.lib.libusb_control_transfer(self.handle, 0x40, req, val, idx, None, 0, 500) < 0:
            raise RuntimeError(f"FTDI control transfer failed (req=0x{req:02X}).")

    def _write(self, data: bytes):
        xfer = ctypes.c_int(0)
        buf = ctypes.create_string_buffer(data, len(data))
        rc = self.lib.libusb_bulk_transfer(self.handle, self.EP_OUT, buf, len(data), ctypes.byref(xfer), 1000)
        if rc != 0 or xfer.value != len(data):
            raise RuntimeError(f"FTDI bulk write failed (rc={rc}, wrote={xfer.value}/{len(data)}).")

    def _read_exact(self, nbytes: int) -> bytes:
        out = bytearray()
        buf = ctypes.create_string_buffer(512)
        xfer = ctypes.c_int(0)
        attempts = 0
        while len(out) < nbytes and attempts < 40:
            attempts += 1
            rc = self.lib.libusb_bulk_transfer(self.handle, self.EP_IN, buf, 512, ctypes.byref(xfer), 100)
            if rc != 0:
                raise RuntimeError(f"FTDI bulk read failed (rc={rc}).")
            if xfer.value > 2:
                out.extend(buf.raw[2:xfer.value])
        if len(out) < nbytes:
            raise TimeoutError(f"JTAG read timeout: got {len(out)}/{nbytes} bytes.")
        return bytes(out[:nbytes])

    def _drain_rx(self):
        buf = ctypes.create_string_buffer(512)
        xfer = ctypes.c_int(0)
        for _ in range(4):
            rc = self.lib.libusb_bulk_transfer(self.handle, self.EP_IN, buf, 512, ctypes.byref(xfer), 20)
            if rc != 0 or xfer.value <= 2:
                break

    def _load_ir(self, ir_val: int):
        seq = bytes([
            0x4B, 0x04, 0x1F, 0x4B, 0x00, 0x00, 0x4B, 0x03, 0x03,
            0x1B, 0x06, ir_val & 0x7F,
            0x4B, 0x00, (((ir_val >> 7) & 1) << 7) | 0x01,
            0x4B, 0x01, 0x01, 0x87
        ])
        self._write(seq)

    def burst_write_u64(self, words):
        # Send in 128-word chunks (~1.6 KB) so FT2232H 4 KB TX FIFO never overflows
        for idx in range(0, len(words), 128):
            buf = bytearray()
            for w in words[idx:idx + 128]:
                payload = struct.pack("<Q", w & 0xFFFFFFFFFFFFFFFF)
                b7 = payload[7]
                buf.extend(b"\x4B\x02\x01\x19\x06\x00")
                buf.extend(payload[0:7])
                buf.extend(bytes([
                    0x1B, 0x06, b7 & 0x7F,
                    0x4B, 0x00, (((b7 >> 7) & 1) << 7) | 0x01,
                    0x4B, 0x01, 0x01,
                    0x4B, 0x06, 0x00
                ]))
            buf.append(0x87)
            self._write(bytes(buf))

    def exchange_u64(self, tx_word: int) -> int:
        payload = struct.pack("<Q", tx_word & 0xFFFFFFFFFFFFFFFF)
        b7 = payload[7]
        cmd = bytearray([0x4B, 0x02, 0x01, 0x39, 0x06, 0x00])
        cmd.extend(payload[0:7])
        cmd.extend([
            0x3B, 0x06, b7 & 0x7F,
            0x6E, 0x00, (((b7 >> 7) & 1) << 7) | 0x01,
            0x4B, 0x01, 0x01, 0x87
        ])
        self._write(bytes(cmd))
        raw = self._read_exact(9)
        rx_b7 = ((raw[7] >> 1) & 0x7F) | (((raw[8] >> 7) & 0x01) << 7)
        return struct.unpack("<Q", raw[0:7] + bytes([rx_b7]))[0]
