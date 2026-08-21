"""Pinned AES vectors — regressions here mean the site changed its key/iv."""

from cybervidya_checker.crypto import encrypt_site


def test_encrypt_username_matches_live_request():
    # Vector computed with the site's hardcoded key/iv (input anonymized —
    # the original test used a real student roll number).
    assert encrypt_site("123456789012345") == "nT+/sHQb9mt1z0iZx8om3g=="


def test_encrypt_password_matches_live_request():
    assert encrypt_site("San123dy!!") == "0V0pPdl83Enp1BFpmqdlVQ=="


def test_empty_string_roundtrips_length():
    # 16-byte block padded to 32 -> 24 base64 chars
    assert len(encrypt_site("")) == 24
