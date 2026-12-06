"""Restrict local document parsers before replacing this process with one."""
import ctypes
import errno
import os
import platform
import resource
import stat
import sys


MEMORY_LIMIT = 384 * 1024 * 1024
OUTPUT_LIMIT = 1024 * 1024
DESCRIPTOR_LIMIT = 64
STACK_LIMIT = 16 * 1024 * 1024
PROCESS_LIMITS = {
    "pdf": {"RLIMIT_CPU": (5, 6)},
    "ocr": {"RLIMIT_CPU": (15, 17)},
}

_LANDLOCK_CREATE_RULESET = 444
_LANDLOCK_ADD_RULE = 445
_LANDLOCK_RESTRICT_SELF = 446
_LANDLOCK_RULE_PATH_BENEATH = 1
_LANDLOCK_CREATE_RULESET_VERSION = 1
_LANDLOCK_ACCESS_EXECUTE = 1 << 0
_LANDLOCK_ACCESS_READ_FILE = 1 << 2
_LANDLOCK_ACCESS_READ_DIR = 1 << 3
_LANDLOCK_ACCESS_FS_BASE = (1 << 13) - 1
_LANDLOCK_ACCESS_FS_REFER = 1 << 13
_LANDLOCK_ACCESS_FS_TRUNCATE = 1 << 14
_LANDLOCK_ACCESS_FS_IOCTL_DEV = 1 << 15

_PR_SET_NO_NEW_PRIVS = 38
_PR_SET_SECCOMP = 22
_SECCOMP_MODE_FILTER = 2
_SECCOMP_RET_KILL_PROCESS = 0x80000000
_SECCOMP_RET_ERRNO = 0x00050000
_SECCOMP_RET_ALLOW = 0x7FFF0000
_BPF_LD_W_ABS = 0x20
_BPF_JMP_JEQ_K = 0x15
_BPF_JMP_JGE_K = 0x35
_BPF_RET_K = 0x06
_AUDIT_ARCH = {"x86_64": 0xC000003E, "aarch64": 0xC00000B7}
_X32_SYSCALL_BIT = 0x40000000
_DENIED_SYSCALLS = {
    "x86_64": {
        "socket": 41, "connect": 42, "accept": 43, "sendto": 44, "recvfrom": 45,
        "sendmsg": 46, "recvmsg": 47, "shutdown": 48, "bind": 49, "listen": 50,
        "getsockname": 51, "getpeername": 52, "socketpair": 53, "setsockopt": 54,
        "getsockopt": 55, "accept4": 288, "recvmmsg": 299, "sendmmsg": 307,
        "io_uring_setup": 425, "io_uring_enter": 426, "io_uring_register": 427,
        "kill": 62, "rt_sigqueueinfo": 129, "ptrace": 101,
        "process_vm_readv": 310, "process_vm_writev": 311,
        "tkill": 200, "tgkill": 234, "rt_tgsigqueueinfo": 297,
        "process_madvise": 440, "process_mrelease": 448, "pidfd_send_signal": 424,
        "pidfd_open": 434, "pidfd_getfd": 438, "setns": 308, "unshare": 272,
        "setpgid": 109, "setsid": 112,
        "userfaultfd": 323, "perf_event_open": 298, "kcmp": 312,
        "open_by_handle_at": 304, "name_to_handle_at": 303, "mount": 165,
        "umount2": 166, "pivot_root": 155, "bpf": 321, "keyctl": 250,
    },
    "aarch64": {
        "socket": 198, "socketpair": 199, "bind": 200, "listen": 201, "accept": 202,
        "connect": 203, "getsockname": 204, "getpeername": 205, "sendto": 206,
        "recvfrom": 207, "setsockopt": 208, "getsockopt": 209, "shutdown": 210,
        "sendmsg": 211, "recvmsg": 212, "accept4": 242, "recvmmsg": 243,
        "sendmmsg": 269, "io_uring_setup": 425, "io_uring_enter": 426,
        "io_uring_register": 427, "ptrace": 117, "process_vm_readv": 270,
        "process_vm_writev": 271, "open_by_handle_at": 265, "name_to_handle_at": 264,
        "kill": 129, "tkill": 130, "tgkill": 131, "rt_sigqueueinfo": 138,
        "rt_tgsigqueueinfo": 240,
        "process_madvise": 440, "process_mrelease": 448, "pidfd_send_signal": 424,
        "pidfd_open": 434, "pidfd_getfd": 438, "setns": 268, "unshare": 97,
        "setpgid": 154, "setsid": 157,
        "userfaultfd": 282, "perf_event_open": 241, "kcmp": 272,
        "mount": 40, "umount2": 39, "pivot_root": 41, "bpf": 280, "keyctl": 219,
    },
}


