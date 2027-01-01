import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest
import respx
from small_sea_hub.cloud_errors import CloudSignInRequiredExn, CloudSignInUnavailableExn
from small_sea_hub.adapters.oauth import (DROPBOX_TOKEN_URL,
                                          is_token_expired,
                                          refresh_dropbox_token,
                                          refresh_google_token)

# ---- is_token_expired ----


def test_expired_when_none():
    assert is_token_expired(None) is True


def test_expired_when_past():
    past = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
    assert is_token_expired(past) is True


def test_expired_within_buffer():
    almost = (datetime.now(timezone.utc) + timedelta(minutes=3)).isoformat()
    assert is_token_expired(almost) is True


def test_not_expired():
    future = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    assert is_token_expired(future) is False


# ---- refresh_google_token ----


@respx.mock
def test_refresh_google_token():
    respx.post("https://oauth2.googleapis.com/token").mock(
        return_value=httpx.Response(
            200,
            json={
                "access_token": "new-google-token",
                "expires_in": 3600,
                "token_type": "Bearer",
            },
        )
    )

    token, expiry = refresh_google_token("cid", "csecret", "refresh123")
    assert token == "new-google-token"
    assert expiry  # is an ISO string
    # Verify the expiry is roughly 1 hour from now
    exp_dt = datetime.fromisoformat(expiry)
    assert exp_dt > datetime.now(timezone.utc) + timedelta(minutes=50)


@respx.mock
def test_refresh_google_token_failure():
    respx.post("https://oauth2.googleapis.com/token").mock(
        return_value=httpx.Response(401, json={"error": "invalid_grant"})
    )
    with pytest.raises(CloudSignInRequiredExn):
        refresh_google_token("cid", "csecret", "bad-refresh")


# ---- refresh_dropbox_token ----


@respx.mock
def test_refresh_dropbox_token():
    respx.post("https://api.dropbox.com/oauth2/token").mock(
        return_value=httpx.Response(
            200,
            json={
                "access_token": "new-dropbox-token",
                "expires_in": 14400,
                "token_type": "bearer",
            },
        )
    )

    token, expiry = refresh_dropbox_token("cid", "csecret", "refresh456")
    assert token == "new-dropbox-token"
    exp_dt = datetime.fromisoformat(expiry)
    assert exp_dt > datetime.now(timezone.utc) + timedelta(hours=3)


@respx.mock
def test_refresh_dropbox_token_failure():
    respx.post("https://api.dropbox.com/oauth2/token").mock(
        return_value=httpx.Response(401, json={"error": "invalid_grant"})
    )
    with pytest.raises(CloudSignInRequiredExn) as refused:
        refresh_dropbox_token("cid", "csecret", "bad-refresh")
    assert refused.value.details == {"provider_code": "invalid_grant"}


@respx.mock
def test_a_sign_in_without_a_secret_sends_none():
    route = respx.post(DROPBOX_TOKEN_URL).mock(
        return_value=httpx.Response(200, json={"access_token": "new", "expires_in": 14400}))
    refresh_dropbox_token("cid", None, "refresh")
    assert b"secret" not in route.calls.last.request.content


@pytest.mark.parametrize("answer", [
    httpx.ConnectError("offline"), httpx.Response(503), httpx.Response(429),
    httpx.Response(200, text="<html>"), httpx.Response(200, json={"access_token": "a"}), httpx.Response(200, json=[]),
], ids=["offline", "down", "busy", "html", "no expiry", "a list"])
@respx.mock
def test_a_token_service_that_may_recover_is_not_a_refusal(answer):
    respx.post(DROPBOX_TOKEN_URL).mock(side_effect=[answer])
    with pytest.raises(CloudSignInUnavailableExn):
        refresh_dropbox_token("cid", None, "refresh")
