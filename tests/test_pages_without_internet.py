"""Micro tests that our web pages load their scripts from the app that serves them, not the internet."""

import re

import pytest
from fastapi.testclient import TestClient
from sandbox.main import create_app as sandbox_app
from small_sea_manager import provisioning
from small_sea_manager.web import create_app as manager_app
from ssc_files.web import create_app as files_app


@pytest.mark.parametrize("app", ["manager", "files", "sandbox"])
def test_page_brings_its_own_scripts(tmp_path, app):
    if app == "sandbox":
        sandbox = sandbox_app()
        sandbox.state.workspace = None  # as its startup would
        page = TestClient(sandbox)
    else:
        alice = provisioning.create_new_participant(tmp_path, "Alice")
        page = TestClient({"manager": manager_app, "files": files_app}[app](str(tmp_path), alice))
    html = page.get("/").text
    scripts = re.findall(r'<script[^>]*\ssrc="([^"]*)"', html)
    assert scripts and all(re.match(r"/(?!/)", src) for src in scripts)
    for src in scripts:
        reply = page.get(src)
        assert reply.status_code == 200 and "javascript" in reply.headers["content-type"]
        assert "htmx" in reply.text
