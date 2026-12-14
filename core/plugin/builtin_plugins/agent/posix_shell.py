import asyncio
import contextlib
import os
import signal
import subprocess
from pathlib import Path


def _decode(data: bytes) -> str:
    # Match the universal-newline text mode that subprocess.run() applied before.
    text = data.decode("utf-8", errors="replace")
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _kill_process_group(process: asyncio.subprocess.Process) -> None:
    # The shell is its own session leader, so its pid is the group id. The
    # group outlives the shell while any descendant is still running.
    with contextlib.suppress(OSError):
        os.killpg(process.pid, signal.SIGKILL)


async def run_posix_shell_command(
    command: str,
    timeout: int,
    env: dict[str, str],
    cwd: Path,
) -> subprocess.CompletedProcess[str]:
    """Run a foreground shell command and kill its whole process group on timeout.

    subprocess.run() only kills the shell on timeout and then waits for the
    output pipes to close, which never happens while a descendant still holds them.
    """
    process = await asyncio.create_subprocess_shell(
        command,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        cwd=cwd,
        env=env,
        start_new_session=True,
    )
    try:
        stdout, stderr = await asyncio.wait_for(process.communicate(), timeout)
    except asyncio.TimeoutError:
        _kill_process_group(process)
        await process.wait()
        raise subprocess.TimeoutExpired(command, timeout) from None
    except BaseException:
        _kill_process_group(process)
        raise
    return subprocess.CompletedProcess(
        command,
        process.returncode,
        _decode(stdout),
        _decode(stderr),
    )
