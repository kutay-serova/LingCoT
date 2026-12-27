"""
sysreq.py: minimum system requirements, checked before setup installs anything.

Used by build_env.py (base install, and the NLLB tier) and setup.py (NLLB model).
Each check returns a list of messages; an empty list means the system qualifies.
Kept to Python 3.6 syntax so it can run, and refuse, under an old interpreter.

Where the minimums come from:
  Python 3.8      pyproject.toml requires-python; pywebview does not import on 3.7
  macOS 11        ctranslate2 wheels (macOS 11+); the app's CSS and JS need the
                  WebKit of Safari 14.1 or later
  Windows 10      WebView2 for Windows 7 and 8.1 stopped at version 109;
                  Python 3.13 and later do not install on 8.1
  64-bit          ctranslate2 publishes 64-bit wheels only
  NLLB, macOS     none beyond the above: the model is downloaded already
                  converted, and ctranslate2 has Intel and Apple Silicon wheels
  NLLB, Windows   ctranslate2 has no wheel for an ARM build of Python; the
                  64-bit x86 build runs on Windows on ARM
  NLLB, Linux     ctranslate2 wheels are manylinux_2_28 (glibc 2.28)
"""

import platform
import struct
import sys

MIN_PYTHON = (3, 8)
MIN_MACOS = (11, 0)
MIN_WINDOWS_MAJOR = 10
MIN_GLIBC_NLLB = (2, 28)

PYTHON_URL = "https://www.python.org/downloads/"


def _ver(text):
    """'11.6.2' -> (11, 6). Unparseable -> (0, 0)."""
    parts = []
    for p in str(text).split(".")[:2]:
        digits = "".join(c for c in p if c.isdigit())
        parts.append(int(digits) if digits else 0)
    while len(parts) < 2:
        parts.append(0)
    return tuple(parts)


def _macos_version():
    return _ver(platform.mac_ver()[0])


def _python_build():
    """The system this Python was built for, e.g. 'win-amd64' or 'win-arm64'.
    On Windows on ARM, platform.machine() can name the computer's processor
    even in an x86 Python, so it cannot tell the two builds apart."""
    import sysconfig
    return sysconfig.get_platform()


def _bits():
    return struct.calcsize("P") * 8


def check_base(sysname=None, py=None, macos=None, win_major=None, bits=None):
    """Problems that stop the app from installing or running. Arguments
    override detection, for tests."""
    sysname = sysname or platform.system()
    py = py or tuple(sys.version_info[:2])
    bits = bits or _bits()
    out = []
    if py < MIN_PYTHON:
        out.append("Python %d.%d or later is needed; this is Python %d.%d. "
                   "Install a current Python from %s and run setup again."
                   % (MIN_PYTHON + py + (PYTHON_URL,)))
    if bits < 64:
        out.append("A 64-bit system and Python are needed; this Python is %d-bit." % bits)
    if sysname == "Darwin":
        mv = macos or _macos_version()
        # Interpreters built against an older SDK report Big Sur and later as 10.16.
        if mv == (10, 16):
            mv = (11, 0)
        if mv < MIN_MACOS:
            out.append("macOS %d or later is needed; this Mac runs macOS %d.%d."
                       % (MIN_MACOS[0], mv[0], mv[1]))
    elif sysname == "Windows":
        major = win_major if win_major is not None else sys.getwindowsversion().major
        if major < MIN_WINDOWS_MAJOR:
            out.append("Windows %d or 11 is needed." % MIN_WINDOWS_MAJOR)
    return out


def check_nllb(sysname=None, build=None, glibc=None):
    """Problems specific to offline translation (NLLB), on top of check_base.
    Arguments override detection, for tests."""
    sysname = sysname or platform.system()
    build = (build or _python_build()).lower()
    out = []
    if sysname == "Windows" and "arm" in build:
        out.append("Offline translation (NLLB) has no build for the ARM version of "
                   "Python. Install the 64-bit x86 (x64) version from %s, which also "
                   "runs on Windows on ARM, then run setup.bat and setup_NLLB.bat again."
                   % PYTHON_URL)
    if sysname == "Linux":
        lib, ver = platform.libc_ver() if glibc is None else ("glibc", glibc)
        if lib == "glibc" and ver and _ver(ver) < MIN_GLIBC_NLLB:
            out.append("Offline translation (NLLB) needs glibc %d.%d or later "
                       "(Ubuntu 20.04, Debian 10, RHEL 8 or newer); this system has %s."
                       % (MIN_GLIBC_NLLB + (ver,)))
    return out


def report(problems, fail, info, log=None):
    """Print problems through the caller's output helpers; True when none."""
    for p in problems:
        fail(p)
        if log:
            log.error("system requirement not met: %s" % p)
    if problems:
        info("System requirements: setup.md, section Requirements.")
    return not problems
