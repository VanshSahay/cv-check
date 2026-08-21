"""AES encryption mirroring the CyberVidya site's JS (CryptoJS AES-CBC-Pkcs7).

The key/iv are hardcoded in the site's Angular bundle (Rc.cipherkey / Rc.cipheriv),
so client-side encryption is fully reproducible. Verified byte-identical against
the site's own requests.
"""

from __future__ import annotations

import base64

from Crypto.Cipher import AES

SITE_KEY = base64.b64decode("NPdLWA5w7yFQhPeUuKmO/A==")
SITE_IV = base64.b64decode("bV5V6nK4phvQG9ZhkAjugQ==")


def encrypt_site(plain: str) -> str:
    """AES-128-CBC (PKCS7) -> base64, matching CryptoJS.AES.encrypt(...).toString()."""
    pad = 16 - (len(plain.encode()) % 16)
    padded = plain.encode() + bytes([pad]) * pad
    cipher = AES.new(SITE_KEY, AES.MODE_CBC, SITE_IV)
    return base64.b64encode(cipher.encrypt(padded)).decode()
