"""Start the tracker (FastAPI backend and Vite dashboard) with one command.

Standard library only. Run it through run.bat or run.sh.
"""

import argparse
import http.client
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from collections.abc import Sequence
from pathlib import Path
from types import FrameType
from typing import Any

ROOT = Path(__file__).resolve().parent

HOST = "127.0.0.1"
API_PORT = 8000
WEB_PORT = 5173
API_HEALTH_URL = f"http://{HOST}:{API_PORT}/api/health"
WEB_URL = f"http://{HOST}:{WEB_PORT}"

STARTUP_TIMEOUT = 60.0
STOP_TIMEOUT = 10.0
# Ctrl+C reaches the children too; they get this long to shut down cleanly by themselves.
INTERRUPT_GRACE = 3.0
# How long a Ctrl+C may lag behind the death of a child that received it first.
SIGNAL_LAG = 0.5
POLL_INTERVAL = 0.2

CHECK_DATA_TIMEOUT = 120.0
CHECK_REQUEST_TIMEOUT = 30.0
EXPECTED_LOOPS = 9

# Never send requests for our own servers through an HTTP proxy from the environment.
_HTTP = urllib.request.build_opener(urllib.request.ProxyHandler({}))
_REQUEST_ERRORS = (OSError, http.client.HTTPException, ValueError)


class StartupError(Exception):
    """The servers could not be started, or one of them stopped."""


def _say(message: str) -> None:
    print(f"[run] {message}", flush=True)


def ensure_frontend_deps(root: Path) -> None:
    """Run `npm ci` if node_modules is missing, incomplete or older than the lock file."""
    frontend = root / "frontend"
    lock_file = frontend / "package-lock.json"
    # npm writes this last, so an interrupted install does not count as installed.
    installed = frontend / "node_modules" / ".package-lock.json"
    vite = frontend / "node_modules" / "vite" / "bin" / "vite.js"
    if not lock_file.is_file():
        raise StartupError(f"{lock_file} is missing")
    if installed.is_file() and vite.is_file() and installed.stat().st_mtime >= lock_file.stat().st_mtime:
        return

    npm = shutil.which("npm")
    if npm is None:
        raise StartupError("npm was not found on PATH. Install Node.js 22.12 or newer: https://nodejs.org/")
    _say("installing frontend dependencies (npm ci)...")
    # No stdin: on Ctrl+C, npm.cmd would otherwise wait at "Terminate batch job (Y/N)?".
    process = subprocess.Popen([npm, "ci"], cwd=frontend, stdin=subprocess.DEVNULL)
    try:
        # A sleep loop, because Popen.wait() cannot be interrupted on Windows.
        while process.poll() is None:
            time.sleep(POLL_INTERVAL)
    except KeyboardInterrupt:
        _wait_for_exit([process], INTERRUPT_GRACE)
        stop([process])
        raise
    if process.returncode != 0:
        raise StartupError(f"npm ci failed with exit code {process.returncode}")


def port_is_free(port: int) -> bool:
    """True if nothing is listening on 127.0.0.1:port and it can be bound."""
    # Connecting finds listeners on 0.0.0.0, which Windows lets a 127.0.0.1 bind overlap.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(0.5)
        if probe.connect_ex((HOST, port)) == 0:
            return False
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        if os.name != "nt":
            # Ignore TIME_WAIT leftovers. On Windows this option would allow stealing the port.
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind((HOST, port))
        except OSError:
            return False
    return True


def _require_free_ports() -> None:
    busy = [port for port in (API_PORT, WEB_PORT) if not port_is_free(port)]
    if busy:
        names = " and ".join(f"port {port}" for port in busy)
        raise StartupError(
            f"{names} already in use. Is the tracker already running? "
            "Stop whatever is listening there, then try again."
        )


def _exit_description(process: "subprocess.Popen[bytes]") -> str:
    args = process.args if isinstance(process.args, list) else [process.args]
    name = "backend (uvicorn)" if "uvicorn" in args else "frontend (Vite)"
    return f"the {name} exited with code {process.returncode}; see its output above"


def _ensure_running(procs: Sequence["subprocess.Popen[bytes]"]) -> None:
    for process in procs:
        if process.poll() is not None:
            raise StartupError(_exit_description(process))


def wait_for_http(url: str, timeout: float, procs: Sequence["subprocess.Popen[bytes]"]) -> None:
    """Wait until `url` answers 200, failing early if any of `procs` exits."""
    deadline = time.monotonic() + timeout
    while True:
        _ensure_running(procs)
        try:
            with _HTTP.open(url, timeout=2) as response:
                if response.status == 200:
                    return
        except _REQUEST_ERRORS:
            pass
        if time.monotonic() >= deadline:
            raise StartupError(f"{url} did not respond within {timeout:.0f} seconds")
        time.sleep(POLL_INTERVAL)


