"""Config loading and validation."""

import json

import pytest

from cybervidya_checker.config import Config, ConfigError


def test_load_minimal(tmp_path):
    p = tmp_path / "config.json"
    p.write_text(json.dumps({"username": "202400000000000", "password": "pw", "student_id": 2483}))
    cfg = Config.load(str(p))
    assert cfg.username == "202400000000000"
    assert cfg.student_id == 2483
    assert cfg.notify_macos is True  # defaults apply


def test_unknown_keys_ignored(tmp_path):
    p = tmp_path / "config.json"
    p.write_text(json.dumps({"username": "u", "password": "p", "student_id": 1,
                             "someFutureKey": "x", "notify_macos": False}))
    cfg = Config.load(str(p))
    assert cfg.notify_macos is False
    assert not hasattr(cfg, "someFutureKey")


def test_student_id_string_coerced(tmp_path):
    p = tmp_path / "config.json"
    p.write_text(json.dumps({"username": "u", "password": "p", "student_id": "2483"}))
    assert Config.load(str(p)).student_id == 2483


def test_load_missing_raises(tmp_path):
    with pytest.raises(ConfigError):
        Config.load(str(tmp_path / "nope.json"))


def test_validate_required_fields(tmp_path):
    p = tmp_path / "config.json"
    p.write_text(json.dumps({"username": "u", "password": "p", "student_id": 1,
                             "imap_app_password": "x"}))
    cfg = Config.load(str(p))
    cfg.validate(need_email=False)  # ok
    cfg.student_id = 0
    with pytest.raises(ConfigError, match="student_id"):
        cfg.validate(need_email=False)


def test_validate_requires_email_source(tmp_path):
    p = tmp_path / "config.json"
    p.write_text(json.dumps({"username": "u", "password": "p", "student_id": 1}))
    cfg = Config.load(str(p))
    with pytest.raises(ConfigError, match="email"):
        cfg.validate(need_email=True)
