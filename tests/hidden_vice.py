"""Owned-process-only VICE binary-monitor lifecycle for Windows native tests.

The accepted game's test client is imported without editing it.  Windows jobs
kill this client's child if the driver crashes; window enumeration only hides
windows whose owning PID equals that child.  All normal/exception exits quit
the emulator and wait, then kill/wait if graceful exit was unavailable.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import threading
import time

# Generic monitor/lifecycle helpers reused from our own earlier C64 tests.
# No Space Taxi or third-party crack code is imported.
from vice_binary import ViceBinary


class OwnedWindowsJob:
    """An unnamed, non-inherited, kill-on-close job containing our exact child."""
    def __init__(self, process):
        self.handle = None
        self.pid = process.pid
        if os.name != "nt":
            return
        kernel = self.kernel = ctypes.WinDLL("kernel32", use_last_error=True)

        class BasicLimit(ctypes.Structure):
            _fields_ = [("PerProcessUserTimeLimit", ctypes.c_longlong),
                        ("PerJobUserTimeLimit", ctypes.c_longlong),
                        ("LimitFlags", wintypes.DWORD),
                        ("MinimumWorkingSetSize", ctypes.c_size_t),
                        ("MaximumWorkingSetSize", ctypes.c_size_t),
                        ("ActiveProcessLimit", wintypes.DWORD),
                        ("Affinity", ctypes.c_size_t),
                        ("PriorityClass", wintypes.DWORD),
                        ("SchedulingClass", wintypes.DWORD)]

        class IoCounters(ctypes.Structure):
            _fields_ = [(name, ctypes.c_ulonglong) for name in
                        ("ReadOperationCount", "WriteOperationCount",
                         "OtherOperationCount", "ReadTransferCount",
                         "WriteTransferCount", "OtherTransferCount")]

        class ExtendedLimit(ctypes.Structure):
            _fields_ = [("BasicLimitInformation", BasicLimit),
                        ("IoInfo", IoCounters),
                        ("ProcessMemoryLimit", ctypes.c_size_t),
                        ("JobMemoryLimit", ctypes.c_size_t),
                        ("PeakProcessMemoryUsed", ctypes.c_size_t),
                        ("PeakJobMemoryUsed", ctypes.c_size_t)]

        kernel.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        kernel.CreateJobObjectW.restype = wintypes.HANDLE
        kernel.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int,
                                                   ctypes.c_void_p, wintypes.DWORD]
        kernel.SetInformationJobObject.restype = wintypes.BOOL
        kernel.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        kernel.AssignProcessToJobObject.restype = wintypes.BOOL
        kernel.IsProcessInJob.argtypes = [wintypes.HANDLE, wintypes.HANDLE,
                                         ctypes.POINTER(wintypes.BOOL)]
        kernel.IsProcessInJob.restype = wintypes.BOOL
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel.CloseHandle.restype = wintypes.BOOL
        handle = kernel.CreateJobObjectW(None, None)
        if not handle:
            raise ctypes.WinError(ctypes.get_last_error())
        self.handle = handle
        try:
            limit = ExtendedLimit()
            limit.BasicLimitInformation.LimitFlags = 0x2000  # KILL_ON_JOB_CLOSE
            if not kernel.SetInformationJobObject(handle, 9, ctypes.byref(limit),
                                                   ctypes.sizeof(limit)):
                raise ctypes.WinError(ctypes.get_last_error())
            if not kernel.AssignProcessToJobObject(handle, wintypes.HANDLE(int(process._handle))):
                raise ctypes.WinError(ctypes.get_last_error())
            contained = wintypes.BOOL()
            if not kernel.IsProcessInJob(wintypes.HANDLE(int(process._handle)),
                                          handle, ctypes.byref(contained)) or not contained.value:
                raise RuntimeError("The owned process was not assigned to its cleanup job")
        except BaseException:
            self.close()
            raise

    def close(self):
        if self.handle:
            self.kernel.CloseHandle(self.handle)
            self.handle = None


class OwnedWindowGuard:
    """Hide late GTK windows owned by one Popen child; never act on another PID."""
    def __init__(self, process, journal, interval=.025):
        self.process, self.pid = process, process.pid
        self.journal, self.interval = journal, interval
        self.stop_event = threading.Event()
        self.thread = None
        self.observed = {}
        self.errors = []
        if os.name == "nt":
            self.user = ctypes.WinDLL("user32", use_last_error=True)
            self.callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND,
                                                   wintypes.LPARAM)
            self.user.EnumWindows.argtypes = [self.callback_type, wintypes.LPARAM]
            self.user.EnumWindows.restype = wintypes.BOOL
            self.user.GetWindowThreadProcessId.argtypes = [wintypes.HWND,
                                                           ctypes.POINTER(wintypes.DWORD)]
            self.user.GetWindowThreadProcessId.restype = wintypes.DWORD
            self.user.IsWindowVisible.argtypes = [wintypes.HWND]
            self.user.IsWindowVisible.restype = wintypes.BOOL
            self.user.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
            self.user.GetWindowTextW.restype = ctypes.c_int
            self.user.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
            self.user.ShowWindow.restype = wintypes.BOOL

    def enumerate(self, hide=False):
        if os.name != "nt" or self.process.poll() is not None:
            return []
        result = []

        @self.callback_type
        def visit(hwnd, _):
            owner = wintypes.DWORD()
            self.user.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
            if owner.value != self.pid:
                return True
            title = ctypes.create_unicode_buffer(512)
            self.user.GetWindowTextW(hwnd, title, len(title))
            visible = bool(self.user.IsWindowVisible(hwnd))
            row = {"hwnd": int(hwnd), "owner_pid": owner.value,
                   "title": title.value, "visible_before": visible}
            if hide and visible:
                # Revalidate immediately before acting; guard stops after child exit.
                self.user.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
                if owner.value == self.pid and self.process.poll() is None:
                    self.user.ShowWindow(hwnd, 0)  # SW_HIDE, exact owned window only
                    row["hide_requested"] = True
            row["visible_after"] = bool(self.user.IsWindowVisible(hwnd))
            result.append(row)
            old = self.observed.get(int(hwnd))
            if old is None or visible:
                self.observed[int(hwnd)] = row
                self.journal({"event": "owned_window", **row})
            return True

        if not self.user.EnumWindows(visit, 0):
            raise ctypes.WinError(ctypes.get_last_error())
        return result

    def start(self):
        if os.name != "nt":
            return

        def worker():
            while not self.stop_event.is_set() and self.process.poll() is None:
                try:
                    self.enumerate(hide=True)
                except BaseException as error:
                    self.errors.append(repr(error))
                    self.journal({"event": "window_guard_error", "error": repr(error)})
                    return
                self.stop_event.wait(self.interval)

        self.thread = threading.Thread(target=worker, name="owned-vice-window-guard",
                                       daemon=True)
        self.thread.start()

    def close(self):
        self.stop_event.set()
        if self.thread:
            self.thread.join(timeout=2)


class HiddenViceBinary(ViceBinary):
    """ViceBinary with bounded startup, hidden monitor, and crash-safe ownership.

    extra_cli supports audio/reference disk fixtures.  For WAV captures pass
    warp=False and the initialized WAV primary backend instead of dummy.
    Defaults preserve the existing qualification client's PAL/reSID setup.
    """
    def __init__(self, exe, log, machine="pal", port=0, *, sid_model=0,
                 warp=True, extra_cli=(), startup_timeout=45, lifecycle_path=None):
        super().__init__(Path(exe), Path(log), machine, port)
        if sid_model not in (0, 1):
            raise ValueError("sid_model is 0 (6581) or 1 (8580)")
        self.sid_model, self.warp = sid_model, warp
        self.extra_cli = list(extra_cli)
        self.startup_timeout = startup_timeout
        self.lifecycle_path = Path(lifecycle_path or self.log.with_suffix(".lifecycle.jsonl"))
        self.job = self.guard = None
        self.owned_pid = None
        self.close_report = None
        self.journal_lock = threading.Lock()

    def journal(self, event):
        event = {"monotonic": time.monotonic(), "owned_pid": self.owned_pid, **event}
        self.lifecycle_path.parent.mkdir(parents=True, exist_ok=True)
        with self.journal_lock:
            with self.lifecycle_path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(event, sort_keys=True) + "\n")

    def __enter__(self):
        try:
            if not self.port:
                with socket.socket() as listener:
                    listener.bind(("127.0.0.1", 0))
                    self.port = listener.getsockname()[1]
            startupinfo, creationflags = None, 0
            if os.name == "nt":
                startupinfo = subprocess.STARTUPINFO()
                startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                startupinfo.wShowWindow = subprocess.SW_HIDE
                creationflags = subprocess.CREATE_NO_WINDOW
            self.log.parent.mkdir(parents=True, exist_ok=True)
            self.log_handle = self.log.open("wb")
            self.command_line = [str(self.exe), "-default", "-" + self.machine,
                                 "-warp" if self.warp else "+warp",
                                 "-sidenginemodel", str(256 + self.sid_model),
                                 "-sound", "-sounddev", "dummy",
                                 "-VICIIborders", "1", "-drive8type", "0",
                                 "-autostartprgmode", "1", "-nativemonitor",
                                 "+keepmonopen", "-binarymonitor", "-binarymonitoraddress",
                                 "ip4://127.0.0.1:" + str(self.port)] + self.extra_cli
            self.process = subprocess.Popen(self.command_line, stdin=subprocess.DEVNULL,
                                            stdout=self.log_handle, stderr=self.log_handle,
                                            startupinfo=startupinfo, creationflags=creationflags)
            self.owned_pid = self.process.pid
            self.job = OwnedWindowsJob(self.process)
            self.guard = OwnedWindowGuard(self.process, self.journal)
            self.guard.start()
            self.journal({"event": "launched", "command_line": self.command_line,
                          "exe_sha256": hashlib.sha256(self.exe.read_bytes()).hexdigest(),
                          "job_assigned": os.name == "nt", "port": self.port})
            deadline = time.monotonic() + self.startup_timeout
            while time.monotonic() < deadline:
                if self.process.poll() is not None:
                    raise RuntimeError("Owned VICE exited during initialization: " + str(self.log))
                if self.guard.errors:
                    raise RuntimeError("Owned window guard failed: " + repr(self.guard.errors))
                try:
                    self.sock = socket.create_connection(("127.0.0.1", self.port), .5)
                    break
                except OSError:
                    time.sleep(.05)
            if self.sock is None:
                raise TimeoutError("Owned VICE monitor did not listen within startup timeout")
            self.request(0x81, timeout=10)
            self.banks = self.named_items(self.request(0x82, timeout=10), "bank")
            self.reg_ids = self.named_items(self.request(0x83, b"\0", timeout=10), "register")
            if "ram" not in self.banks:
                raise RuntimeError("VICE did not publish the explicit RAM bank")
            self.journal({"event": "connected", "banks": self.banks})
            self.assert_hidden()
            return self
        except BaseException as error:
            self.journal({"event": "startup_exception", "error": repr(error)})
            self.close()
            raise

    def assert_hidden(self):
        if self.guard:
            rows = self.guard.enumerate(hide=True)
            if self.guard.errors:
                raise RuntimeError("Owned VICE window guard failed: " + repr(self.guard.errors))
            if any(row["visible_after"] for row in rows):
                raise RuntimeError("Owned VICE still has a visible window: " + repr(rows))
            self.journal({"event": "hidden_window_check", "windows": rows})
            return rows
        return []

    def close(self):
        if self.close_report is not None:
            return self.close_report
        report = {"owned_pid": self.owned_pid, "quit_attempted": False,
                  "kill_used": False, "returncode": None, "process_closed": False}
        try:
            if self.sock:
                try:
                    report["quit_attempted"] = True
                    self.request(0xbb, timeout=1)
                    report["quit_acknowledged"] = True
                except (OSError, RuntimeError, TimeoutError) as error:
                    report["quit_error"] = repr(error)
                finally:
                    self.sock.close()
                    self.sock = None
            if self.process:
                try:
                    self.process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    report["kill_used"] = True
                    self.process.kill()  # Popen handle for this launched child only
                    self.process.wait(timeout=5)
                report["returncode"] = self.process.returncode
                report["process_closed"] = self.process.poll() is not None
        finally:
            if self.job:
                self.job.close()  # Last safety net, includes only our child's descendants
            if self.guard:
                self.guard.close()
            if getattr(self, "log_handle", None):
                self.log_handle.close()
            self.close_report = report
            self.journal({"event": "closed", **report})
        return report