def _wait_for_exit(procs: Sequence["subprocess.Popen[bytes]"], timeout: float) -> None:
    deadline = time.monotonic() + timeout
    while any(process.poll() is None for process in procs) and time.monotonic() < deadline:
        time.sleep(POLL_INTERVAL)


def stop(procs: Sequence["subprocess.Popen[bytes]"]) -> None:
    """Terminate the processes, wait up to 10 seconds, then kill any that remain."""
    for process in procs:
        if process.poll() is None:
            process.terminate()
    _wait_for_exit(procs, STOP_TIMEOUT)
    for process in procs:
        if process.poll() is None:
            process.kill()
        process.wait()
        if process.stdin is not None:
            process.stdin.close()


def _request(path: str, method: str = "GET") -> bytes:
    request = urllib.request.Request(WEB_URL + path, method=method)
    with _HTTP.open(request, timeout=CHECK_REQUEST_TIMEOUT) as response:
        return response.read()


def _request_json(path: str, method: str = "GET") -> Any:
    return json.loads(_request(path, method))


def _expect(condition: bool, failure: str) -> None:
    if not condition:
        raise AssertionError(failure)


def _wait_for_games() -> dict[str, Any]:
    """The top game, once the live poll (or the existing database) has provided one."""
    deadline = time.monotonic() + CHECK_DATA_TIMEOUT
    reported = 0.0
    while True:
        body = _request_json("/api/games?view=all")
        if body["total"] >= 1:
            _say(f"{body['total']} games available")
            return body["items"][0]
        refresh = body["refresh"]
        if time.monotonic() >= deadline:
            raise AssertionError(
                f"/api/games?view=all still has no games after {CHECK_DATA_TIMEOUT:.0f} seconds "
                f"(refresh state: {refresh['state']}, last error: {refresh['last_error']})"
            )
        if time.monotonic() - reported >= 10:
            reported = time.monotonic()
            _say(f"waiting for the first games (refresh state: {refresh['state']}, phase: {refresh['phase']})")
        time.sleep(2)


def _refresh_twice() -> list[dict[str, Any]]:
    """Two POST /api/refresh calls released at the same moment."""
    barrier = threading.Barrier(2)
    results: list[dict[str, Any]] = []
    errors: list[Exception] = []

    def post() -> None:
        try:
            barrier.wait(timeout=CHECK_REQUEST_TIMEOUT)
            results.append(_request_json("/api/refresh", "POST"))
        except (*_REQUEST_ERRORS, threading.BrokenBarrierError) as exc:
            errors.append(exc)

    threads = [threading.Thread(target=post, daemon=True) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        while thread.is_alive():
            thread.join(POLL_INTERVAL)
    _expect(not errors and len(results) == 2, f"POST /api/refresh failed: {errors}")
    return results


def _run_assertions() -> None:
    _expect(b'<div id="root">' in _request("/"), '/ does not contain <div id="root">')
    _say("ok: / serves the dashboard")

    game = _wait_for_games()
    universe_id, root_place_id = game["universe_id"], game["root_place_id"]
    history = _request_json(f"/api/games/{universe_id}/history")
    _expect(len(history["points"]) >= 1, f"game {universe_id} has no history points")
    _expect(
        str(root_place_id) in game["roblox_url"],
        f"roblox_url {game['roblox_url']!r} does not contain root_place_id {root_place_id}",
    )
    _say(f"ok: top game {universe_id} has {len(history['points'])} history point(s) and a valid roblox_url")

    loops = _request_json("/api/gaps")["loops"]
    _expect(len(loops) == EXPECTED_LOOPS, f"/api/gaps returned {len(loops)} loops, expected {EXPECTED_LOOPS}")
    _say(f"ok: /api/gaps returns {EXPECTED_LOOPS} loops")

    results = _refresh_twice()
    _expect(
        not all(result["started"] for result in results),
        "two simultaneous POST /api/refresh calls both returned started: true",
    )
    outcomes = ", ".join(sorted(result["reason"] for result in results))
    _say(f"ok: simultaneous refreshes returned {outcomes}")


def check() -> bool:
    """Assert the running stack works end to end, through the Vite proxy."""
    try:
        _run_assertions()
    except AssertionError as exc:
        print(f"E2E CHECK FAILED: {exc}", flush=True)
        return False
    except (*_REQUEST_ERRORS, KeyError, IndexError, TypeError) as exc:
        print(f"E2E CHECK FAILED: {type(exc).__name__}: {exc}", flush=True)
        return False
    return True


def _start_servers(node: str, procs: list["subprocess.Popen[bytes]"]) -> None:
    """Start both servers, appending each to `procs` as soon as it exists."""
    environment = {**os.environ, "PYTHONUNBUFFERED": "1"}
    procs.append(
        subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "backend.main:app", "--host", HOST, "--port", str(API_PORT)],
            cwd=ROOT,
            env=environment,
            stdin=subprocess.DEVNULL,
        )
    )
    # Vite run directly, not through npm, so that stopping it leaves no orphaned Node process.
    # An open pipe as stdin keeps Vite from switching the console to raw mode (which would
    # swallow Ctrl+C), and closes if this process is killed, which makes Vite exit.
    procs.append(
        subprocess.Popen(
            [node, "node_modules/vite/bin/vite.js"],
            cwd=ROOT / "frontend",
            env=environment,
            stdin=subprocess.PIPE,
        )
    )


