"""Bounded persistent VICE binary-monitor client (API v2).

Only terminates the subprocess that this client launched. All RAM reads name
the actual RAM bank, including RAM behind BASIC, I/O and KERNAL.
Protocol: https://vice-emu.sourceforge.io/vice_13.html
"""
from __future__ import annotations

import os
from pathlib import Path
import socket
import struct
import subprocess
import time


class ViceBinary:
    def __init__(self, exe: Path, log: Path, machine="pal", port=0):
        self.exe, self.log, self.machine = exe, log, machine
        self.port = port
        self.sock = None
        self.process = None
        self.request_id = 0
        self.events = []
        self.checkpoints = {}
        self.banks = {}
        self.reg_ids = {}
        self.command_line = []

    def __enter__(self):
        if not self.port:
            with socket.socket() as listener:
                listener.bind(("127.0.0.1", 0))
                self.port = listener.getsockname()[1]
        startupinfo = None
        creationflags = 0
        if os.name == "nt":
            startupinfo = subprocess.STARTUPINFO()
            startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            startupinfo.wShowWindow = subprocess.SW_HIDE
            creationflags = subprocess.CREATE_NO_WINDOW
        self.log.parent.mkdir(parents=True, exist_ok=True)
        self.log_handle = self.log.open("wb")
        self.command_line = [str(self.exe), "-default", "-" + self.machine,
                             "-warp", "-sidenginemodel", "256", "-sound",
                             "-sounddev", "dummy",
                             "-VICIIborders", "1",
                             "-drive8type", "0", "-autostartprgmode", "1",
                             "-binarymonitor", "-binarymonitoraddress",
                             "ip4://127.0.0.1:" + str(self.port)]
        self.process = subprocess.Popen(self.command_line, stdout=self.log_handle,
                                        stderr=self.log_handle,
                                        startupinfo=startupinfo,
                                        creationflags=creationflags)
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                raise RuntimeError("VICE exited during initialization; inspect " + str(self.log))
            try:
                self.sock = socket.create_connection(("127.0.0.1", self.port), 1)
                break
            except OSError:
                time.sleep(.1)
        if self.sock is None:
            self.close()
            raise TimeoutError("VICE monitor did not listen within 90 seconds")
        self.request(0x81)
        self.banks = self.named_items(self.request(0x82), "bank")
        self.reg_ids = self.named_items(self.request(0x83, b"\0"), "register")
        if "ram" not in self.banks:
            raise RuntimeError("VICE did not publish a RAM bank: " + repr(self.banks))
        return self

    @staticmethod
    def named_items(body, kind):
        count = struct.unpack_from("<H", body)[0]
        offset, out = 2, {}
        for _ in range(count):
            size = body[offset]
            item = body[offset+1:offset+1+size]
            if kind == "bank":
                ident = struct.unpack_from("<H", item)[0]
                name = item[3:3+item[2]].decode("ascii")
            else:
                ident = item[0]
                name = item[3:3+item[2]].decode("ascii")
            out[name] = ident
            offset += size + 1
        return out

    def _receive_exact(self, count, deadline):
        data = bytearray()
        while len(data) < count:
            left = deadline-time.monotonic()
            if left <= 0:
                raise TimeoutError("VICE response timeout")
            self.sock.settimeout(left)
            try:
                chunk = self.sock.recv(count-len(data))
            except socket.timeout as error:
                raise TimeoutError("VICE response timeout") from error
            if not chunk:
                raise RuntimeError("VICE monitor connection closed")
            data.extend(chunk)
        return bytes(data)

    def receive(self, deadline):
        header = self._receive_exact(12, deadline)
        if header[:2] != b"\x02\x02":
            raise RuntimeError("Unexpected binary monitor header " + header.hex())
        length = struct.unpack_from("<I", header, 2)[0]
        body = self._receive_exact(length, deadline)
        return header[6], header[7], struct.unpack_from("<I", header, 8)[0], body

    def request(self, command, body=b"", timeout=10):
        self.request_id += 1
        ident = self.request_id
        self.sock.sendall(struct.pack("<BBIIB", 2, 2, len(body), ident, command) + body)
        deadline = time.monotonic() + timeout
        while True:
            response, error, request_id, response_body = self.receive(deadline)
            if request_id == 0xffffffff:
                self.events.append((response, response_body))
                continue
            if request_id != ident:
                raise RuntimeError("Unexpected response request id " + str(request_id))
            if error:
                raise RuntimeError("VICE command ${:02X} error ${:02X}".format(command, error))
            return response_body

    def memory(self, start, end, bank="ram"):
        body = self.request(0x01, struct.pack("<BHHBH", 0, start, end, 0, self.banks[bank]))
        expected = end-start+1
        if len(body) != expected+2:
            raise RuntimeError("VICE memory response size mismatch")
        return body[2:]

    def write(self, address, data, bank="ram"):
        data = bytes(data)
        self.request(0x02, struct.pack("<BHHBH", 0, address, address+len(data)-1,
                                      0, self.banks[bank]) + data)

    def registers(self):
        body = self.request(0x31, b"\0")
        count = struct.unpack_from("<H", body)[0]
        offset, out = 2, {}
        names = {v: k for k, v in self.reg_ids.items()}
        for _ in range(count):
            size = body[offset]
            ident, value = struct.unpack_from("<BH", body, offset+1)
            out[names.get(ident, str(ident))] = value
            offset += size+1
        return out

    def set_registers(self, **values):
        body = b"\0" + struct.pack("<H", len(values))
        for name, value in values.items():
            body += struct.pack("<BBH", 3, self.reg_ids[name], value)
        self.request(0x32, body)

    def checkpoint(self, start, end=None, stop=True, temporary=False, operation=4):
        if end is None:
            end = start
        body = self.request(0x12, struct.pack("<HHBBBBB", start, end, int(stop),
                                             1, operation, int(temporary), 0))
        ident = struct.unpack_from("<I", body)[0]
        self.checkpoints[ident] = (start, end)
        return ident

    def delete_checkpoint(self, ident):
        self.request(0x13, struct.pack("<I", ident))
        self.checkpoints.pop(ident, None)

    def checkpoint_info(self, ident):
        body = self.request(0x11, struct.pack("<I", ident))
        return {"id": struct.unpack_from("<I", body)[0],
                "start": struct.unpack_from("<H", body, 5)[0],
                "end": struct.unpack_from("<H", body, 7)[0],
                "hits": struct.unpack_from("<I", body, 13)[0]}

    def resume_until(self, address, timeout=30):
        return self.resume_until_any([address],timeout)

    def resume_until_any(self, addresses, timeout=30):
        addresses=tuple(addresses)
        identifiers=[self.checkpoint(address,temporary=False) for address in addresses]
        self.events.clear()
        self.request(0xaa)
        deadline = time.monotonic() + timeout
        hit_checkpoint = None
        while True:
            if self.events:
                response, body = self.events.pop(0)
            else:
                try:
                    response, error, request_id, body = self.receive(deadline)
                except TimeoutError as error:
                    registers = self.registers()
                    wanted=", ".join("${:04X}".format(address) for address in addresses)
                    raise TimeoutError("Checkpoints {} timed out; live registers {}".format(wanted,registers)) from error
                if error:
                    raise RuntimeError("VICE asynchronous error " + str(error))
            if response == 0x61:
                raise RuntimeError("CPU JAM at ${:04X}".format(struct.unpack_from("<H", body)[0]))
            if response == 0x11 and len(body)>=13 and body[4] and body[9]:
                hit_checkpoint = struct.unpack_from("<I", body)[0]
            if response == 0x62:
                # A preceding monitor request can leave its asynchronous STOP
                # in TCP after the synchronous acknowledgement. The requested
                # run result is identified by its preceding stopping checkpoint
                # event. Autostart also emits extra STOP/RESUME notifications.
                if hit_checkpoint is None:
                    continue
                pc = struct.unpack_from("<H", body)[0]
                if pc not in addresses:
                    raise RuntimeError("Unexpected stop at ${:04X}, wanted {}".format(pc,addresses))
                for ident in identifiers:
                    self.delete_checkpoint(ident)
                return pc

    def run_instructions(self, count, step_over=False):
        self.events.clear()
        self.request(0x71, struct.pack("<BH", int(step_over), count), timeout=30)
        deadline = time.monotonic()+30
        while True:
            if self.events:
                response, body = self.events.pop(0)
            else:
                response, error, _, body = self.receive(deadline)
            if response == 0x62:
                return struct.unpack_from("<H", body)[0]

    def begin_call(self, entry, sentinel=0x02ff):
        """Prepare a synthetic caller; execution remains stopped."""
        registers = self.registers()
        sp = registers["SP"] & 255
        ret = sentinel-1
        self.write(0x100+sp, bytes([ret >> 8]))
        self.write(0x100+((sp-1)&255), bytes([ret & 255]))
        self.set_registers(SP=(sp-2)&255, PC=entry)

    def call(self, entry, sentinel=0x02ff, timeout=30):
        """Execute native routine with a synthetic caller, restoring no state."""
        self.begin_call(entry, sentinel)
        self.resume_until(sentinel, timeout)

    def key_buffer(self, petscii):
        """VICE keyboard-buffer feed; this does not simulate a physical key."""
        value = bytes(petscii)
        if len(value)>255:
            raise ValueError("Maximum keyboard feed is 255 PETSCII bytes")
        self.request(0x72, bytes([len(value)])+value)

    def joystick(self, port, value):
        self.request(0xa2, struct.pack("<HH", port, value))

    def snapshot(self, path):
        name = str(path.resolve()).encode("utf-8")
        self.request(0x41, bytes([0, 0, len(name)])+name, timeout=30)

    def restore(self, path):
        name = str(path.resolve()).encode("utf-8")
        self.request(0x42, bytes([len(name)])+name, timeout=30)
        self.events.clear()

    def autostart(self, path):
        name = str(path.resolve()).encode("utf-8")
        self.request(0xdd, bytes([1, 0, 0, len(name)])+name, timeout=30)

    def load_ram_basic(self,path):
        """Cold KERNAL/BASIC boot, explicit RAM load, then keyboard-buffer RUN."""
        self.resume_until(0xa474,timeout=60)
        data=path.read_bytes()
        address=struct.unpack_from("<H",data)[0]
        self.write(address,data[2:],"ram")
        if self.memory(address,address+len(data)-3,"ram")!=data[2:]:
            raise RuntimeError("Raw PRG RAM injection did not reproduce every payload byte")
        # Find end of BASIC linked-line stub; binary data beyond it is not BASIC.
        cursor=address
        while True:
            link=struct.unpack_from("<H",data,cursor-address+2)[0]
            if link==0:
                basic_end=cursor+2
                break
            if not address<link<address+len(data)-2:
                raise RuntimeError("Raw PRG does not contain a bounded BASIC line chain")
            cursor=link
        self.write(0x2d,struct.pack("<HHH",basic_end,basic_end,basic_end))
        self.key_buffer(b"RUN\r")
        return {"load_address":address,"payload_bytes":len(data)-2,
                "all_payload_bytes_verified_in_bank_ram":True,"basic_end":basic_end,
                "start":"KERNAL/BASIC coldboot + explicit RAM bank injection + GETIN RUN"}

    def screenshot(self, path):
        from PIL import Image
        body = self.request(0x84, b"\1\0", timeout=30)
        field_length = struct.unpack_from("<I", body)[0]
        dw, dh, xo, yo, iw, ih = struct.unpack_from("<HHHHHH", body, 4)
        # FL points to display-buffer length; the pixel buffer follows it.
        length = struct.unpack_from("<I", body, field_length)[0]
        pixels = body[field_length+4:field_length+4+length]
        if len(pixels)!=dw*dh:
            raise RuntimeError("VICE display size mismatch")
        palette = self.request(0x91, b"\1")
        count = struct.unpack_from("<H", palette)[0]
        offset, colors = 2, []
        for _ in range(count):
            size = palette[offset]
            colors.extend(palette[offset+1:offset+4])
            offset += size+1
        image = Image.frombytes("P", (dw, dh), pixels)
        image.putpalette(colors+[0]*(768-len(colors)))
        image.convert("RGB").save(path)
        return {"width": dw, "height": dh, "inner": [xo, yo, iw, ih]}

    def close(self):
        if self.sock:
            try:
                self.request(0xbb, timeout=.5)
            except (OSError, RuntimeError, TimeoutError):
                pass
            self.sock.close()
            self.sock = None
        if self.process:
            try:
                self.process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=3)
            self.process = None
        if hasattr(self, "log_handle"):
            self.log_handle.close()

    def __exit__(self, *args):
        self.close()
