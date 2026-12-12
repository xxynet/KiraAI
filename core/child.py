"""Child-process bootstrap: what `main.py --_child` runs.

The supervisor (core/supervisor.py) spawns main.py with --_child; this module
installs the child's signal handling, prepares the data directories, and hands
over to KiraLauncher.
"""

import argparse
import asyncio
import contextlib
import faulthandler
import os
import signal

kira_logo = r"""
      _  ___              _    ___ 
     | |/ (_)_ __ __ _   / \  |_ _|
     | ' /| | '__/ _` | / _ \  | | 
     | . \| | | | (_| |/ ___ \ | | 
     |_|\_\_|_|  \__,_/_/   \_\___|
"""


def _install_child_signal_handlers() -> None:
    """Turn stop signals into the same shutdown path as Ctrl+C.

    Python's default SIGTERM disposition ends the process outright. uvicorn
    replaces these handlers while serving and, once the HTTP server has drained,
    restores the previous ones and re-raises every captured signal
    (uvicorn.server.Server.capture_signals). With the default handler restored
    that re-raise kills the process before KiraLauncher reaches
    `lifecycle.stop()`; with the handler below it surfaces as a
    KeyboardInterrupt, which the launcher already handles gracefully.

    The handler fires once on purpose: a duplicate signal (uvicorn re-raising,
    or the supervisor forwarding the same stop) must not abort a shutdown that
    is already in progress. A second Ctrl+C reaching the supervisor escalates to
    an immediate kill instead.
    """
    fired = False

    def _on_stop(sig, frame):
        nonlocal fired
        if fired:
            return
        fired = True
        raise KeyboardInterrupt

    for name in ("SIGTERM", "SIGINT", "SIGBREAK"):
        sig = getattr(signal, name, None)
        if sig is None:
            continue
        with contextlib.suppress(ValueError, OSError):
            signal.signal(sig, _on_stop)


def _run_launcher(launcher) -> None:
    """Keep a fatal-error deadline armed through asyncio and executor teardown."""
    from core.logging_manager import get_logger

    from .supervisor import STOP_GRACE_SECONDS

    logger = get_logger("launcher", "blue")
    armed = False

    def arm_failure_exit() -> None:
        nonlocal armed
        if not armed:
            # The native watchdog also works if the event loop or logging blocks.
            faulthandler.dump_traceback_later(STOP_GRACE_SECONDS, exit=True)
            armed = True
            logger.error(
                "KiraAI failed; allowing %.1fs total for cleanup. On timeout, "
                "thread stacks will be written to stderr and the process will exit "
                "with code 1 even if cleanup is incomplete.",
                STOP_GRACE_SECONDS,
            )

    async def start() -> None:
        try:
            await launcher.start(on_failure=arm_failure_exit)
        except Exception:
            # Preparation can fail before the launcher's task-cleanup handler exists.
            arm_failure_exit()
            raise

    try:
        with contextlib.suppress(KeyboardInterrupt):
            asyncio.run(start())
    finally:
        # asyncio.run() has now joined pending tasks and the default executor.
        if armed:
            faulthandler.cancel_dump_traceback_later()


def run_child(args: argparse.Namespace) -> None:
    """Run the actual application (called in the child process)."""
    _install_child_signal_handlers()

    if args.env:
        os.environ["KIRA_ENV"] = args.env
    if args.telemetry_server:
        os.environ["KIRA_TELEMETRY_SERVER"] = args.telemetry_server

    from core.utils.path_utils import get_data_path, init_paths

    init_paths(data_dir=args.data_dir, webui_dir=args.webui_dir)

    for folder in [
        "config",
        "memory",
        "plugins",
        "files",
        "temp",
        "sticker",
        "skills",
        "workspaces",
    ]:
        os.makedirs(get_data_path() / folder, exist_ok=True)

    from core.logging_manager import get_logger

    logger = get_logger("launcher", "blue")

    for logo_line in kira_logo.split("\n"):
        logger.info(logo_line)

    logger.info(f"Working dir: {os.getcwd()}")
    if args.data_dir:
        logger.info(f"Using data dir override: {args.data_dir}")
    if args.webui_dir:
        logger.info(f"Using webui dir override: {args.webui_dir}")
    if args.disable_webui_auth:
        logger.info("WebUI authentication disabled")

    from core.version import record_startup_version

    try:
        record_startup_version()
    except (OSError, ValueError):
        logger.exception("Failed to record KiraAI startup version")

    from core.launcher import KiraLauncher

    launcher = KiraLauncher(
        ignore_webui_version_check=args.ignore_webui_version_check,
        disable_webui_auth=args.disable_webui_auth,
    )

    _run_launcher(launcher)