def _serve(args: argparse.Namespace, procs: list["subprocess.Popen[bytes]"]) -> bool:
    """Start everything, then run the check or wait. Returns False if the check failed."""
    node = shutil.which("node")
    if node is None:
        raise StartupError("node was not found on PATH. Install Node.js 22.12 or newer: https://nodejs.org/")
    _require_free_ports()
    ensure_frontend_deps(ROOT)
    _require_free_ports()  # npm ci takes long enough for another launch to get in

    _start_servers(node, procs)
    wait_for_http(API_HEALTH_URL, STARTUP_TIMEOUT, procs)
    wait_for_http(f"{WEB_URL}/", STARTUP_TIMEOUT, procs)
    _ensure_running(procs)
    _say(f"dashboard ready at {WEB_URL}/")

    if args.check:
        passed = check()
        _ensure_running(procs)
        return passed

    if not args.no_browser and not webbrowser.open(f"{WEB_URL}/"):
        _say("could not open a browser; open the address above yourself")
    _say("press Ctrl+C to stop")
    while True:
        _ensure_running(procs)
        time.sleep(POLL_INTERVAL)


def _interrupt(signum: int, frame: FrameType | None) -> None:
    raise KeyboardInterrupt


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="run", description="Run the Roblox Trend Tracker locally.")
    parser.add_argument("--no-browser", action="store_true", help="do not open the dashboard in a browser")
    parser.add_argument("--check", action="store_true", help="run an end-to-end check against live Roblox, then exit")
    args = parser.parse_args(argv)

    names = ("SIGINT", "SIGTERM", "SIGHUP", "SIGBREAK")
    signals = [getattr(signal, name) for name in names if hasattr(signal, name)]
    previous = {number: signal.signal(number, _interrupt) for number in signals}

    procs: list[subprocess.Popen[bytes]] = []
    passed = False
    interrupted = False
    failure: str | None = None
    try:
        try:
            passed = _serve(args, procs)
        except (StartupError, OSError) as exc:
            # A Ctrl+C also ends the children, possibly before it is delivered here.
            time.sleep(SIGNAL_LAG)
            failure = str(exc)
    except KeyboardInterrupt:
        interrupted = True
    finally:
        for number in signals:
            signal.signal(number, signal.SIG_IGN)  # a second Ctrl+C must not abort the cleanup
        if procs:
            _say("stopping servers...")
            if interrupted:
                _wait_for_exit(procs, INTERRUPT_GRACE)
            stop(procs)
        for number, handler in previous.items():
            signal.signal(number, signal.SIG_DFL if handler is None else handler)

    if failure is not None:
        _say(f"error: {failure}")
    if not args.check:
        return 0 if interrupted else 1

    if interrupted:
        failure = "interrupted"
    if procs:
        deadline = time.monotonic() + STOP_TIMEOUT
        ports = (API_PORT, WEB_PORT)
        while not all(port_is_free(port) for port in ports) and time.monotonic() < deadline:
            time.sleep(POLL_INTERVAL)
        busy = [port for port in ports if not port_is_free(port)]
        if busy:
            failure = failure or f"ports still in use after shutdown: {busy}"
        else:
            _say(f"ports {API_PORT} and {WEB_PORT} are free")
    if failure is not None:
        print(f"E2E CHECK FAILED: {failure}", flush=True)
        return 1
    if not passed:
        return 1  # check() has already printed the failing assertion
    print("E2E CHECK PASSED", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
