import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

SCRIPT = textwrap.dedent("""
    import asyncio
    import sys
    import time
    from core.child import _run_launcher

    mode = sys.argv[1]

    async def resist_cancellation():
        while True:
            try:
                await asyncio.sleep(60)
            except asyncio.CancelledError:
                pass

    class Launcher:
        async def start(self, *, on_failure):
            if mode == "success":
                await asyncio.sleep(0.7)
                return
            on_failure()
            print("failure deadline armed", flush=True)
            if mode == "rearm":
                await asyncio.sleep(0.3)
                on_failure()
                await asyncio.sleep(0.3)
            if mode == "cleanup":
                await resist_cancellation()
            if mode == "blocked_loop":
                time.sleep(60)
            if mode == "pending_task":
                asyncio.create_task(resist_cancellation())
                await asyncio.sleep(0)
            if mode == "executor":
                asyncio.create_task(asyncio.to_thread(time.sleep, 60))
                await asyncio.sleep(0.05)
            raise RuntimeError("original failure")

    launcher = Launcher()
    if mode == "launcher":
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, Mock
        import core.launcher as module
        import core.utils.dist_checker as dist

        async def initialize(**kwargs):
            raise RuntimeError("original failure")

        module.KiraLifecycle = lambda **kwargs: SimpleNamespace(
            init_and_run_system=initialize, stop=resist_cancellation
        )
        module.KiraWebUI = lambda **kwargs: SimpleNamespace(
            run=AsyncMock(), access_token="test-token", access_token_generated=False
        )
        module.Statistics = Mock()
        module._load_webui_config = lambda: {}
        dist.ensure_dist = AsyncMock()
        launcher = module.KiraLauncher()

    try:
        _run_launcher(launcher)
    except RuntimeError as error:
        print(str(error), flush=True)
        time.sleep(0.7)
        print("deadline cancelled", flush=True)
        sys.exit(3)
""")


@pytest.mark.parametrize(
    "mode",
    [
        "cleanup",
        "blocked_loop",
        "pending_task",
        "executor",
        "rearm",
        "launcher",
        "complete",
        "success",
    ],
)
def test_child_failure_deadline_covers_cleanup_and_event_loop_teardown(mode):
    env = {**os.environ, "KIRA_STOP_GRACE": "0.5"}
    process = subprocess.Popen(
        [sys.executable, "-B", "-u", "-c", SCRIPT, mode],
        cwd=Path(__file__).resolve().parents[1],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    )
    try:
        stdout, stderr = process.communicate(timeout=10)
    finally:
        if process.poll() is None:
            process.kill()
            process.communicate()
    if mode in ("complete", "success"):
        assert process.returncode == (3 if mode == "complete" else 0), (stdout, stderr)
        assert "Timeout" not in stderr
        if mode == "complete":
            assert "original failure" in stdout
            assert "deadline cancelled" in stdout
    else:
        assert process.returncode == 1, (stdout, stderr)
        assert "allowing 0.5s total for cleanup" in stderr
        assert "Timeout" in stderr
