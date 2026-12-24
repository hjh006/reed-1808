"""POSIX, single-use, loopback-only demo launch and verification."""

import argparse
import asyncio
from contextlib import ExitStack
import os
from pathlib import Path
import signal
import socket
import subprocess as sp
import sys
from tempfile import TemporaryDirectory
import time
import urllib.request

sys.dont_write_bytecode = True
from bootstrap import generate, provision

ROOT = Path(__file__).resolve().parent
HOST = "127.0.0.1"
QUIET = dict(stdin=sp.DEVNULL, stdout=sp.DEVNULL, stderr=sp.DEVNULL)


def stop(proc, sig):
    if proc.poll() is None:
        proc.send_signal(sig)
        try:
            proc.wait(timeout=10)
        except sp.TimeoutExpired:
            proc.kill()
            proc.wait()


def wait_for(proc, check, limit=30):
    until = time.monotonic() + limit
    while proc.poll() is None and time.monotonic() < until:
        try:
            if check() and proc.poll() is None:
                return
        except (OSError, ValueError):
            pass
        time.sleep(0.12)
    raise RuntimeError("Process exited or readiness timed out")


def ports(api):
    with ExitStack() as stack:
        result = []
        for port in (api, 0, 0):
            sock = stack.enter_context(socket.socket())
            sock.bind((HOST, port))
            result.append(sock.getsockname()[1])
        return result


def run():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("serve", "verify"))
    parser.add_argument("--port", default=8198, type=int)
    args = parser.parse_args()
    if os.geteuid() == 0 or not 1024 <= args.port <= 65535:
        parser.error("Run as a non-root user with an unprivileged API port")
    pg = Path(os.getenv("PG_BIN", "."))
    valkey = Path(os.getenv("VALKEY_BIN", "."))
    for path in (pg / "initdb", pg / "postgres", pg / "pg_ctl", valkey):
        if not path.is_absolute() or not path.is_file() or not os.access(path, os.X_OK):
            parser.error("Set PG_BIN to an absolute PG16 bin directory and VALKEY_BIN to valkey-server")
    os.umask(0o077)
    stage = "port reservation"
    try:
        api, db, cache = ports(args.port)
        with TemporaryDirectory(prefix="reed-", dir="/tmp") as temp, ExitStack() as stack:
            work = Path(temp)
            data = work / "data"
            app_file, admin_file, cache_file = (
                work / n for n in ("settings.json", "db.pass", "valkey.conf")
            )
            generate(app_file, admin_file, cache_file, db, cache, api)
            env = {
                k: os.environ[k]
                for k in ("PATH", "LD_LIBRARY_PATH", "REED_PRIMARY", "REED_BACKUP", "REED_BASE_URL")
                if k in os.environ
            }
            env.update(
                HOME=temp,
                TMPDIR=temp,
                LANG="C.UTF-8",
                PYTHONUTF8="1",
                PYTHONDONTWRITEBYTECODE="1",
                PYTHONNOUSERSITE="1",
            )
            stage = "PostgreSQL 16 version"
            version = sp.check_output(
                [pg / "postgres", "--version"], env=env, timeout=10, stderr=sp.DEVNULL
            )
            if b" 16." not in version:
                raise RuntimeError("Expected PG16")
            stage = "initdb"
            sp.run(
                [
                    pg / "initdb",
                    "-D",
                    data,
                    "-U",
                    "postgres",
                    "-E",
                    "UTF8",
                    "--locale=C",
                    "--auth-local=scram-sha-256",
                    "--auth-host=scram-sha-256",
                    f"--pwfile={admin_file}",
                ],
                check=True,
                cwd=work,
                timeout=45,
                env=env,
                **QUIET,
            )

            def spawn(argv, cwd, proc_env, sig=signal.SIGTERM):
                proc = sp.Popen(argv, cwd=cwd, env=proc_env, start_new_session=True, **QUIET)
                stack.callback(stop, proc, sig)
                return proc

            stage = "PostgreSQL startup"
            server = spawn(
                [
                    pg / "postgres",
                    "-D",
                    data,
                    "-h",
                    HOST,
                    "-c",
                    "unix_socket_directories=",
                    "-p",
                    str(db),
                    "-c",
                    "log_statement=none",
                    "-c",
                    "log_min_error_statement=panic",
                ],
                work,
                env,
                signal.SIGINT,
            )
            wait_for(server, lambda: (data / "postmaster.pid").read_text().strip().endswith("ready"))
            stage = "pgvector and restricted application role"
            asyncio.run(provision(app_file, admin_file))
            admin_file.unlink()
            stage = "Valkey startup"
            val = spawn([valkey, cache_file], work, env)

            def cache_ready():
                with socket.create_connection((HOST, cache), timeout=1) as client:
                    client.sendall(b"PING\r\n")
                    return client.recv(256).startswith(b"-NOAUTH")

            wait_for(val, cache_ready)
            stage = "API health"
            env.update(REED_DEMO="synthetic-only", REED_FIXTURES="1", REED_SETTINGS=str(app_file))
            web = spawn(
                [
                    sys.executable,
                    "-B",
                    "-m",
                    "uvicorn",
                    "service.main:app",
                    "--host",
                    HOST,
                    "--port",
                    str(api),
                    "--workers",
                    "1",
                    "--no-access-log",
                ],
                ROOT,
                env,
            )
            url = f"http://{HOST}:{api}/api/v1/health"
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

            def health():
                with opener.open(url, timeout=2) as response:
                    return response.status == 200 and response.geturl() == url

            wait_for(web, health, 60)
            print(f"Isolated demo ready: {url}", flush=True)
            if args.mode == "serve":
                return web.wait()
            stage = "verify.py"
            check = sp.Popen(
                [sys.executable, "-B", "verify.py"], cwd=ROOT, env=env, start_new_session=True
            )
            stack.callback(stop, check, signal.SIGTERM)
            return check.wait(timeout=360)
    except Exception as exc:
        print(f"Stopped during {stage} ({type(exc).__name__})", file=sys.stderr)
        return 1


def interrupt(*_):
    raise KeyboardInterrupt


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, interrupt)
    try:
        sys.exit(run())
    except KeyboardInterrupt:
        sys.exit(130)