class _LandlockRulesetAttr(ctypes.Structure):
    _fields_ = [("handled_access_fs", ctypes.c_uint64)]


class _LandlockPathBeneathAttr(ctypes.Structure):
    _fields_ = [("allowed_access", ctypes.c_uint64), ("parent_fd", ctypes.c_int32)]


class _SockFilter(ctypes.Structure):
    _fields_ = [
        ("code", ctypes.c_uint16),
        ("jt", ctypes.c_uint8),
        ("jf", ctypes.c_uint8),
        ("k", ctypes.c_uint32),
    ]


class _SockFprog(ctypes.Structure):
    _fields_ = [("len", ctypes.c_uint16), ("filter", ctypes.POINTER(_SockFilter))]


def _set_limit(name, requested):
    limit = getattr(resource, name)
    _current_soft, current_hard = resource.getrlimit(limit)
    soft, hard = requested
    if current_hard != resource.RLIM_INFINITY:
        soft = min(soft, current_hard)
        hard = min(hard, current_hard)
    resource.setrlimit(limit, (soft, hard))


def _denied_syscall_numbers():
    """Return network, process-isolation and privilege-sensitive denied syscalls."""
    if not sys.platform.startswith("linux"):
        raise OSError(errno.ENOSYS, "document parser sandbox is unavailable outside Linux")
    machine = platform.machine().lower()
    if machine not in _DENIED_SYSCALLS:
        raise OSError(errno.ENOSYS, "document parser sandbox is unavailable on this architecture")
    return _DENIED_SYSCALLS[machine]


def _syscall(number, *arguments):
    libc = ctypes.CDLL(None, use_errno=True)
    libc.syscall.restype = ctypes.c_long
    result = libc.syscall(ctypes.c_long(number), *arguments)
    if result < 0:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error))
    return result


def _landlock_abi_version():
    if not sys.platform.startswith("linux"):
        raise OSError(errno.ENOSYS, "document parser sandbox is unavailable outside Linux")
    return _syscall(
        _LANDLOCK_CREATE_RULESET, None, ctypes.c_size_t(0),
        ctypes.c_uint(_LANDLOCK_CREATE_RULESET_VERSION),
    )


def _landlock_access_mask(abi_version):
    mask = _LANDLOCK_ACCESS_FS_BASE
    if abi_version >= 2:
        mask |= _LANDLOCK_ACCESS_FS_REFER
    if abi_version >= 3:
        mask |= _LANDLOCK_ACCESS_FS_TRUNCATE
    if abi_version >= 5:
        mask |= _LANDLOCK_ACCESS_FS_IOCTL_DEV
    return mask


def _add_path_rule(ruleset_fd, path, allowed_access):
    flags = getattr(os, "O_PATH", 0) | getattr(os, "O_CLOEXEC", 0)
    if not flags:
        raise OSError(errno.ENOSYS, "document parser sandbox is unavailable")
    path_fd = os.open(path, flags)
    try:
        rule = _LandlockPathBeneathAttr(allowed_access, path_fd)
        _syscall(
            _LANDLOCK_ADD_RULE, ctypes.c_int(ruleset_fd),
            ctypes.c_int(_LANDLOCK_RULE_PATH_BENEATH), ctypes.byref(rule),
            ctypes.c_uint(0),
        )
    finally:
        os.close(path_fd)


def _restrict_filesystem(command, read_paths):
    abi_version = _landlock_abi_version()
    if abi_version < 1:
        raise OSError(errno.ENOSYS, "document parser sandbox is unavailable")

    executable = os.path.realpath(command[0])
    if not executable.startswith("/usr/"):
        raise ValueError("document parser executable must come from the system image")
    for path in read_paths:
        resolved = os.path.realpath(path)
        if not os.path.isabs(path) or not stat.S_ISREG(os.stat(resolved).st_mode):
            raise ValueError("document parser inputs must be regular absolute files")

    libc = ctypes.CDLL(None, use_errno=True)
    libc.prctl.argtypes = [
        ctypes.c_int, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_ulong,
    ]
    libc.prctl.restype = ctypes.c_int
    if libc.prctl(_PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) != 0:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error))

    handled_access = _landlock_access_mask(abi_version)
    ruleset_attr = _LandlockRulesetAttr(handled_access)
    ruleset_fd = _syscall(
        _LANDLOCK_CREATE_RULESET, ctypes.byref(ruleset_attr),
        ctypes.c_size_t(ctypes.sizeof(ruleset_attr)), ctypes.c_uint(0),
    )
    try:
        read_system = _LANDLOCK_ACCESS_EXECUTE | _LANDLOCK_ACCESS_READ_FILE | _LANDLOCK_ACCESS_READ_DIR
        for path in ("/usr", "/lib", "/lib64", "/etc"):
            if os.path.exists(path):
                _add_path_rule(ruleset_fd, path, read_system)
        for path in read_paths:
            _add_path_rule(ruleset_fd, os.path.realpath(path), _LANDLOCK_ACCESS_READ_FILE)
        _syscall(
            _LANDLOCK_RESTRICT_SELF, ctypes.c_int(ruleset_fd), ctypes.c_uint(0),
        )
    finally:
        os.close(ruleset_fd)


