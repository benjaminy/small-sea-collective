import ctypes
import os
import pathlib
import socket
import sys

import pytest


@pytest.fixture(autouse=True, scope="session")
def _only_this_computer():
    """On macOS, let this process and those it starts talk only to this computer.

    A test shouldn't depend on the network around it. Iroh, for one, asks the
    home router to open a port whenever it starts. Elsewhere this does nothing.
    Runs against real providers are asked for with SMALL_SEA_REAL_PROVIDERS.
    """
    if sys.platform != "darwin" or "SMALL_SEA_REAL_PROVIDERS" in os.environ:
        return
    rules = (pathlib.Path(__file__).parent / "devtools/local-only.sb").read_bytes()
    # The result doesn't matter: it fails if we're already inside a sandbox. What counts is that we can't get out.
    ctypes.CDLL("/usr/lib/libSystem.dylib").sandbox_init(rules, ctypes.c_uint64(0), ctypes.byref(ctypes.c_char_p()))
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe, pytest.raises(PermissionError):
        probe.connect(("192.0.2.1", 9))  # an address reserved for examples


@pytest.fixture(autouse=True, scope="session")
def _no_background_git_maintenance():
    """Keep Git from writing objects after a test has finished.

    Automatic gc and maintenance can run in the background after a git
    command returns, and then race with fixtures deleting their temporary
    repositories ("Directory not empty" at teardown).
    """
    saved = {k: os.environ.get(k) for k in ("GIT_CONFIG_COUNT",) + tuple(
        f"GIT_CONFIG_{part}_{i}" for i in range(2) for part in ("KEY", "VALUE"))}
    os.environ["GIT_CONFIG_COUNT"] = "2"
    os.environ["GIT_CONFIG_KEY_0"], os.environ["GIT_CONFIG_VALUE_0"] = "gc.auto", "0"
    os.environ["GIT_CONFIG_KEY_1"], os.environ["GIT_CONFIG_VALUE_1"] = "maintenance.auto", "false"
    yield
    for key, value in saved.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value
