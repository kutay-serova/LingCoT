#!/usr/bin/env python3
"""
nllb_download_test.py — B-240: setup installs a sound NLLB model, or says it did not
Run:  python3 dev/tests/nllb_download_test.py [another setup.py to test]

WHY THIS EXISTS
---------------
setup.py used to convert the model on the user's computer. On Python 3.8 that
gave a model that loaded, ran, and translated into the wrong language; on 3.9
and later the conversion failed and setup still exited 0. Now it downloads a
converted model, and this runs that code, setup.main() included, against a
small local web server: good, wrong, interrupted and refused downloads.

The one rule under all of it: a failed download never changes the model that is
already there, and never exits 0.

A clone has no packages installed, so when `requests` or `tqdm` is missing a
small stand-in built on urllib is used; the first line says which.
"""

import contextlib
import hashlib
import http.server
import importlib.util
import io
import json
import logging
import os
import re
import shutil
import sys
import tempfile
import threading
import types
import urllib.error
import urllib.request
from collections import namedtuple
from pathlib import Path

# B-216: setup.py logs to a temp dir here, never the repo's logs/.
os.environ.setdefault("LINGCOT_LOG_DIR", os.path.join(tempfile.gettempdir(), "lingcot-test-logs"))
sys.dont_write_bytecode = True

ROOT  = Path(__file__).resolve().parent.parent.parent
SRC   = ROOT / "source"
SETUP = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else SRC / "setup.py"

_pass = _fail = 0


def check(ok, label, detail=""):
    global _pass, _fail
    if ok:
        _pass += 1
        print(f"  ok   {label}")
    else:
        _fail += 1
        print(f"  FAIL {label}")
        if detail:
            print("         " + str(detail).strip().replace("\n", "\n         "))


# ── Stand-ins for requests and tqdm ──────────────────────────────────────────
def stand_in_requests():
    mod = types.ModuleType("requests")

    class RequestException(IOError):
        pass

    class Reply:
        def __init__(self, raw):
            self.raw, self.status_code, self.headers = raw, raw.getcode(), raw.headers
            self.left = int(raw.headers.get("Content-Length") or 0)

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self.raw.close()

        def iter_content(self, size):
            while True:
                try:
                    chunk = self.raw.read(size)
                except Exception as exc:
                    raise RequestException(str(exc))
                if not chunk:
                    return
                self.left -= len(chunk)
                # Like requests: when the connection drops, the piece being
                # read is lost, not handed over short.
                if len(chunk) < size and self.left > 0:
                    raise RequestException("connection dropped")
                yield chunk

    def get(url, headers=None, stream=False, timeout=None):
        try:
            return Reply(urllib.request.urlopen(
                urllib.request.Request(url, headers=headers or {}), timeout=timeout))
        except urllib.error.HTTPError as exc:
            return Reply(exc)
        except OSError as exc:
            raise RequestException(str(exc))

    mod.get, mod.RequestException = get, RequestException
    return mod


def stand_in_tqdm():
    mod = types.ModuleType("tqdm")

    class tqdm:
        def __init__(self, *a, **k): pass
        def __enter__(self): return self
        def __exit__(self, *exc): pass
        def update(self, n): pass

    mod.tqdm = tqdm
    return mod


used = []
for name, make in (("requests", stand_in_requests), ("tqdm", stand_in_tqdm)):
    try:
        __import__(name)
        used.append(f"{name}: installed")
    except ImportError:
        sys.modules[name] = make()
        used.append(f"{name}: stand-in")
print("\n" + ", ".join(used))


# ── The model files served, small but with a real-length vocabulary ──────────
def vocabulary(position):
    tokens = ["x"] * 256206
    if position is not None:
        tokens[position] = "eng_Latn"
    return json.dumps(tokens).encode()


GOOD = {
    "model.bin": bytes(range(256)) * 1200,
    "config.json": b'{"unk_token": "<unk>"}',
    "shared_vocabulary.json": vocabulary(256047),
    "sentencepiece.bpe.model": b"tokenizer" * 500,
}
REPO, REVISION = "someone/a-model", "0" * 40