def _seccomp_filter():
    machine = platform.machine().lower()
    arch = _AUDIT_ARCH.get(machine)
    if arch is None:
        raise OSError(errno.ENOSYS, "document parser sandbox is unavailable on this architecture")
    blocked = sorted(set(_denied_syscall_numbers().values()))
    instructions = [
        _SockFilter(_BPF_LD_W_ABS, 0, 0, 4),
        _SockFilter(_BPF_JMP_JEQ_K, 1, 0, arch),
        _SockFilter(_BPF_RET_K, 0, 0, _SECCOMP_RET_KILL_PROCESS),
        _SockFilter(_BPF_LD_W_ABS, 0, 0, 0),
        _SockFilter(_BPF_JMP_JGE_K, 0, 1, _X32_SYSCALL_BIT),
        _SockFilter(_BPF_RET_K, 0, 0, _SECCOMP_RET_KILL_PROCESS),
    ]
    for number in blocked:
        instructions.extend((
            _SockFilter(_BPF_JMP_JEQ_K, 0, 1, number),
            _SockFilter(_BPF_RET_K, 0, 0, _SECCOMP_RET_ERRNO | errno.EPERM),
        ))
    instructions.append(_SockFilter(_BPF_RET_K, 0, 0, _SECCOMP_RET_ALLOW))
    return (_SockFilter * len(instructions))(*instructions)


def _restrict_syscalls():
    filters = _seccomp_filter()
    program = _SockFprog(len(filters), ctypes.cast(filters, ctypes.POINTER(_SockFilter)))
    libc = ctypes.CDLL(None, use_errno=True)
    libc.prctl.argtypes = [
        ctypes.c_int, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_ulong,
    ]
    libc.prctl.restype = ctypes.c_int
    if libc.prctl(
        _PR_SET_SECCOMP, _SECCOMP_MODE_FILTER, ctypes.addressof(program), 0, 0,
    ) != 0:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error))


def exec_limited(kind, command, *, read_paths=()):
    if kind not in PROCESS_LIMITS or not command or not os.path.isabs(command[0]):
        raise ValueError("invalid local extractor command")
    if any(not isinstance(path, str) or not os.path.isabs(path) for path in read_paths):
        raise ValueError("invalid local extractor input")
    limits = {
        "RLIMIT_AS": (MEMORY_LIMIT, MEMORY_LIMIT),
        "RLIMIT_FSIZE": (OUTPUT_LIMIT, OUTPUT_LIMIT),
        "RLIMIT_NOFILE": (DESCRIPTOR_LIMIT, DESCRIPTOR_LIMIT),
        "RLIMIT_STACK": (STACK_LIMIT, STACK_LIMIT),
        "RLIMIT_CORE": (0, 0),
        **PROCESS_LIMITS[kind],
    }
    for name, value in limits.items():
        _set_limit(name, value)
    _restrict_filesystem(command, read_paths)
    _restrict_syscalls()
    executable = os.path.realpath(command[0])
    os.execve(executable, [executable, *command[1:]], os.environ)


def main(argv=None):
    arguments = list(sys.argv[1:] if argv is None else argv)
    if len(arguments) < 2:
        return 126
    kind = arguments.pop(0)
    read_paths = []
    while arguments and arguments[0] == "--read-path":
        if len(arguments) < 3:
            return 126
        arguments.pop(0)
        read_paths.append(arguments.pop(0))
    try:
        exec_limited(kind, arguments, read_paths=read_paths)
    except (OSError, ValueError, resource.error, TypeError):
        return 126
    return 126


if __name__ == "__main__":
    raise SystemExit(main())
