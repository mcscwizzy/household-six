"""Apply narrow Linux resource limits before replacing this process with a parser."""
import os
import resource
import sys


MEMORY_LIMIT = 384 * 1024 * 1024
OUTPUT_LIMIT = 1024 * 1024
DESCRIPTOR_LIMIT = 64
STACK_LIMIT = 16 * 1024 * 1024
PROCESS_LIMITS = {
    "pdf": {"RLIMIT_CPU": (5, 6)},
    "ocr": {"RLIMIT_CPU": (15, 17)},
}


def _set_limit(name, requested):
    limit = getattr(resource, name)
    _current_soft, current_hard = resource.getrlimit(limit)
    soft, hard = requested
    if current_hard != resource.RLIM_INFINITY:
        soft = min(soft, current_hard)
        hard = min(hard, current_hard)
    resource.setrlimit(limit, (soft, hard))


def exec_limited(kind, command):
    if kind not in PROCESS_LIMITS or not command or not os.path.isabs(command[0]):
        raise ValueError("invalid local extractor command")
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
    os.execve(command[0], command, os.environ)


def main(argv=None):
    arguments = list(sys.argv[1:] if argv is None else argv)
    if len(arguments) < 2:
        return 126
    try:
        exec_limited(arguments[0], arguments[1:])
    except (OSError, ValueError, resource.error):
        return 126
    return 126


if __name__ == "__main__":
    raise SystemExit(main())