class Server(http.server.BaseHTTPRequestHandler):
    files, requests, stop_after, ignore_range, status = {}, [], None, False, 200

    def log_message(self, *a):
        pass

    def do_GET(self):
        cls  = type(self)
        name = self.path.rsplit("/", 1)[-1]
        rng  = self.headers.get("Range")
        cls.requests.append((self.path, rng))
        if cls.status != 200 or self.path != f"/{REPO}/resolve/{REVISION}/{name}":
            self.send_error(cls.status if cls.status != 200 else 404)
            return
        body, start = cls.files[name], 0
        if rng and not cls.ignore_range:
            start = int(re.match(r"bytes=(\d+)-", rng).group(1))
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{len(body) - 1}/{len(body)}")
        else:
            self.send_response(200)
        self.send_header("Content-Length", str(len(body) - start))
        self.end_headers()
        # stop_after: promise the whole file, send this much, drop the connection.
        end = len(body) if cls.stop_after is None else start + cls.stop_after
        self.wfile.write(body[start:end])


httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Server)
threading.Thread(target=httpd.serve_forever, daemon=True).start()


# ── setup.py, pointed at the server and at an empty models folder ────────────
sys.path.insert(0, str(SRC))
spec = importlib.util.spec_from_file_location("lingcot_setup", SETUP)
st = importlib.util.module_from_spec(spec)
spec.loader.exec_module(st)
shipped = {k: getattr(st, k, "") for k in ("NLLB_HOST", "NLLB_REPO", "NLLB_REVISION", "NLLB_FILES")}

import sysreq                                                    # noqa: E402
sysreq.check_nllb = lambda *a, **k: []                           # sysreq_test.js covers it
st.ensure_nllb_packages = lambda: True
st.ensure_workspace     = lambda: None
st.check_nllb_packages  = lambda *a, **k: {"all": True} if "_NLLB_CONVERSION_PACKAGES" in vars(st) else True
st.check_pdf_packages   = lambda *a, **k: True
st.time = types.SimpleNamespace(sleep=lambda s: None)            # no waiting between attempts

TMP = Path(tempfile.mkdtemp(prefix="lingcot_nllb_"))

# --check also exits 1 when there is no .venv, which a clone does not have. Give
# it one, so that exit code 1 below can only be about the model.
st.PROJECT_ROOT = TMP / "project"
(st.PROJECT_ROOT / ".venv" / "bin").mkdir(parents=True)
(st.PROJECT_ROOT / ".venv" / "bin" / "python").touch()
# Log to the file only; the errors here are deliberate.
for handler in list(st._log.handlers):
    if not isinstance(handler, logging.FileHandler):
        st._log.removeHandler(handler)


def fresh(name, **server):
    """A new, empty models folder, and the server in the given state."""
    st.NLLB_DIR       = TMP / name
    st.NLLB_MODEL_DIR = st.NLLB_DIR / st.NLLB_MODEL_NAME
    st.NLLB_TOKENIZER = st.NLLB_DIR / "flores200_sacrebleu_tokenizer_spm.model"
    st.NLLB_STAGING   = st.NLLB_DIR / ".download"
    st.NLLB_HOST, st.NLLB_REPO, st.NLLB_REVISION = \
        f"http://127.0.0.1:{httpd.server_port}", REPO, REVISION
    st.NLLB_FILES = {k: (len(v), hashlib.sha256(v).hexdigest()) for k, v in GOOD.items()}
    st.NLLB_DIR.mkdir()
    serve(**server)


def serve(files=None, stop_after=None, ignore_range=False, status=200):
    Server.files = dict(GOOD, **(files or {}))
    Server.stop_after, Server.ignore_range, Server.status = stop_after, ignore_range, status
    Server.requests = []


def setup(*flags):
    """Run setup.main() as the setup_NLLB scripts do. Returns (exit code, output)."""
    out, sys.argv = io.StringIO(), ["setup.py"] + list(flags or ["--nllb"])
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        code = st.main()
    return code, out.getvalue()


def make_model(folder, position):
    folder.mkdir(parents=True)
    (folder / "model.bin").write_bytes(b"an older model")
    (folder / "config.json").write_bytes(b"{}")
    (folder / "shared_vocabulary.json").write_bytes(vocabulary(position))


