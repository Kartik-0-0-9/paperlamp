"""Locks the drawing process down before it reads anything an AI wrote.

The AI never gets to run code in this app: it only fills in a description, and our own code
draws it. This is the second lock. Once shut_in() has run, the process:
  * cannot open a network connection or start another program (seccomp)
  * can read only system libraries, this app's code and its own work folder (Landlock)
  * can write only to its own work folder
  * is stopped if it uses too much memory, time or disk
It needs no root rights. Linux 5.13 or newer has Landlock; Ubuntu 22.04 and later are fine.
Only the standard library is used here, because this runs before anything else is imported.
"""
import ctypes
import os
import platform
import resource
import struct
import sys

libc = ctypes.CDLL(None, use_errno=True)
_CREATE, _ADD, _RESTRICT = 444, 445, 446
_PR_NO_NEW_PRIVS, _PR_SET_SECCOMP = 38, 22

READ = (1 << 2) | (1 << 3)               # read files, list folders
READ_FILE = 1 << 2


def landlock_version() -> int:
    v = libc.syscall(_CREATE, None, 0, 1)
    return v if v > 0 else 0


def _all_fs(abi: int) -> int:
    bits = 13 + (abi >= 2) + (abi >= 3)
    return (1 << bits) - 1


def _landlock(read, write) -> bool:
    abi = landlock_version()
    if not abi:
        return False
    fs = _all_fs(abi)
    if abi >= 6:
        attr = struct.pack("QQQ", fs, 3, 3)          # files, TCP, and signals/sockets to other processes
    elif abi >= 4:
        attr = struct.pack("QQ", fs, 3)
    else:
        attr = struct.pack("Q", fs)
    rs = libc.syscall(_CREATE, attr, len(attr), 0)
    if rs < 0:
        return False
    for paths, rights in ((read, READ), (write, fs & ~(1 | (1 << 6) | (1 << 9) | (1 << 10) | (1 << 11) | (1 << 12)))):
        for p in paths:
            try:
                fd = os.open(p, os.O_PATH | os.O_CLOEXEC)
            except OSError:
                continue
            allow = rights if os.path.isdir(p) else rights & (READ_FILE | (1 << 1) | (1 << 14 if abi >= 3 else 0))
            rule = struct.pack("=Qi", allow, fd)
            r = libc.syscall(_ADD, rs, 1, rule, 0)
            os.close(fd)
            if r != 0:
                return False
    ok = libc.syscall(_RESTRICT, rs, 0) == 0
    os.close(rs)
    return ok


def _seccomp() -> bool:
    arch = {"x86_64": (0xC000003E, (41, 42, 53, 59, 322, 101, 310, 311, 425)),
            "aarch64": (0xC00000B7, (198, 203, 199, 221, 281, 117, 270, 271, 425))}.get(platform.machine())
    if not arch:
        return False
    audit, blocked = arch   # socket, connect, socketpair, execve, execveat, ptrace, process_vm_*, io_uring_setup

    def ins(code, jt, jf, k):
        return struct.pack("HBBI", code, jt, jf, k)
    LD, JEQ, JGE, RET = 0x20, 0x15, 0x35, 0x06
    ERR = 0x00050000 | 1    # EPERM
    prog = [ins(LD, 0, 0, 4), ins(JEQ, 1, 0, audit), ins(RET, 0, 0, 0x80000000), ins(LD, 0, 0, 0)]
    if platform.machine() == "x86_64":
        prog.append(ins(JGE, 0, 1, 0x40000000))
        prog.append(ins(RET, 0, 0, ERR))
    for n in blocked:
        prog.append(ins(JEQ, 0, 1, n))
        prog.append(ins(RET, 0, 0, ERR))
    prog.append(ins(RET, 0, 0, 0x7FFF0000))
    raw = b"".join(prog)
    buf = ctypes.create_string_buffer(raw, len(raw))

    class Fprog(ctypes.Structure):
        _fields_ = [("len", ctypes.c_ushort), ("filter", ctypes.c_void_p)]
    fp = Fprog(len(prog), ctypes.cast(buf, ctypes.c_void_p))
    return libc.prctl(_PR_SET_SECCOMP, 2, ctypes.byref(fp), 0, 0) == 0


def shut_in(read, write, mem_gb=3.0, cpu_s=1800, file_mb=600) -> dict:
    """Give up rights for good. Returns which locks closed; the caller decides whether that is enough."""
    for what, v in ((resource.RLIMIT_AS, int(mem_gb * 2 ** 30)), (resource.RLIMIT_CPU, cpu_s),
                    (resource.RLIMIT_FSIZE, file_mb * 2 ** 20), (resource.RLIMIT_CORE, 0), (resource.RLIMIT_NOFILE, 256)):
        hard = resource.getrlimit(what)[1]
        v = v if hard == resource.RLIM_INFINITY else min(v, hard)
        resource.setrlimit(what, (v, v))
    libc.prctl(_PR_NO_NEW_PRIVS, 1, 0, 0, 0)
    system = ["/usr", "/lib", "/lib64", "/lib32", "/bin", "/etc/fonts", "/etc/ld.so.cache", "/etc/ld.so.preload", "/etc/localtime",
              "/dev/null", "/dev/urandom", "/dev/random", "/dev/zero", "/proc/self", "/proc/cpuinfo", "/proc/meminfo", "/sys/devices/system/cpu"]
    pythons = {sys.prefix, sys.base_prefix, os.path.dirname(os.path.realpath(sys.executable))}
    libs = [p for p in os.environ.get("LD_LIBRARY_PATH", "").split(":") if p]
    return {"files": _landlock(system + sorted(pythons) + libs + list(read), list(write)), "network": _seccomp()}
