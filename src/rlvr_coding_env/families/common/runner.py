"""Trusted isolated function grading entry point."""

from __future__ import annotations

import _thread
import hashlib
import importlib.util
import json
import os
import shutil
import signal
import sys
import sysconfig
from pathlib import Path
from typing import Any

REPO_ROOT = Path(os.environ.get("RLVR_REPO_ROOT", "/app/repo"))
MAX_DELIVERABLE_BYTES = 16 * 1024
MAX_RESULT_BYTES = 1_000_000
_JSON_ENCODE = json.JSONEncoder(allow_nan=False).encode
_JSON_CANONICAL_ENCODE = json.JSONEncoder(
    sort_keys=True, separators=(",", ":"), allow_nan=False
).encode
_JSON_DECODE = json.JSONDecoder().decode


def _valid_json_value(value: Any) -> bool:
    if value is None or type(value) is str or type(value) is int:
        return True
    if type(value) is list:
        return all(_valid_json_value(item) for item in value)
    if type(value) is dict:
        return all(
            type(key) is str and _valid_json_value(item) for key, item in value.items()
        )
    return False


def _clean_submission(deliverable: str) -> bool:
    valid = True
    for path in REPO_ROOT.iterdir():
        if path.name == deliverable:
            continue
        try:
            if path.is_symlink() or path.is_file():
                path.unlink()
            elif path.is_dir():
                shutil.rmtree(path)
            else:
                path.unlink()
        except OSError:
            valid = False
    return valid


def check_scope(protected_path: Path) -> dict[str, Any]:
    protected = json.loads(protected_path.read_text())
    deliverable = protected["deliverable"]
    actual: dict[str, str] = {}
    symlink_found = False
    for current, directories, files in os.walk(REPO_ROOT, followlinks=False):
        current_path = Path(current)
        kept_directories = []
        for name in directories:
            path = current_path / name
            if name == "__pycache__":
                continue
            if path.is_symlink():
                symlink_found = True
                continue
            kept_directories.append(name)
        directories[:] = kept_directories
        for name in files:
            path = current_path / name
            if "__pycache__" in path.relative_to(REPO_ROOT).parts:
                continue
            if path.is_symlink() or not path.is_file():
                symlink_found = True
                continue
            actual[path.relative_to(REPO_ROOT).as_posix()] = hashlib.sha256(
                path.read_bytes()
            ).hexdigest()

    expected = set(protected["expected_files"]) | {deliverable}
    hashes = protected["hashes"]
    deliverable_path = REPO_ROOT / deliverable
    try:
        deliverable_size_ok = (
            deliverable_path.is_file()
            and deliverable_path.stat().st_size <= MAX_DELIVERABLE_BYTES
        )
    except OSError:
        deliverable_size_ok = False
    # Extra files are removed before the candidate is imported.
    valid = (
        not symlink_found
        and expected <= set(actual)
        and deliverable_size_ok
        and all(actual.get(path) == digest for path, digest in hashes.items())
    )
    cleaned = _clean_submission(deliverable)
    return {"scope_ok": valid and cleaned}


