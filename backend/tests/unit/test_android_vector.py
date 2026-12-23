"""The Android app's half of enrollment is tested against one exchange this box made
(android/boxlink/src/test/resources/enrollment.json). This keeps that file true: a change to the
QR, the MAC, the signed statement or the words fails here until the app follows."""

import json
import re
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec

from jbrain.owner_tunnel import enrollment, keys
from jbrain.owner_tunnel.words import WORDS

APP = Path(__file__).parents[3] / "android" / "boxlink" / "src"
pytestmark = pytest.mark.skipif(not APP.exists(), reason="no android/ in this checkout")


def test_the_apps_test_exchange_is_still_what_the_box_does() -> None:
    v = json.loads((APP / "test/resources/enrollment.json").read_text())
    reply, qr = v["reply"], json.loads(v["qr"])
    ca = x509.load_pem_x509_certificate(v["owner_ca"].encode())
    code = enrollment.b64url_decode(qr["code"])
    assert v["qr"] == enrollment.qr_payload(
        code,
        owner_ca_pin=keys.spki_pin(ca),
        lan_url=qr["lan"],
        lan_root_pin=qr["lanRoot"],
        public_url=qr["public"],
    )
    tag = enrollment.app_mac(code, v["csr"].encode())
    assert v["mac"] == enrollment.b64url(tag)
    issued = [reply[k].encode() for k in ("device_id", "cert", "owner_ca", "enroll_ca")]
    key = ca.public_key()
    assert isinstance(key, ec.EllipticCurvePublicKey)
    key.verify(
        enrollment.b64url_decode(reply["sig"]),
        enrollment.box_statement(v["qr"], tag, *issued),
        ec.ECDSA(hashes.SHA384()),
    )
    phone = keys.parse_device_csr(v["csr"].encode()).public_key()
    assert isinstance(phone, ec.EllipticCurvePublicKey)
    words = enrollment.fingerprint(keys.public_key_sha256(phone), reply["device_id"])
    assert v["words"] == list(words)


def test_the_app_has_the_boxs_word_list() -> None:
    kotlin = (APP / "main/java/com/jbrain/boxlink/Words.kt").read_text()
    assert " ".join(re.findall(r'^    "(.*)"', kotlin, re.M)).split() == list(WORDS)
