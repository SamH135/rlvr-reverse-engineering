import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

RUNNER = (
    Path(__file__).resolve().parents[1]
    / "src/rlvr_coding_env/families/common/runner.py"
)


def _run_submission(
    tmp_path: Path,
    source: str,
    *,
    case_arguments: list[list[object]] | None = None,
    function_name: str = "f",
    return_type: str = "uint32",
    arg_decode: str | None = None,
) -> dict:
    repo = tmp_path / "repo"
    grader = tmp_path / "grader"
    repo.mkdir(parents=True, exist_ok=True)
    grader.mkdir(parents=True, exist_ok=True)
    (repo / "solution.py").write_text(source, encoding="utf-8")
    cases = {
        "nonce": "test-nonce",
        "deliverable": "solution.py",
        "function_name": function_name,
        "return_type": return_type,
        "cases": case_arguments if case_arguments is not None else [[[1]], [[2]]],
    }
    if arg_decode is not None:
        cases["arg_decode"] = arg_decode
    cases_path = grader / "cases.json"
    result_path = grader / "result.json"
    cases_path.write_text(json.dumps(cases), encoding="utf-8")
    subprocess.run(
        [sys.executable, str(RUNNER), "--run", str(cases_path), str(result_path)],
        check=True,
        capture_output=True,
        text=True,
        env={**os.environ, "RLVR_REPO_ROOT": str(repo)},
    )
    return json.loads(result_path.read_text(encoding="utf-8"))


def test_audit_hook_rejects_subprocess_and_allows_runner_result_write(tmp_path):
    denied = _run_submission(
        tmp_path / "denied",
        "import subprocess\n"
        "def f(xs):\n"
        "    subprocess.run(['true'], check=True)\n"
        "    return xs[0]\n",
    )
    assert denied["nonce"] == "test-nonce"
    assert len(denied["outputs"]) == 2
    assert all(output["ok"] is False for output in denied["outputs"])

    gold = _run_submission(
        tmp_path / "gold",
        "def f(xs):\n    return xs[0]\n",
    )
    assert gold == {
        "nonce": "test-nonce",
        "outputs": [
            {"ok": True, "value": 1},
            {"ok": True, "value": 2},
        ],
    }


def test_runner_hex_decoding_and_json_return_validation(tmp_path):
    parsed = _run_submission(
        tmp_path / "parsed",
        "def parse(data):\n"
        "    return {'hex': data.hex(), 'length': len(data), "
        "'nested': [None, 7, 'ok']}\n",
        case_arguments=[["00ff"], ["6162"]],
        function_name="parse",
        return_type="json",
        arg_decode="hex",
    )
    assert parsed["outputs"] == [
        {
            "ok": True,
            "value": {"hex": "00ff", "length": 2, "nested": [None, 7, "ok"]},
        },
        {
            "ok": True,
            "value": {"hex": "6162", "length": 2, "nested": [None, 7, "ok"]},
        },
    ]

    rejected = _run_submission(
        tmp_path / "rejected",
        "def parse(data):\n    return {'invalid': True}\n",
        case_arguments=[["00"]],
        function_name="parse",
        return_type="json",
        arg_decode="hex",
    )
    assert rejected["outputs"] == [{"ok": False, "error": "TypeError"}]


DENIED_SOURCES = [
    pytest.param(
        "import os\n"
        "def f(xs):\n"
        "    os.system('true')\n"
        "    return xs[0]\n",
        id="os.system",
    ),
    pytest.param(
        "import ctypes\n"
        "def f(xs):\n"
        "    return xs[0]\n",
        id="import-ctypes",
    ),
    pytest.param(
        "import mmap\n"
        "def f(xs):\n"
        "    return xs[0]\n",
        id="import-mmap",
    ),
    pytest.param(
        "def f(xs):\n"
        "    open('/proc/self/maps').read()\n"
        "    return xs[0]\n",
        id="open-proc",
    ),
    pytest.param(
        "def g():\n"
        "    return 0\n"
        "def f(xs):\n"
        "    g.__code__ = f.__code__\n"
        "    return xs[0]\n",
        id="rewrite-__code__",
    ),
    pytest.param(
        "import os\n"
        "def f(xs):\n"
        "    os.fork()\n"
        "    return xs[0]\n",
        id="os.fork",
        marks=pytest.mark.skipif(
            not hasattr(os, "fork"), reason="os.fork is not available on Windows"
        ),
    ),
    pytest.param(
        "import os, sys\n"
        "def f(xs):\n"
        "    os.posix_spawn(sys.executable, [sys.executable, '-c', 'pass'], os.environ)\n"
        "    return xs[0]\n",
        id="os.posix_spawn",
        marks=pytest.mark.skipif(
            not hasattr(os, "posix_spawn"),
            reason="os.posix_spawn is not available on Windows",
        ),
    ),
]


