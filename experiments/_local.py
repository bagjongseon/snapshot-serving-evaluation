"""Shared, fail-closed runner for the two local Snapshot checks."""
import argparse
import hashlib
import importlib.abc
import importlib.metadata
import importlib.util
import json
import logging
import os
import platform
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from socketserver import TCPServer
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
HOST = "127.0.0.1"
MODULES = (
    "__init__ ad_drawing ad_templates audience_answer composition config draft "
    "errors image_editor image_prompt image_validation layout photo_correction "
    "planning planning_fields service_answer services turn_fake turn_types vllm"
).split()
SOURCE_SHA = "30723053f4aac585bb7ee83865d67c8887899ff0d24cf59fae850d1938dc3817"
STUB_SHA = "fd99996c5dfd77faa57a0765807f5316d51d550837dee5e27804c016907f7784"


class CheckError(Exception):
    """Safe to report without request payloads or local paths."""


def require(ok, message):
    if not ok:
        raise CheckError(message)


def local_path(path):
    require(not str(path).startswith(("//", "\\\\")), "Network paths are not allowed")
    resolved = path.resolve()
    require(not str(resolved).startswith(("//", "\\\\")), "Use a local directory")
    return resolved


def verified_files(base, names, expected):
    digest = hashlib.sha256()
    files = {}
    for name in names:
        path = (base / name).resolve()
        require(path.is_relative_to(base) and path.is_file(), f"Missing or unsafe file: {name}")
        data = path.read_bytes().replace(b"\r\n", b"\n")
        digest.update(hashlib.sha256(data).digest())
        if name.endswith(".py"):
            module = name[:-3].replace("/", ".").removesuffix(".__init__")
            files[module] = (path, data)
    require(digest.hexdigest() == expected, f"Unreviewed source or stub revision: {names[0]}")
    return files


