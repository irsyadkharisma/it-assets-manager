import base64
import hmac
import hashlib
import os
import struct
import time
import urllib.parse
from io import BytesIO

try:
    import qrcode
except ImportError:  # pragma: no cover
    qrcode = None

TOTP_INTERVAL = 30
TOTP_DIGITS = 6

def generate_mfa_secret():
    raw = os.urandom(20)
    return base64.b32encode(raw).decode('utf-8').rstrip('=')

def _normalize_secret(secret):
    missing_padding = len(secret) % 8
    if missing_padding:
        secret += '=' * (8 - missing_padding)
    return secret

def _totp_counter(offset=0):
    return int(time.time() // TOTP_INTERVAL) + offset

def _hotp(secret, counter):
    key = base64.b32decode(_normalize_secret(secret), casefold=True)
    msg = struct.pack('>Q', counter)
    digest = hmac.new(key, msg, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code = struct.unpack(">I", digest[offset:offset+4])[0] & 0x7FFFFFFF
    return code % (10 ** TOTP_DIGITS)

def verify_totp(secret, token, window=1):
    if not secret or not token:
        return False
    try:
        token_int = int(token)
    except ValueError:
        return False
    for offset in range(-window, window + 1):
        if _hotp(secret, _totp_counter(offset)) == token_int:
            return True
    return False

def generate_totp_token(secret):
    return str(_hotp(secret, _totp_counter())).zfill(TOTP_DIGITS)

def otpauth_uri(secret, username, issuer="DLI IT Asset Manager"):
    label = urllib.parse.quote(f"{issuer}:{username}")
    issuer_enc = urllib.parse.quote(issuer)
    return f"otpauth://totp/{label}?secret={secret}&issuer={issuer_enc}"

def qr_data_uri(data):
    if not data or not qrcode:
        return None
    img = qrcode.make(data, box_size=6, border=2)
    buffer = BytesIO()
    img.save(buffer, format='PNG')
    encoded = base64.b64encode(buffer.getvalue()).decode('ascii')
    return f"data:image/png;base64,{encoded}"