def snapshot(folder):
    return {str(p.relative_to(folder)): p.read_bytes() for p in folder.rglob("*") if p.is_file()}


def installed():
    return st.NLLB_MODEL_DIR.is_dir() and st.NLLB_TOKENIZER.is_file() \
        and snapshot(st.NLLB_MODEL_DIR) == {k: GOOD[k] for k in GOOD if k != "sentencepiece.bpe.model"} \
        and st.NLLB_TOKENIZER.read_bytes() == GOOD["sentencepiece.bpe.model"]


def scenario(fn):
    """A crash is a failure of that scenario, not the end of the run."""
    print(f"\n{fn.__doc__}")
    try:
        fn()
    except Exception as exc:
        check(False, "the scenario ran", f"{type(exc).__name__}: {exc}")


def good_download():
    """a good download"""
    fresh("good")
    code, out = setup()
    check(code == 0 and installed(), "all four files are in place and the exit code is 0", out)
    check(not st.NLLB_STAGING.exists(), "nothing is left in the download folder")
    check("non-commercial" in out and out.find("non-commercial") < out.find("Downloading"),
          "the licence is shown before the download")
    serve()
    code, out = setup()
    check(code == 0 and not Server.requests, "a second run downloads nothing", out)
    st.NLLB_TOKENIZER.unlink()
    code, out = setup()
    check(code == 0 and installed() and len(Server.requests) == 1,
          "a missing tokenizer alone is fetched without the 600 MB model", Server.requests)


def wrong_checksum():
    """a file with the wrong content"""
    fresh("wrong", files={"shared_vocabulary.json": vocabulary(256048)})
    make_model(st.NLLB_MODEL_DIR, 256048)
    before = snapshot(st.NLLB_MODEL_DIR)
    code, out = setup()
    check(code == 1, "the exit code is 1", out)
    check(snapshot(st.NLLB_MODEL_DIR) == before, "the folder that was there is unchanged")
    asked = [p for p, _ in Server.requests if p.endswith("shared_vocabulary.json")]
    check(len(asked) == 1, "a complete but wrong file is not downloaded over and over", asked)


def interrupted():
    """an interrupted download"""
    fresh("cut", stop_after=100000)
    make_model(st.NLLB_MODEL_DIR, None)
    before = snapshot(st.NLLB_MODEL_DIR)
    code, out = setup()
    part = st.NLLB_STAGING / "model.bin.part"
    check(code == 1 and snapshot(st.NLLB_MODEL_DIR) == before,
          "the exit code is 1 and the folder that was there is unchanged", out)
    kept = part.stat().st_size
    check(0 < kept < len(GOOD["model.bin"]), f"the partial file is kept ({kept} bytes)")
    serve()
    code, out = setup()
    check(code == 0 and installed(), "the next run completes it", out)
    check(Server.requests[0][1] == f"bytes={kept}-", "and continues where it stopped", Server.requests[0])

    fresh("no_range", ignore_range=True)
    st.NLLB_STAGING.mkdir()
    (st.NLLB_STAGING / "model.bin.part").write_bytes(GOOD["model.bin"][:1000])
    code, out = setup()
    check(code == 0 and installed() and len(Server.requests) == len(GOOD),
          "a server that cannot continue a file sends it whole, and that is used at once", Server.requests)

    fresh("bad_part")
    st.NLLB_STAGING.mkdir()
    (st.NLLB_STAGING / "model.bin.part").write_bytes(b"?" * 1000)
    code, out = setup()
    check(code == 0 and installed(), "a damaged partial file is dropped and downloaded again", out)


def refused():
    """a download that cannot start"""
    fresh("404", status=404)
    code, out = setup()
    check(code == 1 and len(Server.requests) == 1, "page not found: exit code 1, asked once", out)

    fresh("disk")
    real = shutil.disk_usage
    shutil.disk_usage = lambda p: namedtuple("usage", "total used free")(1, 1, 1)
    try:
        code, out = setup()
    finally:
        shutil.disk_usage = real
    check(code == 1 and not Server.requests and "disk space" in out,
          "disk full: exit code 1 before anything is downloaded", out)