class ReviewedModules(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    """Load only checked bytes; never add a team directory to sys.path."""
    def __init__(self, files):
        self.files = files

    def find_spec(self, fullname, path=None, target=None):
        if fullname in self.files:
            return importlib.util.spec_from_loader(fullname, self, is_package=fullname == "v2")
        if fullname.startswith("v2."):
            raise CheckError("Unreviewed V2 import")
        return None

    def exec_module(self, module):
        path, data = self.files[module.__name__]
        module.__file__ = str(path)
        exec(compile(data, str(path), "exec"), module.__dict__)


def packages():
    versions = {}
    problems = []
    for line in (ROOT / "requirements.lock").read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        name, version = line.split("==")
        try:
            versions[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            versions[name] = "missing"
        if versions[name] != version:
            problems.append(line)
    require(not problems, "Missing or mismatched dependencies: " + ", ".join(problems))
    require(sys.version_info[:2] == (3, 12) and sys.prefix != sys.base_prefix,
            "Use a Python 3.12 virtual environment")
    return versions


def restrict_network():
    for name in list(os.environ):
        if name.upper() not in {"SYSTEMROOT", "WINDIR", "TEMP", "TMP", "PATH", "COMSPEC"}:
            del os.environ[name]
    os.environ.update(NO_PROXY="*", OPENAI_BASE_URL=f"http://{HOST}:1/v1",
                      VLLM_BASE_URL=f"http://{HOST}:1/v1")
    target = set()
    blocked = []

    def audit(event, args):
        if ((event == "socket.getaddrinfo" and args[0] != HOST)
                or (event in {"socket.connect", "socket.sendto"} and args[1] not in target)
                or (event == "socket.bind" and args[1] != (HOST, 0))
                or event in {"subprocess.Popen", "os.system"}):
            blocked.append(event)
            raise PermissionError("Non-mock operation refused")

    sys.addaudithook(audit)
    return target, blocked


class MockServer(ThreadingHTTPServer):
    server_bind = TCPServer.server_bind  # Avoid HTTPServer's reverse DNS lookup.

    def __init__(self):
        super().__init__((HOST, 0), Handler)
        self.lock = threading.Lock()
        self.events = []
        self.errors = []
        self.reply = None
        self.url = f"http://{HOST}:{self.server_address[1]}/v1"


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        mock = self.server
        event = {"path": self.path, "start": perf_counter()}
        with mock.lock:
            mock.events.append(event)
        try:
            size = int(self.headers.get("Content-Length", "0"))
            require(0 < size <= 2_000_000, "Unexpected request length")
            body = self.rfile.read(size)
            payload = mock.reply(self.path, body, event)
            data = json.dumps(payload).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        except Exception as exc:
            mock.errors.append(type(exc).__name__)
            self.send_error(400)
        finally:
            event["end"] = perf_counter()


@contextmanager
def channel(register):
    import grpc
    with ThreadPoolExecutor(max_workers=12) as workers:
        server = grpc.server(workers)
        register(server)
        port = server.add_insecure_port(f"{HOST}:0")
        require(port > 0, "Cannot bind local gRPC")
        server.start()
        try:
            with grpc.insecure_channel(f"{HOST}:{port}", options=[("grpc.enable_http_proxy", 0)]) as client:
                grpc.channel_ready_future(client).result(timeout=10)
                yield client
        finally:
            server.stop(0).wait()


def run(task, description, configure=None):
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("--source-root", required=True, type=Path, help="Authorized local V2 source tree")
    parser.add_argument("--stub-dir", type=Path, help="Default: SOURCE_ROOT/generated")
    parser.add_argument("--output-dir", required=True, type=Path, help="New direct child of repository outputs/")
    if configure:
        configure(parser)
    args = parser.parse_args()
    require(sys.flags.isolated and sys.dont_write_bytecode, "Run python -I -B for isolation")
    source = local_path(args.source_root)
    require(source.is_dir(), "Source root does not exist")
    stubs = local_path(args.stub_dir or source / "generated")
    out = local_path(args.output_dir)
    parent = ROOT / "outputs"
    require(out.parent == parent and parent.resolve() == parent,
            "Output must be a new directory directly under outputs/ (never evidence/)")
    require(not out.exists(), "Output already exists; choose a new name")
    for tree in (source, stubs):
        require(not out.is_relative_to(tree) and not tree.is_relative_to(out),
                "Output overlaps the source or stubs")
    target, blocked = restrict_network()
    files = verified_files(source, [f"v2/{m}.py" for m in MODULES] + ["proto/hotel_ad_v2.proto"], SOURCE_SHA)
    files.update(verified_files(stubs, ["hotel_ad_v2_pb2.py", "hotel_ad_v2_pb2_grpc.py"], STUB_SHA))
    versions = packages()
    require(not files.keys() & sys.modules.keys(), "Conflicting modules already imported")
    sys.meta_path.insert(0, ReviewedModules(files))
    logging.disable(logging.CRITICAL)
    out.mkdir(parents=True, exist_ok=False)
    report = dict(tool=Path(sys.argv[0]).stem, mode="local-mock-only", status="failed",
                  start_utc=datetime.now(timezone.utc).isoformat(), python=platform.python_version(),
                  os=platform.system(), machine=platform.machine(), packages=versions,
                  source_sha256=SOURCE_SHA, stubs_sha256=STUB_SHA, records=[])
    try:
        with MockServer() as mock:
            target.add(mock.server_address)
            worker = threading.Thread(target=mock.serve_forever, daemon=True)
            worker.start()
            try:
                task(args, mock, report)
            finally:
                mock.shutdown()
                worker.join()
                target.clear()
                report["mock_errors"] = mock.errors
                report["blocked_events"] = blocked
            require(not mock.errors and not blocked, "Blocked operation or mock failure")
        report["status"] = "passed"
    except Exception as exc:
        report["failure"] = str(exc) if isinstance(exc, CheckError) else type(exc).__name__
        raise
    finally:
        with (out / "run.json").open("x", encoding="utf-8") as stream:
            json.dump(report, stream, ensure_ascii=False, indent=2)
    print(f"PASS: {len(report['records'])} records; see run.json")


def cli(*args):
    try:
        run(*args)
    except CheckError as exc:
        sys.exit(f"Error: {exc}")
    except Exception as exc:
        sys.exit(f"Error: {type(exc).__name__}; check permissions, packages and run.json if created")
