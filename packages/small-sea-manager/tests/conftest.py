# Top Matter

import os
import pathlib
import shutil
import tempfile

import pytest

from test_support import minio_server_gen  # noqa: F401  (pytest fixture)


@pytest.fixture(autouse=True)
def safe_cwd():
    """Ensure each test starts and ends with a valid working directory.

    Prevents cwd contamination when a test's temp dir is deleted while still
    the active cwd, which would cause os.getcwd() to fail in subsequent tests.
    """
    safe = pathlib.Path(__file__).parent
    os.chdir(safe)
    yield
    try:
        os.chdir(safe)
    except OSError:
        pass


@pytest.fixture()
def playground_dir():
    dir_name = tempfile.mkdtemp()

    yield dir_name

    try:
        shutil.rmtree(dir_name)
    except FileNotFoundError:
        print(f"Temp directory disappeared ({dir_name})")


@pytest.fixture()
def note_to_self_passthrough(monkeypatch):
    """Keep NoteToSelf in passthrough mode for a test that bootstraps over localfolder.

    Localfolder is the local testing backend. The Hub never handles it, so
    encrypted NoteToSelf, the default, refuses it (#270). The MinIO tests and
    the Files capstone cover the encrypted path.
    """
    import small_sea_manager.manager as manager_module

    monkeypatch.setattr(manager_module, "NOTE_TO_SELF_SESSION_MODE", "passthrough")
