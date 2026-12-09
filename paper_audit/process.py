"""Own a process tree for exactly one invocation, including timeout/cancellation."""

import os
import signal
import subprocess
import threading
import time
import uuid

import psutil


class OwnedProcess:
    def __init__(self, args, timeout, *, cwd=None, env=None):
        self.job = None
        self.timed_out = False
        self.record = {}
        flags = {}
        if os.name == "nt":
            import win32job

            self.job = win32job.CreateJobObject(None, "PaperAudit-" + uuid.uuid4().hex)
            limits = win32job.QueryInformationJobObject(self.job, win32job.JobObjectExtendedLimitInformation)
            limits["BasicLimitInformation"]["LimitFlags"] |= win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            win32job.SetInformationJobObject(self.job, win32job.JobObjectExtendedLimitInformation, limits)
            flags["creationflags"] = (
                subprocess.CREATE_NO_WINDOW | 0x4
            )  # CREATE_SUSPENDED: assign before children exist.
        else:
            flags["start_new_session"] = True
        self.p = subprocess.Popen(
            args,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=cwd,
            env=env,
            text=True,
            encoding="utf-8",
            errors="replace",
            **flags,
        )
        if self.job:
            try:
                win32job.AssignProcessToJobObject(self.job, int(self.p._handle))
                psutil.Process(self.p.pid).resume()
            except BaseException:
                self.p.kill()
                self.p.wait()
                self.job.Close()
                raise
        self.timer = threading.Timer(timeout, self._expire)
        self.timer.daemon = True
        self.timer.start()

    def _kill(self):
        if self.job:
            import win32job

            win32job.TerminateJobObject(self.job, 124)
        else:
            try:
                os.killpg(self.p.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass

    def _expire(self):
        self.timed_out = True
        self._kill()

    def _active(self):
        if self.job:
            import win32job

            return win32job.QueryInformationJobObject(self.job, win32job.JobObjectBasicAccountingInformation)[
                "ActiveProcesses"
            ]
        try:
            os.killpg(self.p.pid, 0)
            return 1
        except ProcessLookupError:
            return 0

    def __enter__(self):
        return self

    def __exit__(self, typ, exc, tb):
        self.timer.cancel()
        self.timer.join()
        if self.p.poll() is not None:
            grace = time.monotonic() + 0.3
            while self._active() and time.monotonic() < grace:
                time.sleep(0.015)
        before = self._active()
        if before:
            self._kill()
        self.p.wait(timeout=5)
        for pipe in (self.p.stdin, self.p.stdout, self.p.stderr):
            pipe.close()
        deadline = time.monotonic() + 2
        while self._active() and time.monotonic() < deadline:
            time.sleep(0.02)
        remain = self._active()
        self.record.update(
            pid=self.p.pid,
            exit_code=self.p.returncode,
            timed_out=self.timed_out,
            active_before_cleanup=before,
            active_after_cleanup=remain,
        )
        if self.job:
            self.job.Close()
        if remain and not typ:
            raise RuntimeError("owned process tree did not exit")
        if self.timed_out:
            raise TimeoutError("one-shot invocation reached its deadline")