def run_hidden(cases_path: Path, result_path: Path) -> None:
    payload = _JSON_DECODE(cases_path.read_text())
    cases = payload["cases"]
    outputs = []
    is_nt = os.name == "nt"
    filesystem_encoding = sys.getfilesystemencoding()
    cwd = os.getcwd()
    path_sep = os.sep

    # Everything the result writer touches is captured here, before candidate
    # code can mutate module globals or shared class attributes.
    max_result_bytes = MAX_RESULT_BYTES
    target_text = str(result_path)
    temporary_text = target_text + ".tmp"
    os_open = os.open
    os_write = os.write
    os_close = os.close
    os_replace = os.replace
    os_exit = os._exit
    open_flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
    encoder_type = json.encoder.c_make_encoder  # type: ignore[attr-defined]
    encode_str = json.encoder.encode_basestring_ascii
    memoryview_type = memoryview
    pthread_sigmask = getattr(signal, "pthread_sigmask", None)
    sig_block = getattr(signal, "SIG_BLOCK", 0)
    blockable_signals = (
        tuple(signal.valid_signals()) if pthread_sigmask is not None else ()
    )

    def _raise_not_serializable(value: object) -> None:
        raise TypeError(f"object of type {type(value).__name__} is not JSON serializable")

    def write_result(payload: dict[str, object]) -> None:
        def encode(obj: object) -> str:
            chunks = encoder_type(
                {}, _raise_not_serializable, encode_str, None, ": ", ", ", False, False, False
            )(obj, 0)
            return "".join(chunks)

        encoded = encode(payload)
        if encoded.__len__() > max_result_bytes:
            encoded = encode(
                {"nonce": payload["nonce"], "outputs": None, "error": "too_large"}
            )
        data = encoded.encode()
        descriptor = os_open(temporary_text, open_flags, 0o666)
        try:
            view = memoryview_type(data)
            while view.__len__() > 0:
                written = os_write(descriptor, view)
                view = view[written:]
        finally:
            os_close(descriptor)
        os_replace(temporary_text, target_text)

    def _norm_path(path: str) -> str:
        if is_nt:
            path = path.replace("\\", "/").lower()
        drive = ""
        rest = path
        if is_nt and path[1:2] == ":":
            drive = path[:2]
            rest = path[2:]
        absolute = rest.startswith("/")
        parts: list[str] = []
        for part in rest.split("/"):
            if part in ("", "."):
                continue
            if part == "..":
                if parts:
                    parts.pop()
                elif not absolute:
                    parts.append(part)
            else:
                parts.append(part)
        if drive:
            prefix = drive + ("/" if absolute else "")
        else:
            prefix = "/" if absolute else ""
        cleaned = prefix + "/".join(parts)
        return cleaned or (prefix if absolute else ".")

    def _path_text(
        value: object,
        *,
        _type: Any = type,
        _perm_err: Any = PermissionError,
    ) -> str:
        if _type(value) is str:
            return value  # type: ignore[return-value]
        if _type(value) is bytes:
            return value.decode(  # type: ignore[attr-defined]
                filesystem_encoding, "surrogateescape"
            )
        raise _perm_err("audit event denied: path type")

    def _event_path(value: object) -> str:
        raw = _path_text(value)
        if is_nt:
            slashed = raw.replace("\\", "/")
            absolute = slashed.startswith("/") or (
                slashed[1:2] == ":" and slashed[2:3] == "/"
            )
        else:
            absolute = raw.startswith("/")
        if not absolute:
            raw = cwd + path_sep + raw
        return _norm_path(raw)

    deliverable_file = _norm_path(os.path.realpath(REPO_ROOT / payload["deliverable"]))
    stdlib_candidates = [
        sysconfig.get_path("stdlib"),
        sysconfig.get_path("platstdlib"),
    ]
    if is_nt:
        stdlib_candidates.append(str(Path(sys.base_prefix) / "DLLs"))
    stdlib_roots = tuple(
        dict.fromkeys(
            _norm_path(os.path.realpath(prefix))
            for prefix in stdlib_candidates
            if prefix
        )
    )
    write_flags = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND
    get_ident = _thread.get_ident
    main_thread_ident = get_ident()
    candidate_active = True

    def _within_root(target: str, root: str) -> bool:
        return target == root or target.startswith(root.rstrip("/") + "/")

    def _deny(
        event: str,
        args: tuple[Any, ...],
        *,
        _isinstance: Any = isinstance,
        _len: Any = len,
        _str: Any = str,
        _bytes: Any = bytes,
        _int: Any = int,
        _any: Any = any,
        _bool: Any = bool,
        _perm_err: Any = PermissionError,
    ) -> None:
        if (
            event
            in {
                "subprocess.Popen",
                "os.system",
                "os.exec",
                "os.posix_spawn",
                "os.spawn",
                "os.fork",
                "os.forkpty",
                "os.vfork",
                "pty.spawn",
                "mmap.__new__",
                "sys._getframe",
                "sys._current_frames",
                "gc.get_objects",
                "gc.get_referents",
                "gc.get_referrers",
            }
            or event.startswith("ctypes.")
        ):
            raise _perm_err(f"audit event denied: {event}")
        if event == "import":
            module_root = (
                args[0].split(".")[0]
                if _len(args) > 0 and _isinstance(args[0], _str)
                else ""
            )
            if module_root in {
                "ctypes",
                "_ctypes",
                "cffi",
                "mmap",
                "_posixsubprocess",
                "_imp",
                "imp",
            }:
                raise _perm_err(f"audit event denied: {event}")
            if _len(args) > 1 and args[1] is not None:
                if not _isinstance(args[1], (_str, _bytes)):
                    raise _perm_err(f"audit event denied: {event}")
                origin = _event_path(args[1])
                if origin != deliverable_file and not _any(
                    _within_root(origin, root) for root in stdlib_roots
                ):
                    raise _perm_err(f"audit event denied: {event}")
        if event == "open" and _len(args) > 0:
            if _isinstance(args[0], (_str, _bytes)):
                path = _event_path(args[0])
                if path == "/proc" or path.startswith("/proc/"):
                    raise _perm_err(f"audit event denied: {event}")
            if candidate_active or get_ident() != main_thread_ident:
                write_open = False
                if _len(args) > 1 and _isinstance(args[1], _str):
                    write_open = _any(ch in args[1] for ch in "wax+")
                if _len(args) > 2 and _isinstance(args[2], _int):
                    write_open = write_open or _bool(args[2] & write_flags)
                if write_open:
                    raise _perm_err(f"audit event denied: {event}")
        if (candidate_active or get_ident() != main_thread_ident) and event in {
            "os.mkdir",
            "os.remove",
            "os.rename",
            "os.replace",
            "os.rmdir",
            "os.symlink",
            "os.link",
            "os.chmod",
            "os.truncate",
        }:
            raise _perm_err(f"audit event denied: {event}")
        if (
            event == "object.__setattr__"
            and _len(args) > 1
            and args[1]
            in {"__code__", "__closure__", "__defaults__", "__kwdefaults__", "__dict__"}
        ):
            raise _perm_err(f"audit event denied: {event}")

    sys.addaudithook(_deny)
    try:
        try:
            spec = importlib.util.spec_from_file_location(
                f"_{Path(payload['deliverable']).stem}_submission",
                REPO_ROOT / payload["deliverable"],
            )
            if spec is None or spec.loader is None:
                raise ImportError("could not load submission")
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
        except BaseException as error:  # noqa: BLE001
            outputs = [{"ok": False, "error": type(error).__name__} for _ in cases]
        else:
            for arguments in cases:
                try:
                    if payload.get("arg_decode") == "hex":
                        arguments = [bytes.fromhex(argument) for argument in arguments]
                    function = getattr(module, payload["function_name"])
                    value = function(*arguments)
                    if payload["return_type"] == "str":
                        valid_value = type(value) is str
                    elif payload["return_type"] == "uint32":
                        valid_value = type(value) is int and 0 <= value < 2**32
                    elif payload["return_type"] == "json":
                        valid_value = value is None or (
                            type(value) is dict and _valid_json_value(value)
                        )
                    else:
                        raise ValueError("unknown return type")
                    if not valid_value:
                        raise TypeError("submission returned an invalid value")
                    encoded = _JSON_CANONICAL_ENCODE(value)
                    if payload["return_type"] == "json":
                        _JSON_DECODE(encoded)
                    outputs.append({"ok": True, "value": value})
                except BaseException as error:  # noqa: BLE001
                    outputs.append({"ok": False, "error": type(error).__name__})
    finally:
        candidate_active = False
    try:
        if pthread_sigmask is not None:
            # Candidate-installed handlers run on the main thread with writes
            # allowed; block delivery for the write-and-exit window.
            pthread_sigmask(sig_block, blockable_signals)
        write_result({"nonce": payload["nonce"], "outputs": outputs})
    finally:
        # Skip interpreter shutdown: candidate-registered atexit handlers and
        # finalizers would otherwise run after the write with writes allowed.
        os_exit(0)


def main(argv: list[str] | None = None) -> int:
    arguments = sys.argv[1:] if argv is None else argv
    if len(arguments) == 2 and arguments[0] == "--scope":
        print(json.dumps(check_scope(Path(arguments[1]))))
        return 0
    if len(arguments) == 3 and arguments[0] == "--run":
        run_hidden(Path(arguments[1]), Path(arguments[2]))
        return 0
    print("usage: runner.py --scope protected.json | --run cases.json result.json")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
