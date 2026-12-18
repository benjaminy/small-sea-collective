"""Micro tests for the provider-call timing lines that Experiments/real_providers reads."""

import logging
import re

import pytest

from small_sea_hub.adapters.base import SmallSeaStorageAdapter

LINE = re.compile(r"^provider call: (?P<who>.+) (?P<op>\S+) (?P<path>\S+) (?P<s>\d+\.\d{3}) s (?P<outcome>ok|failed)$")


class _Adapter(SmallSeaStorageAdapter):
    def __init__(self, fail=False):
        super().__init__("bucket")
        self.fail = fail

    def _download(self, path):
        if self.fail:
            raise RuntimeError("provider down")
        return True, b"x", "etag"

    def _upload(self, path, data, expected_etag, content_type):
        return False, None, "conflict"


def _lines(caplog):
    return [LINE.match(r.getMessage()).groupdict() for r in caplog.records
            if r.name == "small_sea_hub.provider_timing"]


def test_each_operation_logs_its_name_path_duration_and_outcome(caplog):
    caplog.set_level(logging.DEBUG, logger="small_sea_hub.provider_timing")
    adapter = _Adapter()
    adapter.download("latest-link.yaml")
    adapter.upload_fresh("L-1.yaml", b"x")
    adapter.upload_if_match("B-1.bundle", b"x", "*")
    adapter.upload_if_match("latest-link.yaml", b"x", "etag-1")
    assert [(l["who"], l["op"], l["path"], l["outcome"]) for l in _lines(caplog)] == [
        ("_Adapter", "download", "latest-link.yaml", "ok"),
        ("_Adapter", "create", "L-1.yaml", "failed"),
        ("_Adapter", "create", "B-1.bundle", "failed"),
        ("_Adapter", "upload_if_match", "latest-link.yaml", "failed"),
    ]


def test_an_operation_that_raises_still_logs_a_failure(caplog):
    caplog.set_level(logging.DEBUG, logger="small_sea_hub.provider_timing")
    with pytest.raises(RuntimeError):
        _Adapter(fail=True).download("signals.yaml")
    assert [l["outcome"] for l in _lines(caplog)] == ["failed"]
