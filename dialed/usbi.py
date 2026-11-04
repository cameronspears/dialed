"""I2C over the Analog Devices USBi protocol (what the Dayton KPX speaks in
USBi mode), using libusb, so it works on Mac and Windows without SigmaStudio.

Protocol as in ADI's own I2C layer for the USBi (pal_i2c_usbi.c), via the
BSD-licensed Clockworks A2B port: vendor control requests to the device,
wValue = 7-bit I2C address, wIndex = 0 for I2C.
"""
import time

import usb.core

VID, PID = 0x0456, 0x7031

TO_DEVICE, FROM_DEVICE = 0x40, 0xC0
WRITE, WRITE_READ, READ, CHECK_WRITE, CHECK_READ = 0xB2, 0xB3, 0xB4, 0xB5, 0xB6
NONE, SUCCESS, WRITING, FAILED, ERROR, EXCEPTION = range(6)
STATUS = {NONE: "none", SUCCESS: "ok", WRITING: "writing", FAILED: "no ack",
          ERROR: "bus error", EXCEPTION: "exception"}
MAX_TRANSFER = 6000
# The KPX keeps its own firmware in an EEPROM at 0x51 on the same bus, with
# that chip's ID page at 0x59. Writing data there could brick it, so only
# pointer writes are allowed.
KPX_OWN = (0x51, 0x59)


class I2CError(IOError):
    pass


def _backend():
    try:
        import libusb_package
        return libusb_package.get_libusb1_backend()
    except ImportError:
        return None


class USBi:
    def __init__(self):
        self.dev = usb.core.find(idVendor=VID, idProduct=PID, backend=_backend())
        if self.dev is None:
            raise I2CError("KPX not found. Plug it in and set the switches to USBi and IIC.")

    def _timeout(self, n):
        return 2000 if n > 16 else 500

    def _check(self, request, addr, keep_waiting):
        time.sleep(0.002)
        for _ in range(31):
            s = self.dev.ctrl_transfer(FROM_DEVICE, request, addr, 0, 1, 500)[0]
            if s not in keep_waiting:
                return s
            time.sleep(0.010)
        return s

    def _done(self, addr, status):
        if status != SUCCESS:
            raise I2CError(f"I2C 0x{addr:02x}: {STATUS.get(status, status)}")

    def write(self, addr, data, request=WRITE):
        data = bytes(data)
        assert 0 < len(data) <= MAX_TRANSFER
        if addr in KPX_OWN and not (request == WRITE_READ and len(data) <= 2):
            raise I2CError("refusing to write the KPX's own firmware EEPROM")
        sent = self.dev.ctrl_transfer(TO_DEVICE, request, addr, 0, data, self._timeout(len(data)))
        if sent != len(data):
            raise I2CError("USB write failed")
        self._done(addr, self._check(CHECK_WRITE, addr, (NONE, WRITING)))

    def read(self, addr, n):
        """Bare read. Hangs until timeout if nothing answers, so normally use
        write_read, whose write half reports a missing device cleanly."""
        assert 0 < n <= MAX_TRANSFER
        got = bytes(self.dev.ctrl_transfer(FROM_DEVICE, READ, addr, 0, n, self._timeout(n)))
        if len(got) != n:
            raise I2CError("USB read failed")
        self._done(addr, self._check(CHECK_READ, addr, (NONE,)))
        return got

    def write_read(self, addr, data, n):
        """Write (usually a register address), repeated start, then read."""
        self.write(addr, data, WRITE_READ)
        time.sleep(0.001)
        return self.read(addr, n)