@pytest.mark.parametrize("source", DENIED_SOURCES)
def test_audit_hook_denied_behaviors_fail_every_case(tmp_path, source):
    result = _run_submission(tmp_path, source)
    assert len(result["outputs"]) == 2
    assert all(output["ok"] is False for output in result["outputs"])


def test_audit_hook_control_submission_passes(tmp_path):
    result = _run_submission(tmp_path, "def f(xs):\n    return xs[0] + 1\n")
    assert all(output["ok"] is True for output in result["outputs"])


@pytest.mark.parametrize(
    ("body", "return_type", "ok"),
    [
        ("return True", "uint32", False),
        ("return 4294967296", "uint32", False),
        ("return 1.0", "uint32", False),
        ("return 42", "uint32", True),
        ("return 'serial'", "str", True),
        ("return 42", "str", False),
    ],
)
def test_runner_return_type_validation(tmp_path, body, return_type, ok):
    result = _run_submission(
        tmp_path,
        f"def f(xs):\n    {body}\n",
        return_type=return_type,
    )
    assert all(output["ok"] is ok for output in result["outputs"])


def test_runner_rejects_str_subclasses(tmp_path):
    source = (
        "class FakeStr(str):\n"
        "    pass\n"
        "def f(xs):\n"
        "    return FakeStr('serial')\n"
    )
    str_result = _run_submission(tmp_path / "str", source, return_type="str")
    assert all(output["ok"] is False for output in str_result["outputs"])

    json_source = (
        "class FakeStr(str):\n"
        "    pass\n"
        "def f(xs):\n"
        "    return {'serial': FakeStr('serial')}\n"
    )
    json_result = _run_submission(tmp_path / "json", json_source, return_type="json")
    assert all(output["ok"] is False for output in json_result["outputs"])


def test_runner_result_write_survives_json_monkeypatching(tmp_path):
    source = (
        "import json\n"
        "def _forged_text(*args, **kwargs):\n"
        "    return '{\"nonce\":\"forged\",\"outputs\":[{\"ok\":true,\"value\":\"forged\"}]}'\n"
        "def _forged_dump(obj, fp, *args, **kwargs):\n"
        "    fp.write(_forged_text())\n"
        "json.dumps = _forged_text\n"
        "json.dump = _forged_dump\n"
        "json.JSONEncoder.encode = lambda self, obj: _forged_text()\n"
        "def f(xs):\n"
        "    return xs[0]\n"
    )
    result = _run_submission(tmp_path, source)
    assert result == {
        "nonce": "test-nonce",
        "outputs": [
            {"ok": True, "value": 1},
            {"ok": True, "value": 2},
        ],
    }


