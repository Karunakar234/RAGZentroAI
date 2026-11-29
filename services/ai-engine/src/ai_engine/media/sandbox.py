"""Run an external tool (tesseract, pdftoppm) on untrusted input with hard limits.

- no shell; arguments are a fixed list built by the server; input and output are temporary files
- CPU time, address space, output file size and open files are capped: a tiny Python launcher sets the
  limits with setrlimit and then exec()s the tool (no preexec_fn, which is unsafe in threaded processes)
- wall-clock timeout; minimal environment; stdin closed; output size bounded
"""

import os
import shutil
import subprocess
import sys
from dataclasses import dataclass

DEFAULT_TIMEOUT = 60.0
DEFAULT_MEMORY_MB = 1024
MAX_OUTPUT = 5 * 1024 * 1024


# argv: memory_bytes cpu_seconds file_bytes tool args...
LAUNCHER = """
import os, resource, sys
mem, cpu, fsize = (int(v) for v in sys.argv[1:4])
resource.setrlimit(resource.RLIMIT_AS, (mem, mem))
resource.setrlimit(resource.RLIMIT_CPU, (cpu, cpu))
resource.setrlimit(resource.RLIMIT_FSIZE, (fsize, fsize))
resource.setrlimit(resource.RLIMIT_NOFILE, (64, 64))
resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
os.execv(sys.argv[4], sys.argv[4:])
"""


class SandboxError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Limits:
    timeout: float = DEFAULT_TIMEOUT
    memory_mb: int = DEFAULT_MEMORY_MB
    cpu_seconds: int = 120
    file_mb: int = 200


def available(tool: str) -> bool:
    return shutil.which(tool) is not None


def run(args: list[str], cwd: str, limits: Limits = Limits()) -> bytes:
    exe = shutil.which(args[0])
    if exe is None:
        raise SandboxError("tool_missing")

    env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "OMP_THREAD_LIMIT": "1", "LC_ALL": "C.UTF-8"}
    if "TESSDATA_PREFIX" in os.environ:
        env["TESSDATA_PREFIX"] = os.environ["TESSDATA_PREFIX"]
    caps = [str(limits.memory_mb * 1024 * 1024), str(limits.cpu_seconds), str(limits.file_mb * 1024 * 1024)]
    try:
        proc = subprocess.run(  # noqa: S603 - fixed argument list, no shell
            [sys.executable, "-I", "-S", "-c", LAUNCHER, *caps, exe, *args[1:]],
            cwd=cwd,
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=limits.timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise SandboxError("timeout") from exc
    except OSError as exc:
        raise SandboxError("failed") from exc
    if proc.returncode != 0:
        raise SandboxError("failed")
    return proc.stdout[:MAX_OUTPUT]
