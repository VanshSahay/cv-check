"""Login error handling — offline (stubbed HTTP)."""

import json

import pytest

from cybervidya_checker import auth
from cybervidya_checker.api import ApiError
from cybervidya_checker.auth import AuthError, login
from cybervidya_checker.config import Config

CFG = Config(username="u", password="p", student_id=1)


class FailingClient:
    """Stands in for ApiClient, raising the given ApiError from POST."""

    def __init__(self, error: ApiError):
        self._error = error

    def post(self, path, json_body=None, **kwargs):
        raise self._error


def _patch_client(monkeypatch, error):
    monkeypatch.setattr(auth, "ApiClient", lambda *a, **k: FailingClient(error))


def test_login_otp_rate_limit_gets_server_reason(monkeypatch):
    body = json.dumps({
        "error": {"code": "400 BAD_REQUEST0001",
                  "reason": "OTP generation limit reached. Please try again after 36 min(s) 8 sec(s)."}
    })
    _patch_client(monkeypatch, ApiError("POST /auth/encrypt/login -> HTTP 400", 400, body))
    with pytest.raises(AuthError, match="36 min\\(s\\) 8 sec"):
        login(CFG, code="123456")


def test_login_generic_error_is_auth_error(monkeypatch):
    _patch_client(monkeypatch, ApiError("POST /auth/encrypt/login -> HTTP 500", 500, "boom"))
    with pytest.raises(AuthError, match="Login request failed"):
        login(CFG)


def test_login_missing_token_raises(monkeypatch):
    class NoTokenClient:
        def post(self, path, json_body=None, **kwargs):
            return {"data": {}}
    monkeypatch.setattr(auth, "ApiClient", lambda *a, **k: NoTokenClient())
    with pytest.raises(AuthError, match="no token"):
        login(CFG, code="123456")