def faulty_models():
    """a faulty model that is already there (B-240)"""
    for name, position in (("shifted", 256048), ("no_codes", None)):
        fresh(name)
        make_model(st.NLLB_MODEL_DIR, position)
        st.NLLB_TOKENIZER.write_bytes(GOOD["sentencepiece.bpe.model"])
        code, out = setup("--check", "--require-nllb")
        check(code == 1 and "wrong language" in out, f"{name}: --check --require-nllb reports it", out)
        code, out = setup()
        check(code == 0 and installed(), f"{name}: --nllb replaces it", out)
        code, out = setup("--check", "--require-nllb")
        check(code == 0, f"{name}: and --check --require-nllb is satisfied", out)


def install_error():
    """an error while the new files are moved into place"""
    fresh("move")
    make_model(st.NLLB_MODEL_DIR, 256048)
    before, real = snapshot(st.NLLB_MODEL_DIR), os.replace

    def replace(a, b):
        if Path(b) == st.NLLB_MODEL_DIR and Path(a).name == "new":
            raise PermissionError("in use")
        return real(a, b)
    os.replace = replace
    try:
        code, out = setup()
    finally:
        os.replace = real
    check(code == 1 and snapshot(st.NLLB_MODEL_DIR) == before, "the old folder is put back, exit code 1", out)
    serve()
    code, out = setup()
    check(code == 0 and installed() and not any(p.endswith("model.bin") for p, _ in Server.requests),
          "the next run uses the files already downloaded", Server.requests)


def other_folders():
    """a folder the user put there"""
    fresh("variant_ok")
    mine = st.NLLB_DIR / "nllb-200-distilled-1.3B-int8"
    make_model(mine, 256047)
    st.NLLB_TOKENIZER.write_bytes(b"mine")
    before = snapshot(mine)
    code, out = setup()
    check(code == 0 and not Server.requests and snapshot(mine) == before,
          "a sound variant is used as it is, with no download", out)

    fresh("variant_bad")
    mine = st.NLLB_DIR / "nllb-200-distilled-1.3B-int8"        # sorts before ours
    make_model(mine, 256048)
    before = snapshot(mine)
    code, out = setup()
    check(snapshot(mine) == before, "a faulty variant is never changed")
    check(code == 1 and mine.name in out and "Move it out of" in out,
          "it would be used first, so setup says so and exits 1", out)
    shutil.rmtree(mine)
    code, out = setup()
    check(code == 0 and installed(), "once it is moved away, the model installed next to it is used", out)


for fn in (good_download, wrong_checksum, interrupted, refused, faulty_models,
           install_error, other_folders):
    scenario(fn)

print("\nwhat is shipped")
check(all(shipped["NLLB_FILES"][n][0] > 0 and re.fullmatch(r"[0-9a-f]{64}", shipped["NLLB_FILES"][n][1])
          for n in GOOD) if shipped["NLLB_FILES"] else False,
      "every file has a size and a SHA-256")
for script, test in (("setup_NLLB.command", r"setup\.py --nllb\s*\nif \[ \$\? -ne 0 \]"),
                     ("setup_NLLB.bat", r"setup\.py --nllb\s*\r?\nif %errorlevel% neq 0")):
    check(re.search(test, (ROOT / script).read_text(encoding="utf-8")), f"{script} stops when setup.py fails")
# A branch name such as "main" would let an edit of the page break every setup.
check(shipped["NLLB_HOST"] == "https://huggingface.co"
      and re.fullmatch(r"[A-Za-z0-9][\w.-]*/[\w.-]+", str(shipped["NLLB_REPO"]))
      and "pending" not in str(shipped["NLLB_REPO"]).lower()
      and re.fullmatch(r"[0-9a-f]{40}", str(shipped["NLLB_REVISION"])),
      "the model address is filled in and pinned to a commit, not a branch",
      f"{shipped['NLLB_REPO']} at {shipped['NLLB_REVISION']}: set NLLB_REPO and NLLB_REVISION in source/setup.py")

httpd.shutdown()
shutil.rmtree(TMP, ignore_errors=True)
print(f"\n{_pass} passed, {_fail} failed\n")
sys.exit(1 if _fail else 0)