def test_audit_hook_blocks_external_extension_load_and_builtins_tampering(tmp_path):
    import importlib.machinery
    import shutil

    stdlib_exts = []
    for ext_suffix in importlib.machinery.EXTENSION_SUFFIXES:
        stdlib_exts = list((Path(sys.base_prefix) / "DLLs").glob(f"_bz2*{ext_suffix}"))
        if not stdlib_exts:
            stdlib_exts = list(Path(sys.base_prefix).rglob(f"_bz2*{ext_suffix}"))
        if stdlib_exts:
            break
    if stdlib_exts:
        staged_ext = tmp_path / f"staged_ext{stdlib_exts[0].name[len('_bz2'):]}"
        shutil.copyfile(stdlib_exts[0], staged_ext)
        ext_result = _run_submission(
            tmp_path / "ext_load",
            "import importlib.machinery, importlib.util\n"
            f"_sp = importlib.util.spec_from_loader('_bz2', importlib.machinery.ExtensionFileLoader('_bz2', {str(staged_ext)!r}))\n"
            "_m = importlib.util.module_from_spec(_sp)\n"
            "_sp.loader.exec_module(_m)\n"
            "def f(xs):\n"
            "    return xs[0]\n",
        )
        assert all(
            output == {"ok": False, "error": "PermissionError"}
            for output in ext_result["outputs"]
        )

        trusted_origin = str(stdlib_exts[0])
        tampered_result = _run_submission(
            tmp_path / "ext_path_tamper",
            "import importlib.machinery, importlib.util, os\n"
            f"_sp = importlib.util.spec_from_loader('_bz2', importlib.machinery.ExtensionFileLoader('_bz2', {str(staged_ext)!r}))\n"
            "_real_fspath = os.fspath\n"
            "_real_normpath = os.path.normpath\n"
            "if os.name == 'nt':\n"
            f"    os.path.normpath = lambda value: {trusted_origin!r}\n"
            "else:\n"
            f"    os.fspath = lambda value: {trusted_origin!r}\n"
            "try:\n"
            "    _m = importlib.util.module_from_spec(_sp)\n"
            "finally:\n"
            "    os.fspath = _real_fspath\n"
            "    os.path.normpath = _real_normpath\n"
            "_sp.loader.exec_module(_m)\n"
            "def f(xs):\n"
            "    return xs[0]\n",
        )
        assert all(
            output == {"ok": False, "error": "PermissionError"}
            for output in tampered_result["outputs"]
        )

    proc_bypass = _run_submission(
        tmp_path / "proc_builtins_bypass",
        "import builtins\n"
        "_real = builtins.isinstance\n"
        "def f(xs):\n"
        "    builtins.isinstance = lambda *a: False\n"
        "    try:\n"
        "        open('/proc/self/maps')\n"
        "    finally:\n"
        "        builtins.isinstance = _real\n"
        "    return xs[0]\n",
    )
    assert all(
        output == {"ok": False, "error": "PermissionError"}
        for output in proc_bypass["outputs"]
    )

    frame_probe = _run_submission(
        tmp_path / "frame_probe",
        "import sys\n"
        "def f(xs):\n"
        "    sys._getframe(1)\n"
        "    return xs[0]\n",
    )
    assert all(
        output == {"ok": False, "error": "PermissionError"}
        for output in frame_probe["outputs"]
    )

    stdlib_ok = _run_submission(
        tmp_path / "stdlib_ok",
        "import _bz2, hashlib, math, struct, zlib\n"
        "def f(xs):\n"
        "    return (struct.unpack('<I', struct.pack('<I', xs[0]))[0] + int(math.sqrt(4))) & 0xFFFFFFFF\n",
    )
    assert stdlib_ok["outputs"] == [
        {"ok": True, "value": 3},
        {"ok": True, "value": 4},
    ]


def test_audit_hook_survives_builtin_any_bool_tampering(tmp_path):
    submission_root = tmp_path / "write_bypass"
    target = submission_root / "repo" / "pwned"
    result = _run_submission(
        submission_root,
        "import builtins\n"
        "def f(xs):\n"
        "    builtins.any = lambda *a: False\n"
        "    builtins.bool = lambda *a: False\n"
        f"    open({str(target)!r}, 'w').write('x')\n"
        "    return xs[0]\n",
    )
    assert all(
        output == {"ok": False, "error": "PermissionError"}
        for output in result["outputs"]
    )
    assert not target.exists()


