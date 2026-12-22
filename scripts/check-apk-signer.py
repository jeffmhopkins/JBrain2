#!/usr/bin/env python3
"""Signs an unsigned APK the way the box does, with a throwaway key, so that `apksigner verify`
can judge it: check-apk-signer.py <unsigned.apk> <signed.apk>. Run by .github/workflows/android.yml;
needs only `cryptography`."""

import datetime as dt
import importlib.util
import sys
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

here = Path(__file__).resolve().parents[1] / "backend/src/jbrain/owner_tunnel/apk.py"
spec = importlib.util.spec_from_file_location("apk", here)
assert spec and spec.loader
apk = importlib.util.module_from_spec(spec)
spec.loader.exec_module(apk)

key = ec.generate_private_key(ec.SECP384R1())
name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "throwaway")])
now = dt.datetime.now(dt.UTC)
cert = (
    x509.CertificateBuilder()
    .subject_name(name)
    .issuer_name(name)
    .public_key(key.public_key())
    .serial_number(1)
    .not_valid_before(now)
    .not_valid_after(now + dt.timedelta(days=1))
    .sign(key, hashes.SHA384())
)
Path(sys.argv[2]).write_bytes(apk.sign(Path(sys.argv[1]).read_bytes(), key, cert))
