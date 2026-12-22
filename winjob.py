"""Ensure even Pi descendants die when the turn or bridge ends."""
import ctypes as c
from winfiles import K, N, P, require


class Limits(c.Structure):
    _fields_ = [("process_time", c.c_int64), ("job_time", c.c_int64),
                ("flags", c.c_uint32), ("min_ws", c.c_size_t), ("max_ws", c.c_size_t),
                ("active", c.c_uint32), ("affinity", c.c_size_t),
                ("priority", c.c_uint32), ("scheduling", c.c_uint32),
                ("io", c.c_uint64 * 6), ("memory", c.c_size_t * 4)]


def start(child):
    # CPython closes the initial thread handle. Resume the still-suspended
    # process only after the kernel has assigned the kill-on-close job.
    K.CreateJobObjectW.restype = P
    job = P(K.CreateJobObjectW(None, None))
    require(job)
    try:
        limits = Limits(flags=0x2000)
        require(K.SetInformationJobObject(job, 9, c.byref(limits), c.sizeof(limits)))
        process = P(int(child._handle))
        require(K.AssignProcessToJobObject(job, process))
        status = N.NtResumeProcess(process)
        if status < 0:
            raise c.WinError(N.RtlNtStatusToDosError(status))
        return job
    except BaseException:
        K.CloseHandle(job)
        raise