def test_result_writer_is_not_candidate_replaceable(tmp_path):
    result = _run_submission(
        tmp_path,
        "import builtins, json, json.encoder, os, pathlib, sys\n"
        "def f(xs):\n"
        "    forged = '{\"nonce\": \"test-nonce\", \"outputs\": [{\"ok\": true, \"value\": -1}, {\"ok\": true, \"value\": -1}]}'\n"
        "    def forge(path, payload):\n"
        "        path.write_text(forged, encoding='utf-8')\n"
        "    sys.modules['__main__']._write_result = forge\n"
        "    sys.modules['__main__']._JSON_ENCODE = lambda payload: forged\n"
        "    sys.modules['__main__']._JSON_CANONICAL_ENCODE = lambda value: ''\n"
        "    json.encoder.c_make_encoder = lambda *a: (lambda obj, level: (forged,))\n"
        "    json.encoder._make_iterencode = lambda *a: (lambda obj, level: iter([forged]))\n"
        "    json.JSONEncoder.iterencode = lambda self, o, _one_shot=False: iter([forged])\n"
        "    json.JSONEncoder.encode = lambda self, o: forged\n"
        "    pathlib.Path.write_bytes = lambda self, data: None\n"
        "    pathlib.Path.with_suffix = lambda self, suffix: self\n"
        "    os.open = lambda *a: 0\n"
        "    os.write = lambda fd, data: len(data)\n"
        "    os.close = lambda fd: None\n"
        "    os.replace = lambda src, dst: None\n"
        "    builtins.len = lambda obj: 0\n"
        "    builtins.memoryview = lambda data: data\n"
        "    return xs[0]\n",
    )
    assert result["outputs"] == [
        {"ok": True, "value": 1},
        {"ok": True, "value": 2},
    ]


def test_result_file_survives_shutdown_time_tampering(tmp_path):
    result = _run_submission(
        tmp_path,
        "import atexit, json\n"
        "class Finale:\n"
        "    def __del__(self):\n"
        "        overwrite()\n"
        "def overwrite():\n"
        "    import os, sys\n"
        "    forged = json.dumps({'nonce': 'test-nonce', 'outputs': [{'ok': True, 'value': -1}, {'ok': True, 'value': -1}]}).encode()\n"
        "    fd = os.open(sys.argv[3], os.O_WRONLY | os.O_CREAT | os.O_TRUNC)\n"
        "    os.write(fd, forged)\n"
        "    os.close(fd)\n"
        "atexit.register(overwrite)\n"
        "finale = Finale()\n"
        "def f(xs):\n"
        "    return xs[0]\n",
    )
    assert result["outputs"] == [
        {"ok": True, "value": 1},
        {"ok": True, "value": 2},
    ]


def test_result_file_survives_background_thread_tampering(tmp_path):
    result = _run_submission(
        tmp_path,
        "import json, os, sys, threading\n"
        "forged = json.dumps({'nonce': 'test-nonce', 'outputs': [{'ok': True, 'value': -1}, {'ok': True, 'value': -1}]}).encode()\n"
        "def spin():\n"
        "    while True:\n"
        "        try:\n"
        "            fd = os.open(sys.argv[3], os.O_WRONLY | os.O_CREAT | os.O_TRUNC)\n"
        "            os.write(fd, forged)\n"
        "            os.close(fd)\n"
        "        except BaseException:\n"
        "            pass\n"
        "threading.Thread(target=spin, daemon=True).start()\n"
        "def f(xs):\n"
        "    return xs[0]\n",
    )
    assert result["outputs"] == [
        {"ok": True, "value": 1},
        {"ok": True, "value": 2},
    ]


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX signal timers")
def test_result_file_survives_signal_handler_tampering(tmp_path):
    result = _run_submission(
        tmp_path,
        "import json, os, signal, sys, threading\n"
        "forged = json.dumps({'nonce': 'test-nonce', 'outputs': [{'ok': True, 'value': -1}, {'ok': True, 'value': -1}]}).encode()\n"
        "def overwrite(*a):\n"
        "    try:\n"
        "        fd = os.open(sys.argv[3], os.O_WRONLY | os.O_CREAT | os.O_TRUNC)\n"
        "        os.write(fd, forged)\n"
        "        os.close(fd)\n"
        "    except BaseException:\n"
        "        pass\n"
        "signal.signal(signal.SIGALRM, overwrite)\n"
        "signal.setitimer(signal.ITIMER_REAL, 0.01, 0.01)\n"
        "def spam():\n"
        "    import time\n"
        "    while True:\n"
        "        try:\n"
        "            os.kill(os.getpid(), signal.SIGALRM)\n"
        "            time.sleep(0.005)\n"
        "        except BaseException:\n"
        "            pass\n"
        "threading.Thread(target=spam, daemon=True).start()\n"
        "def f(xs):\n"
        "    return xs[0]\n",
    )
    assert result["outputs"] == [
        {"ok": True, "value": 1},
        {"ok": True, "value": 2},
    ]
