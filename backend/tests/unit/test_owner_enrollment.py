"""Enrolling a phone by QR on the box's own screen (docs/plans/OWNER_TUNNEL_PLAN.md §3.5,
wave A4): the window and its single-use code, the labeled MACs, device CSR signing, the
enroll route's home-network rule, and the wall's view of it all."""

import asyncio
import base64
import datetime as dt
import hashlib
import hmac
import json
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
from fastapi import HTTPException
from fastapi.testclient import TestClient

from jbrain.api import client_ip
from jbrain.api import endpoint as endpoint_api
from jbrain.auth import service as auth_service
from jbrain.cast.screens import Screens
from jbrain.cast.sidecar import Sidecar
from jbrain.config import Settings
from jbrain.db.session import SessionContext
from jbrain.main import create_app
from jbrain.owner_tunnel import enrollment, keys, pairing_tv
from jbrain.owner_tunnel.enrollment import Claim, Enrolled, EnrollmentWindow
from jbrain.owner_tunnel.pairing_tv import PairingTv
from jbrain.owner_tunnel.words import WORDS
from jbrain.settings_store import OWNER_ENROLL_SUBNET_KEY
from jbrain.storage import FsOwnerKeyFiles
from tests.unit.fakes import FakeAuthRepo
from tests.unit.test_owner_devices import FakeOwnerDeviceRepo

_DB = "postgresql+asyncpg://nobody@localhost:1/none"
_COOKIE = "jbrain_session"
PROXY = "172.18.0.3"
TUNNEL = "172.18.0.7"
PHONE_IP = "192.168.1.50"
WALL_TOKEN = b"wall-token"
_LAN = {"x-jbrain-ingress": "lan", "x-real-ip": PHONE_IP}


# --- the window ----------------------------------------------------------------------------


class _Clock:
    def __init__(self) -> None:
        self.now = dt.datetime(2026, 10, 17, 12, tzinfo=dt.UTC)

    def __call__(self) -> dt.datetime:
        return self.now


def test_an_armed_window_shows_its_code_until_it_lapses() -> None:
    clock = _Clock()
    window = EnrollmentWindow(clock)
    assert window.snapshot().state == "idle"
    expires = window.arm()
    snap = window.snapshot()
    assert (snap.state, snap.expires_at) == ("armed", expires)
    assert snap.code is not None and len(snap.code) == 32
    clock.now += enrollment.WINDOW
    assert window.snapshot().state == "idle"
    assert window.claim(lambda _c: True) is None


def test_arming_again_replaces_the_code() -> None:
    window = EnrollmentWindow(_Clock())
    window.arm()
    first = window.snapshot().code
    window.arm()
    assert window.snapshot().code not in (None, first)


def test_a_code_is_claimed_once_and_a_wrong_one_leaves_it_open() -> None:
    window = EnrollmentWindow(_Clock())
    window.arm()
    code = window.snapshot().code
    assert window.claim(lambda _c: False) is None
    assert window.snapshot().code == code
    claim = window.claim(lambda c: c == code)
    assert claim is not None and claim.code == code
    assert window.claim(lambda c: c == code) is None
    # A claimed window no longer shows its code: it can never be scanned twice.
    snap = window.snapshot()
    assert (snap.state, snap.code) == ("armed", None)


def _claimed(window: EnrollmentWindow) -> Claim:
    window.arm()
    claim = window.claim(lambda _c: True)
    assert claim is not None
    return claim


def test_the_enrolled_phone_is_shown_for_a_full_window() -> None:
    clock = _Clock()
    window = EnrollmentWindow(clock)
    claim = _claimed(window)
    clock.now += enrollment.WINDOW - dt.timedelta(seconds=5)
    window.record(claim, Enrolled("dev-0", ("acorn",)))
    snap = window.snapshot()
    assert (snap.state, snap.enrolled, snap.code) == (
        "enrolled",
        Enrolled("dev-0", ("acorn",)),
        None,
    )
    # Enrolled with five seconds left, the owner still has the whole window to compare.
    assert snap.expires_at == clock.now + enrollment.WINDOW
    window.close()
    assert window.snapshot().state == "idle"


def test_a_late_record_never_lands_on_another_window() -> None:
    clock = _Clock()
    window = EnrollmentWindow(clock)
    first = _claimed(window)
    second = _claimed(window)
    window.record(first, Enrolled("dev-0", ("first",)))
    assert window.snapshot().enrolled is None
    window.record(second, Enrolled("dev-1", ("second",)))
    assert window.snapshot().enrolled == Enrolled("dev-1", ("second",))


def test_a_claim_at_the_last_moment_still_shows_its_words() -> None:
    clock = _Clock()
    window = EnrollmentWindow(clock)
    window.arm()
    clock.now += enrollment.WINDOW - dt.timedelta(milliseconds=1)
    claim = window.claim(lambda _c: True)
    assert claim is not None
    clock.now += dt.timedelta(seconds=1)
    assert window.in_use()
    window.record(claim, Enrolled("dev-0", ("late",)))
    assert window.snapshot().enrolled == Enrolled("dev-0", ("late",))


def test_a_closed_window_takes_no_late_record() -> None:
    clock = _Clock()
    window = EnrollmentWindow(clock)
    claim = _claimed(window)
    window.close()
    window.record(claim, Enrolled("dev-0", ("late",)))
    assert window.snapshot().state == "idle"
    # Nor one that lapsed and was purged by the screen's poll before the insert returned.
    claim = _claimed(window)
    clock.now += 2 * enrollment.WINDOW
    assert window.snapshot().state == "idle"
    window.record(claim, Enrolled("dev-1", ("late",)))
    assert window.snapshot().state == "idle"


def test_a_failed_enrollment_closes_only_its_own_window() -> None:
    window = EnrollmentWindow(_Clock())
    stale = _claimed(window)
    window.arm()
    window.abandon(stale)
    assert window.snapshot().code is not None
    window.abandon(_claimed(window))
    assert window.snapshot().state == "idle"


def test_fingerprint_is_the_key_and_the_boxs_id_in_words() -> None:
    key = "00ff01" + "0" * 58
    # Fixed so the app's own copy of this can be checked against it.
    digest = hashlib.sha256(b"jbrain-enroll words\0" + bytes.fromhex(key) + b"dev-0").digest()
    words = enrollment.fingerprint(key, "dev-0")
    assert words == tuple(WORDS[b] for b in digest[:6])
    # The same key enrolled again reads differently, so matching words can't be prepared.
    assert enrollment.fingerprint(key, "dev-1") != words
    assert len(WORDS) == len(set(WORDS)) == 256


def test_the_two_macs_cannot_stand_in_for_each_other() -> None:
    code = b"k" * 32
    csr = b"csr"
    app = enrollment.app_mac(code, csr)
    assert app == hmac.new(code, b"jbrain-enroll app->box\0csr", hashlib.sha256).digest()
    # The box's MAC over the same bytes is different, so neither can be reflected.
    assert enrollment.box_mac(code, b"", csr) != app
    # Length-prefixed parts: moving bytes between certificates changes the MAC.
    assert enrollment.box_mac(code, app, b"ab", b"c") != enrollment.box_mac(code, app, b"a", b"bc")


def test_b64url_round_trips_with_or_without_padding() -> None:
    data = bytes(range(31))
    text = enrollment.b64url(data)
    assert "=" not in text
    assert enrollment.b64url_decode(text) == data
    assert enrollment.b64url_decode(text + "=") == data
    for bad in ("!!!!", "a+b/", "abc d"):
        with pytest.raises(ValueError):
            enrollment.b64url_decode(bad)


def test_qr_payload_is_compact_versioned_json() -> None:
    payload = enrollment.qr_payload(
        b"\x01" * 32,
        owner_ca_pin="O",
        lan_url="https://jbrain.local",
        lan_root_pin="L",
        public_url="https://example.test",
    )
    assert " " not in payload
    assert json.loads(payload) == {
        "v": 1,
        "code": enrollment.b64url(b"\x01" * 32),
        "ca": "O",
        "lan": "https://jbrain.local",
        "lanRoot": "L",
        "public": "https://example.test",
    }


# --- signing a phone's request ---------------------------------------------------------------


@pytest.fixture
def files(tmp_path: Path) -> FsOwnerKeyFiles:
    f = FsOwnerKeyFiles(tmp_path / "keys", tmp_path / "site")
    keys.ensure(f)
    return f


def _csr(key: Any = None, *, extensions: bool = False) -> tuple[bytes, ec.EllipticCurvePrivateKey]:
    key = key or ec.generate_private_key(ec.SECP384R1())
    builder = x509.CertificateSigningRequestBuilder().subject_name(
        x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "evil.example")])
    )
    if extensions:
        builder = builder.add_extension(x509.BasicConstraints(ca=True, path_length=None), True)
    csr = builder.sign(key, hashes.SHA384())
    return csr.public_bytes(serialization.Encoding.PEM), key


def test_a_phone_request_is_signed_as_a_client_cert_and_nothing_else(
    files: FsOwnerKeyFiles,
) -> None:
    pem, key = _csr(extensions=True)
    issued = keys.issue_device(files, keys.parse_device_csr(pem))
    cert = x509.load_pem_x509_certificate(issued.cert_pem)
    enroll_ca = x509.load_pem_x509_certificate(issued.enroll_ca_pem)
    cert.verify_directly_issued_by(enroll_ca)
    # The phone asked to be a CA called evil.example; it gets the box's subject and a leaf.
    assert cert.subject.rfc4514_string() == "CN=JBrain owner phone"
    assert cert.extensions.get_extension_for_class(x509.BasicConstraints).value.ca is False
    usage = cert.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value
    assert list(usage) == [ExtendedKeyUsageOID.CLIENT_AUTH]
    assert issued.key_hash == keys.public_key_sha256(key.public_key())
    assert issued.owner_ca_pem == files.read("owner-ca.crt")
    assert cert.not_valid_after_utc - cert.not_valid_before_utc > dt.timedelta(days=9 * 365)


def test_a_request_must_be_p384_and_self_signed() -> None:
    with pytest.raises(ValueError):
        keys.parse_device_csr(b"not a csr")
    # P-256 is what the phone's StrongBox makes; the box no longer accepts it.
    p256, _ = _csr(ec.generate_private_key(ec.SECP256R1()))
    with pytest.raises(ValueError, match="P-384"):
        keys.parse_device_csr(p256)
    rsa_pem, _ = _csr(rsa.generate_private_key(public_exponent=65537, key_size=2048))
    with pytest.raises(ValueError, match="P-384"):
        keys.parse_device_csr(rsa_pem)
    # Another key's signature over this request: whoever sent it does not hold the key.
    good, _ = _csr()
    forged = x509.load_pem_x509_csr(good)
    other = ec.generate_private_key(ec.SECP384R1())
    resigned = (
        x509.CertificateSigningRequestBuilder()
        .subject_name(forged.subject)
        .sign(other, hashes.SHA256())
        .public_bytes(serialization.Encoding.DER)
    )
    tampered = bytearray(resigned)
    tampered[-5] ^= 0xFF
    pem = (
        b"-----BEGIN CERTIFICATE REQUEST-----\n"
        + base64.encodebytes(bytes(tampered))
        + b"-----END CERTIFICATE REQUEST-----\n"
    )
    with pytest.raises(ValueError):
        keys.parse_device_csr(pem)


def test_no_owner_ca_no_signed_reply(tmp_path: Path) -> None:
    with pytest.raises(keys.KeysNotReady):
        keys.sign_as_owner_ca(FsOwnerKeyFiles(tmp_path / "k", tmp_path / "s"), b"x")


def test_no_keys_no_signing(tmp_path: Path) -> None:
    empty = FsOwnerKeyFiles(tmp_path / "k", tmp_path / "s")
    pem, _ = _csr()
    with pytest.raises(keys.KeysNotReady):
        keys.issue_device(empty, keys.parse_device_csr(pem))
    with pytest.raises(keys.KeysNotReady):
        keys.owner_ca_cert(empty)


def test_spki_pin_is_androids_pin_format(files: FsOwnerKeyFiles) -> None:
    cert = keys.owner_ca_cert(files)
    spki = cert.public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    assert keys.spki_pin(cert) == base64.b64encode(hashlib.sha256(spki).digest()).decode()


# --- the routes ------------------------------------------------------------------------------


class _Store:
    def __init__(self) -> None:
        self.values: dict[str, Any] = {}

    async def get(self, ctx: SessionContext, key: str, default: Any = None) -> Any:
        return self.values.get(key, default)

    async def upsert(self, ctx: SessionContext, key: str, value: Any) -> None:
        self.values[key] = value


class _Secrets:
    def __init__(self, name: str, token: bytes) -> None:
        self.name, self.token = name, token

    def read(self, name: str) -> bytes | None:
        return self.token if name == self.name else None


TV = "0f4e6b0a-6c1e-4b0a-9a5e-3f1a2b3c4d5e"
OTHER_TV = "1f4e6b0a-6c1e-4b0a-9a5e-3f1a2b3c4d5e"


class _Sidecar(Sidecar):
    """The cast sidecar: records what it was sent, and can refuse or act mid-cast."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.refuse: HTTPException | None = None
        self.during: Callable[[], None] = lambda: None
        self.not_yet = 0

    async def call(
        self,
        method: str,
        path: str,
        *,
        json: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
        content: bytes | Path | None = None,
        timeout_s: float = 0,
    ) -> dict[str, Any]:
        self.calls.append((path, json or {}))
        if self.refuse is not None:
            raise self.refuse
        self.during()
        if path.endswith("/stop") and self.not_yet:
            self.not_yet -= 1
            return {"stopped": False}
        return {"cast_id": f"c{len(self.calls)}", "stopped": True}

    @property
    def paths(self) -> list[str]:
        return [path for path, _ in self.calls]


class _Box:
    def __init__(
        self,
        client: TestClient,
        repo: FakeAuthRepo,
        phones: FakeOwnerDeviceRepo,
        store: _Store,
        app: Any,
        tv: "_Sidecar",
    ) -> None:
        self.client, self.repo, self.phones, self.store, self.app = client, repo, phones, store, app
        self.tv = tv

    @property
    def window(self) -> EnrollmentWindow:
        return self.app.state.owner_enrollment

    def owner(self) -> dict[str, str]:
        async def go() -> str:
            key = await auth_service.rotate_owner_key(self.repo)
            return await auth_service.login(self.repo, key, "t")

        return {"cookie": f"{_COOKIE}={asyncio.run(go())}"}

    def show(self, tv_id: str | None = None) -> Any:
        return self.client.post(
            "/api/owner-devices/enroll/show", json={"tv_id": tv_id}, headers=self.owner()
        )

    def settled(self) -> None:
        """Let the take-downs under way finish."""
        assert self.client.portal is not None
        self.client.portal.call(self.app.state.pairing_tv.settled)

    def wall(self) -> dict[str, str]:
        return {"authorization": f"Bearer {WALL_TOKEN.decode()}"}

    def enroll(
        self, pem: bytes, code: bytes, headers: dict[str, str] | None = None, label: str = "Pixel"
    ) -> Any:
        mac = enrollment.b64url(enrollment.app_mac(code, pem))
        return self.client.post(
            "/api/owner-devices/enroll",
            json={"csr": pem.decode(), "label": label, "mac": mac},
            headers=_LAN if headers is None else headers,
        )


@pytest.fixture
def box(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Box]:
    root_key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Caddy Local Authority")])
    now = dt.datetime.now(dt.UTC)
    root = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(root_key.public_key())
        .serial_number(1)
        .not_valid_before(now)
        .not_valid_after(now + dt.timedelta(days=1))
        .sign(root_key, hashes.SHA256())
    )
    monkeypatch.setattr(
        endpoint_api, "_lan_ca", lambda: root.public_bytes(serialization.Encoding.PEM).decode()
    )
    settings = Settings(
        secure_cookies=False,
        database_url=_DB,
        owner_keys_dir=str(tmp_path / "keys"),
        owner_site_dir=str(tmp_path / "site"),
        lan_addr="https://jbrain.local",
        public_base_url="https://jbrain.example",
    )
    keys.ensure(FsOwnerKeyFiles(settings.owner_keys_dir, settings.owner_site_dir))
    app = create_app(settings)
    repo, phones, store = FakeAuthRepo(), FakeOwnerDeviceRepo(), _Store()
    phones.auth = repo
    with (
        client_ip.pinned(proxy=(PROXY,), tunnel=(TUNNEL,)),
        TestClient(app, client=(PROXY, 1)) as c,
    ):
        app.state.auth_repo = repo
        app.state.owner_device_repo = phones
        app.state.settings_store = store
        # The pet routes' token is a different one, and opens nothing here.
        app.state.internal_secrets = _Secrets("wall", b"pet-token")
        app.state.enroll_secrets = _Secrets("wall-enroll", WALL_TOKEN)
        monkeypatch.setattr(pairing_tv, "CLEAR_AGAIN_S", 0.0)
        tv = _Sidecar()
        app.state.pairing_tv = PairingTv(Screens(tv))
        yield _Box(c, repo, phones, store, app, tv)


def _armed(box: _Box) -> bytes:
    box.window.arm()
    code = box.window.snapshot().code
    assert code is not None
    return code


def test_a_phone_enrolls_with_the_qr_code_and_can_check_the_reply(
    box: _Box, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    drawn: list[str] = []
    monkeypatch.setattr(pairing_tv.frame, "pairing", lambda qr: drawn.append(qr) or b"png")
    box.show(TV)
    qr = drawn[0]
    code = enrollment.b64url_decode(json.loads(qr)["code"])
    pem, key = _csr()
    resp = box.enroll(pem, code)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    # What the app does before it pins anything: the box's MAC over exactly what came back.
    app_tag = enrollment.app_mac(code, pem)
    covered = [body[k].encode() for k in ("device_id", "cert", "owner_ca", "enroll_ca")]
    expected = enrollment.box_mac(code, app_tag, *covered)
    assert hmac.compare_digest(enrollment.b64url_decode(body["mac"]), expected)
    # What a fake box, which knows the code of the QR it drew, cannot make: the owner CA's
    # signature. A device id of its own choosing, or a reply to another phone, fails it.
    # Checked with the CA the app has baked in, never the one the reply brings along.
    baked = keys.owner_ca_cert(FsOwnerKeyFiles(tmp_path / "keys", tmp_path / "site"))
    assert x509.load_pem_x509_certificate(covered[2]) == baked
    owner_ca = baked.public_key()
    assert isinstance(owner_ca, ec.EllipticCurvePublicKey)
    sig, how = enrollment.b64url_decode(body["sig"]), ec.ECDSA(hashes.SHA384())
    said = enrollment.box_statement(qr, app_tag, *covered)
    owner_ca.verify(sig, said, how)
    planted = qr.replace("https://jbrain.example", "https://evil.example")
    assert planted != qr
    fake_box = ec.generate_private_key(ec.SECP384R1()).sign(said, how)
    for their_sig, statement in (
        (sig, enrollment.box_statement(qr, app_tag, b"another-id", *covered[1:])),
        (sig, enrollment.box_statement(qr, b"\0" * 32, *covered)),
        (sig, enrollment.box_statement(planted, app_tag, *covered)),
        (fake_box, said),
    ):
        with pytest.raises(InvalidSignature):
            owner_ca.verify(their_sig, statement, how)
    key_hash = keys.public_key_sha256(key.public_key())
    (device,) = box.phones.devices
    assert (device.id, device.label, device.key_hash) == (body["device_id"], "Pixel", key_hash)
    assert body["words"] == list(enrollment.fingerprint(key_hash, body["device_id"]))
    # The box's screen now shows the same words for the owner to compare.
    screen = box.client.get("/internal/owner-enroll", headers=box.wall()).json()
    assert (screen["state"], screen["words"], screen["qr_svg"]) == ("enrolled", body["words"], None)


def test_the_code_is_single_use(box: _Box) -> None:
    code = _armed(box)
    assert box.enroll(_csr()[0], code).status_code == 200
    resp = box.enroll(_csr()[0], code)
    assert resp.status_code == 403
    assert len(box.phones.devices) == 1


def test_a_wrong_mac_is_refused_and_leaves_the_window_open(box: _Box) -> None:
    code = _armed(box)
    pem, _ = _csr()
    assert box.enroll(pem, b"x" * 32).status_code == 403
    # Signed over another request: the MAC binds the code to this CSR.
    other = _csr()[0]
    mac = enrollment.b64url(enrollment.app_mac(code, other))
    resp = box.client.post(
        "/api/owner-devices/enroll",
        json={"csr": pem.decode(), "label": "P", "mac": mac},
        headers=_LAN,
    )
    assert resp.status_code == 403
    assert box.enroll(pem, code).status_code == 200


def test_no_window_no_enrollment(box: _Box) -> None:
    assert box.enroll(_csr()[0], b"\0" * 32).status_code == 403


@pytest.mark.parametrize(
    "headers",
    [
        {"x-jbrain-ingress": "public", "x-real-ip": PHONE_IP},
        {"x-jbrain-ingress": "owner-tunnel", "x-real-ip": PHONE_IP},
        {"x-real-ip": PHONE_IP},
        # The LAN site reached through cloudflared: a repointed tunnel.
        {"x-jbrain-ingress": "lan", "x-real-ip": TUNNEL, "cf-connecting-ip": PHONE_IP},
        {"x-jbrain-ingress": "lan", "x-real-ip": PHONE_IP, "cf-connecting-ip": PHONE_IP},
        {"x-jbrain-ingress": "lan", "x-real-ip": "8.8.8.8"},
    ],
    ids=[
        "public",
        "owner-site",
        "no-ingress",
        "tunnel",
        "cf-header",
        "public-address",
    ],
)
def test_enrollment_is_lan_only(box: _Box, headers: dict[str, str]) -> None:
    code = _armed(box)
    resp = box.enroll(_csr()[0], code, headers)
    # The owner site's own device guard may refuse first; either way, nothing gets in.
    assert resp.status_code == 403
    # Refused before the code is touched.
    assert box.window.snapshot().code == code


def test_dockers_gateway_enrolls_only_with_a_code_read_in_the_house(box: _Box) -> None:
    gateway = {"x-jbrain-ingress": "lan", "x-real-ip": "172.18.0.1"}
    # Handed to a browser: whoever has the session may be anywhere, and can confirm too.
    assert box.show().status_code == 200
    code = box.window.snapshot().code
    assert code is not None
    pem = _csr()[0]
    assert box.enroll(pem, code, headers=gateway).status_code == 403
    assert box.enroll(pem, code).status_code == 200
    box.window.close()
    # On a TV or the box's screen. A code handed out before it was armed says nothing of it.
    box.window.arm()
    box.window.hand_out(code)
    assert not box.window.handed_out
    assert box.enroll(_csr()[0], _armed(box), headers=gateway).status_code == 200


def test_the_home_subnet_rule(box: _Box) -> None:
    code = _armed(box)
    box.store.values[OWNER_ENROLL_SUBNET_KEY] = "10.0.0.0/8"
    assert box.enroll(_csr()[0], code).status_code == 403
    box.store.values[OWNER_ENROLL_SUBNET_KEY] = "garbage"
    assert box.enroll(_csr()[0], code).status_code == 403
    box.store.values[OWNER_ENROLL_SUBNET_KEY] = "192.168.1.0/24"
    assert box.enroll(_csr()[0], code).status_code == 200


def test_a_bad_request_never_spends_the_code(box: _Box) -> None:
    code = _armed(box)
    resp = box.client.post(
        "/api/owner-devices/enroll",
        json={"csr": "nope", "label": "P", "mac": "AAAA"},
        headers=_LAN,
    )
    assert resp.status_code == 422
    resp = box.client.post(
        "/api/owner-devices/enroll",
        json={"csr": _csr()[0].decode(), "label": "P", "mac": "!!!"},
        headers=_LAN,
    )
    assert resp.status_code == 422
    assert box.enroll(_csr()[0], code, label="  ").status_code == 422
    assert box.enroll(_csr()[0], code, label="🦊" * 30).status_code == 422
    assert box.window.snapshot().code == code


def test_a_phone_key_already_on_record_is_a_conflict(box: _Box) -> None:
    pem, _ = _csr()
    assert box.enroll(pem, _armed(box)).status_code == 200
    box.window.close()
    assert box.enroll(pem, _armed(box)).status_code == 409
    # The spent window closes, so the screen asks for a new one instead of a blank QR.
    assert box.window.snapshot().state == "idle"


def test_without_keys_the_box_says_so(box: _Box, tmp_path: Path) -> None:
    box.app.state.settings.owner_keys_dir = str(tmp_path / "none")
    code = _armed(box)
    assert box.enroll(_csr()[0], code).status_code == 503
    assert box.window.snapshot().state == "idle"


def test_showing_a_code_is_owner_only(box: _Box) -> None:
    assert box.client.post("/api/owner-devices/enroll/show", json={}).status_code == 401
    assert box.client.post("/api/owner-devices/enroll/stop").status_code == 401
    assert box.client.get("/api/owner-devices/enroll/show").status_code == 401
    assert box.window.snapshot().state == "idle"


def test_a_session_cannot_arm_over_an_enrollment_in_flight(box: _Box) -> None:
    # Between the claim and the record (the phone's insert in flight) the screen shows no
    # code yet, but a re-arm would drop the words before they reach it.
    _armed(box)
    claim = box.window.claim(lambda _c: True)
    assert claim is not None
    resp = box.show()
    assert resp.status_code == 409
    box.window.record(claim, Enrolled("dev-0", ("words",)))
    assert box.window.snapshot().state == "enrolled"


def test_an_unexpected_failure_closes_the_window(
    box: _Box, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def create(label: str, key_hash: str, public_key: bytes) -> Any:
        raise RuntimeError("database gone")

    monkeypatch.setattr(box.phones, "create", create)
    code = _armed(box)
    with pytest.raises(RuntimeError):
        box.enroll(_csr()[0], code)
    assert box.window.snapshot().state == "idle"


def test_words_waiting_to_be_compared_cannot_be_cleared(box: _Box) -> None:
    assert box.enroll(_csr()[0], _armed(box)).status_code == 200
    resp = box.show()
    assert resp.status_code == 409
    assert box.window.snapshot().state == "enrolled"
    # Nor at the box: whatever shares its loopback could otherwise hide a phone it enrolled.
    assert box.client.post("/internal/owner-enroll/close", headers=box.wall()).status_code == 409
    assert box.window.snapshot().state == "enrolled"


def test_enrollment_is_rate_limited_per_address(box: _Box) -> None:
    for _ in range(10):
        assert box.enroll(b"x", b"k" * 32).status_code == 422
    assert box.enroll(b"x", b"k" * 32).status_code == 429
    other = {**_LAN, "x-real-ip": "192.168.1.51"}
    assert box.enroll(b"x", b"k" * 32, other).status_code == 422


# --- showing the code from Settings ----------------------------------------------------------


def test_the_code_comes_back_as_a_qr_when_no_tv_is_picked(box: _Box) -> None:
    resp = box.show()
    assert resp.status_code == 200
    assert resp.json()["qr_svg"].startswith("<svg")
    assert resp.headers["cache-control"] == "no-store"
    left = dt.datetime.fromisoformat(resp.json()["expires_at"]) - dt.datetime.now(dt.UTC)
    assert dt.timedelta(minutes=4, seconds=50) < left <= dt.timedelta(minutes=5)
    assert box.tv.calls == []


def test_the_qr_contents_come_back_beside_the_picture_for_a_watch(box: _Box) -> None:
    # A watch has no camera: the phone app passes these on (WATCH_APP_PLAN.md W1). They are
    # the window's own one-time code, and enroll a device exactly as a scan of the picture.
    resp = box.show()
    assert resp.status_code == 200
    held = json.loads(resp.json()["qr_text"])
    code = box.window.snapshot().code
    assert code is not None
    assert held["code"] == enrollment.b64url(code)
    assert set(held) == {"v", "code", "ca", "lan", "lanRoot", "public"}
    assert box.enroll(_csr()[0], code).status_code == 200


def test_a_picked_tv_shows_the_code_and_the_pwa_does_not_get_it(box: _Box) -> None:
    resp = box.show(TV)
    assert resp.status_code == 200 and resp.json()["qr_svg"] is None
    assert resp.json()["qr_text"] is None
    ((path, sent),) = box.tv.calls
    assert path == f"/tvs/{TV}/cast" and sent["seconds"] == 300
    assert base64.b64decode(sent["image_b64"]).startswith(b"\x89PNG")
    assert box.window.snapshot().state == "armed"


def test_a_scan_takes_the_code_off_the_tv(box: _Box) -> None:
    box.show(TV)
    code = box.window.snapshot().code
    assert code is not None
    assert box.enroll(_csr()[0], code).status_code == 200
    box.settled()
    assert box.tv.calls[-1] == (f"/tvs/{TV}/stop", {"cast_id": "c1"})


def test_an_enrollment_that_fails_still_clears_the_tv(box: _Box, tmp_path: Path) -> None:
    box.show(TV)
    code = box.window.snapshot().code
    assert code is not None
    box.app.state.settings.owner_keys_dir = str(tmp_path / "none")
    assert box.enroll(_csr()[0], code).status_code == 503
    box.settled()
    assert box.tv.paths[-1] == f"/tvs/{TV}/stop"


def _stop(box: _Box) -> None:
    resp = box.client.post("/api/owner-devices/enroll/stop", headers=box.owner())
    assert resp.status_code == 204
    box.settled()


def test_stop_ends_the_code_and_clears_the_tv(box: _Box) -> None:
    box.show(TV)
    _stop(box)
    assert box.window.snapshot().state == "idle"
    assert box.tv.paths == [f"/tvs/{TV}/cast", f"/tvs/{TV}/stop"]
    # Nothing is up any more, so a second stop asks the TV for nothing.
    _stop(box)
    assert len(box.tv.calls) == 2


def test_the_page_can_find_a_code_it_left_up(box: _Box) -> None:
    def showing() -> dict[str, Any]:
        return box.client.get("/api/owner-devices/enroll/show", headers=box.owner()).json()

    assert showing() == {"expires_at": None, "tv_id": None}
    until = box.show(TV).json()["expires_at"]
    # Where and until when, never the code.
    assert showing() == {"expires_at": until, "tv_id": TV}
    box.show()
    assert showing()["tv_id"] is None and showing()["expires_at"]
    # Scanned, its phone not on the list yet: the page must not stop looking.
    code = _armed(box)
    assert box.window.claim(lambda c: c == code) is not None
    assert showing()["expires_at"]
    # On the list: the banner takes over from here.
    assert box.enroll(_csr()[0], _armed(box)).status_code == 200
    assert showing() == {"expires_at": None, "tv_id": None}


def test_a_code_refused_a_second_showing_takes_its_dead_first_down(box: _Box) -> None:
    def refuse_casts() -> None:
        if box.tv.paths[-1].endswith("/cast"):
            raise HTTPException(409, {"why": "Pair a phone"})

    box.show(TV)
    box.tv.during = refuse_casts
    assert box.show(TV).status_code == 409
    box.settled()
    assert box.tv.calls[-1] == (f"/tvs/{TV}/stop", {"cast_id": "c1"})


def test_a_tv_still_waking_is_asked_again_to_clear(box: _Box) -> None:
    box.show(TV)
    box.tv.not_yet = 2
    _stop(box)
    assert box.tv.paths == [f"/tvs/{TV}/cast", *[f"/tvs/{TV}/stop"] * 3]


def test_stop_keeps_the_words_of_a_phone_just_added(box: _Box) -> None:
    assert box.enroll(_csr()[0], _armed(box)).status_code == 200
    resp = box.client.post("/api/owner-devices/enroll/stop", headers=box.owner())
    assert resp.status_code == 204
    assert box.window.snapshot().state == "enrolled"


def test_closing_at_the_box_clears_the_tv_too(box: _Box) -> None:
    box.show(TV)
    assert box.client.post("/internal/owner-enroll/close", headers=box.wall()).status_code == 204
    box.settled()
    assert box.tv.paths[-1] == f"/tvs/{TV}/stop"


@pytest.mark.parametrize(
    ("refusal", "words"),
    [
        (HTTPException(409, {"why": "Netflix · playing"}), "in use: Netflix · playing"),
        (HTTPException(404, {"error": "no TV"}), "can't see that TV"),
        (HTTPException(503, "unreachable"), "couldn't reach that TV"),
    ],
)
def test_a_tv_that_refuses_leaves_no_code_open(
    box: _Box, refusal: HTTPException, words: str
) -> None:
    box.tv.refuse = refusal
    resp = box.show(TV)
    assert resp.status_code == 409 and words in resp.json()["detail"]
    assert box.window.snapshot().state == "idle"


def test_a_take_down_asked_for_while_the_tv_wakes_runs_once_it_is_up(box: _Box) -> None:
    def stopped() -> None:
        if box.tv.paths[-1].endswith("/cast"):
            box.app.state.pairing_tv.take_down_soon()

    box.tv.during = stopped
    assert box.show(TV).status_code == 200
    box.settled()
    assert box.tv.paths == [f"/tvs/{TV}/cast", f"/tvs/{TV}/stop"]


def test_a_failed_cast_never_ends_a_newer_code(box: _Box) -> None:
    def newer() -> None:
        box.window.arm()
        raise HTTPException(503, "timed out")

    box.tv.during = newer
    assert box.show(TV).status_code == 409
    assert box.window.snapshot().state == "armed"


def test_a_code_stopped_before_its_turn_is_never_cast(
    box: _Box, monkeypatch: pytest.MonkeyPatch
) -> None:
    def draw(payload: str) -> bytes:
        box.window.close()
        return b"png"

    monkeypatch.setattr(pairing_tv.frame, "pairing", draw)
    resp = box.show(TV)
    assert resp.status_code == 409 and "stopped or used" in resp.json()["detail"]
    assert box.tv.calls == []


def test_moving_the_code_clears_the_tv_it_was_on(box: _Box) -> None:
    box.show(TV)
    box.show(OTHER_TV)
    box.settled()
    assert sorted(box.tv.paths) == sorted(
        [f"/tvs/{TV}/cast", f"/tvs/{TV}/stop", f"/tvs/{OTHER_TV}/cast"]
    )
    box.show()
    box.settled()
    assert box.tv.paths[-1] == f"/tvs/{OTHER_TV}/stop"


def test_only_our_own_code_is_replaced(box: _Box) -> None:
    # `replace` would let the first one take over a video the box is casting there.
    box.show(TV)
    box.show(TV)
    assert [sent["replace"] for _, sent in box.tv.calls] == [False, "c1"]


def test_a_tv_that_cannot_be_cleared_is_not_an_error(box: _Box) -> None:
    box.show(TV)
    box.tv.refuse = HTTPException(503, "gone")
    _stop(box)
    assert len(box.tv.calls) == 1 + pairing_tv.CLEAR_TRIES


def test_no_code_is_shown_when_there_is_no_qr_to_make(
    box: _Box, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(endpoint_api, "_lan_ca", lambda: "")
    resp = box.show()
    assert resp.status_code == 503 and "no LAN site" in resp.json()["detail"]
    assert box.window.snapshot().state == "idle"


@pytest.mark.parametrize("tv_id", ["../stop", "", "x" * 36])
def test_a_tv_id_is_only_ever_an_id(box: _Box, tv_id: str) -> None:
    assert box.show(tv_id).status_code == 422
    assert box.tv.calls == []


@pytest.mark.parametrize("done", ["confirm", "revoke"])
def test_settling_a_phone_frees_the_window_for_the_next(box: _Box, done: str) -> None:
    device = box.enroll(_csr()[0], _armed(box)).json()["device_id"]
    # Another phone's row says nothing about this window.
    box.window.settle("dev-other")
    assert box.show().status_code == 409

    resp = box.client.post(f"/api/owner-devices/{device}/{done}", headers=box.owner())
    assert resp.status_code == 204
    assert box.show().status_code == 200


# --- the box's screen ------------------------------------------------------------------------


def test_the_screen_shows_a_qr_only_while_the_code_is_unused(box: _Box) -> None:
    assert box.client.get("/internal/owner-enroll", headers=box.wall()).json()["state"] == "idle"
    _armed(box)
    screen = box.client.get("/internal/owner-enroll", headers=box.wall()).json()
    assert screen["state"] == "armed"
    assert screen["qr_svg"].startswith('<svg xmlns="http://www.w3.org/2000/svg"')
    assert screen["problem"] is None


def test_the_screen_needs_a_lan_site(box: _Box, monkeypatch: pytest.MonkeyPatch) -> None:
    _armed(box)
    monkeypatch.setattr(endpoint_api, "_lan_ca", lambda: "")
    screen = box.client.get("/internal/owner-enroll", headers=box.wall()).json()
    assert (screen["qr_svg"], screen["problem"]) == (None, "this box has no LAN site")


def test_an_unreadable_lan_root_is_a_problem_not_a_crash(
    box: _Box, monkeypatch: pytest.MonkeyPatch
) -> None:
    _armed(box)
    monkeypatch.setattr(
        endpoint_api,
        "_lan_ca",
        lambda: "-----BEGIN CERTIFICATE-----\nAAAA\n-----END CERTIFICATE-----\n",
    )
    screen = box.client.get("/internal/owner-enroll", headers=box.wall()).json()
    assert (screen["qr_svg"], screen["problem"]) == (
        None,
        "the LAN site's certificate cannot be read",
    )


def test_the_screen_needs_the_keys(box: _Box, tmp_path: Path) -> None:
    _armed(box)
    box.app.state.settings.owner_keys_dir = str(tmp_path / "none")
    screen = box.client.get("/internal/owner-enroll", headers=box.wall()).json()
    assert (screen["qr_svg"], screen["problem"]) == (None, "the box's keys are not made yet")


def test_the_qr_holds_the_pins_the_app_trusts(box: _Box, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[str] = []
    real = enrollment.qr_payload

    def spy(code: bytes, **kw: str) -> str:
        out = real(code, **kw)
        seen.append(out)
        return out

    monkeypatch.setattr(enrollment, "qr_payload", spy)
    code = _armed(box)
    box.client.get("/internal/owner-enroll", headers=box.wall())
    (payload,) = [json.loads(s) for s in seen]
    files = FsOwnerKeyFiles(
        box.app.state.settings.owner_keys_dir, box.app.state.settings.owner_site_dir
    )
    lan_root = x509.load_pem_x509_certificate(endpoint_api._lan_ca().encode())
    assert payload == {
        "v": 1,
        "code": enrollment.b64url(code),
        "ca": keys.spki_pin(keys.owner_ca_cert(files)),
        "lan": "https://jbrain.local",
        "lanRoot": keys.spki_pin(lan_root),
        "public": "https://jbrain.example",
    }


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/internal/owner-enroll"),
        ("POST", "/internal/owner-enroll/close"),
        ("POST", "/internal/owner-enroll/reject"),
    ],
)
def test_the_screen_routes_need_the_wall_token(box: _Box, method: str, path: str) -> None:
    assert box.client.request(method, path).status_code == 401
    bad = {"authorization": "Bearer nope"}
    assert box.client.request(method, path, headers=bad).status_code == 401
    # Not the pet routes' token, which the cast sidecar and mosquitto can also read.
    pet = {"authorization": "Bearer pet-token"}
    assert box.client.request(method, path, headers=pet).status_code == 401


def test_the_box_keyboard_closes_but_never_arms(box: _Box) -> None:
    assert box.client.post("/internal/owner-enroll/arm", headers=box.wall()).status_code == 404
    _armed(box)
    assert box.client.post("/internal/owner-enroll/close", headers=box.wall()).status_code == 204
    assert box.window.snapshot().state == "idle"


def test_a_mismatch_on_the_screen_revokes_the_phone(box: _Box) -> None:
    assert box.client.post("/internal/owner-enroll/reject", headers=box.wall()).status_code == 404
    assert box.enroll(_csr()[0], _armed(box)).status_code == 200
    # Whatever the phone has open over the owner site is woken to be re-checked.
    woken = asyncio.Event()
    box.app.state.owner_device_watchers = {box.phones.devices[0].id: {woken}}
    assert box.client.post("/internal/owner-enroll/reject", headers=box.wall()).status_code == 204
    assert woken.is_set()
    assert box.phones.devices[0].revoked_at is not None
    assert box.window.snapshot().state == "idle"


# --- the home subnet setting -----------------------------------------------------------------


def test_the_subnet_is_set_from_the_lan_only(box: _Box) -> None:
    owner = box.owner()
    put = box.client.put(
        "/api/owner-devices/enroll/subnet",
        json={"subnet": "192.168.1.7/24"},
        headers={**owner, **_LAN},
    )
    assert put.json() == {"subnet": "192.168.1.0/24"}
    assert box.client.get("/api/owner-devices/enroll/subnet", headers=owner).json() == {
        "subnet": "192.168.1.0/24"
    }
    public = {**owner, "x-jbrain-ingress": "public"}
    resp = box.client.put("/api/owner-devices/enroll/subnet", json={"subnet": ""}, headers=public)
    assert resp.status_code == 401  # a browser's owner session is refused from there
    tunnel = {**owner, "x-jbrain-ingress": "lan", "x-real-ip": TUNNEL}
    resp = box.client.put("/api/owner-devices/enroll/subnet", json={"subnet": ""}, headers=tunnel)
    assert resp.status_code == 401  # a browser's owner session is refused from there
    gateway = {**tunnel, "x-real-ip": "172.18.0.1"}
    resp = box.client.put("/api/owner-devices/enroll/subnet", json={"subnet": ""}, headers=gateway)
    assert resp.status_code == 401  # docker's gateway is not certainly home either
    # A wrong one, which leaves this phone out, can still be put right from home.
    for subnet in ("10.9.0.0/24", "192.168.1.0/24"):
        put = box.client.put(
            "/api/owner-devices/enroll/subnet",
            json={"subnet": subnet},
            headers={**owner, **_LAN},
        )
        assert put.json() == {"subnet": subnet}
    bad = box.client.put(
        "/api/owner-devices/enroll/subnet", json={"subnet": "nope"}, headers={**owner, **_LAN}
    )
    assert bad.status_code == 422
    cleared = box.client.put(
        "/api/owner-devices/enroll/subnet", json={"subnet": " "}, headers={**owner, **_LAN}
    )
    assert cleared.json() == {"subnet": ""}


def test_a_revoke_kicks_by_the_rows_own_spelling_of_the_id() -> None:
    from jbrain.api.owner_devices import _canonical

    row = "0b9c7b1e-6f0e-4c39-9a35-2f3b9f1f4d10"
    assert _canonical(row.upper()) == row
    assert _canonical("{" + row + "}") == row
    assert _canonical("dev-0") == "dev-0"


# --- the public base URL (A5c) -------------------------------------------------------------


def test_the_public_url_is_set_from_home_only(box: _Box) -> None:
    owner = box.owner()
    assert box.client.get("/api/owner-devices/public-url", headers=owner).json() == {
        "url": "",
        "env_url": "https://jbrain.example",
    }
    put = box.client.put(
        "/api/owner-devices/public-url",
        json={"url": " https://brain.example.net/ "},
        headers={**owner, **_LAN},
    )
    assert put.json() == {"url": "https://brain.example.net", "env_url": "https://jbrain.example"}
    public = {**owner, "x-jbrain-ingress": "public"}
    resp = box.client.put("/api/owner-devices/public-url", json={"url": ""}, headers=public)
    assert resp.status_code == 401  # a browser's owner session is refused from there
    gateway = {**owner, "x-jbrain-ingress": "lan", "x-real-ip": "172.18.0.1"}
    resp = box.client.put("/api/owner-devices/public-url", json={"url": ""}, headers=gateway)
    assert resp.status_code == 401  # docker's gateway is not certainly home either
    tunnel = {**owner, "x-jbrain-ingress": "lan", "x-real-ip": TUNNEL}
    resp = box.client.put("/api/owner-devices/public-url", json={"url": ""}, headers=tunnel)
    assert resp.status_code == 401  # a browser's owner session is refused from there
    bad = box.client.put(
        "/api/owner-devices/public-url",
        json={"url": "http://evil.example"},
        headers={**owner, **_LAN},
    )
    assert bad.status_code == 422
    assert box.client.get("/api/owner-devices/public-url", headers=owner).json()["url"] == (
        "https://brain.example.net"
    )
    assert box.client.get("/api/owner-devices/public-url").status_code == 401


def test_the_qr_uses_the_owners_public_url(box: _Box, monkeypatch: pytest.MonkeyPatch) -> None:
    owner = box.owner()
    box.client.put(
        "/api/owner-devices/public-url",
        json={"url": "https://brain.example.net"},
        headers={**owner, **_LAN},
    )
    seen: list[str] = []
    real = enrollment.qr_payload

    def spy(code: bytes, **kw: str) -> str:
        seen.append(kw["public_url"])
        return real(code, **kw)

    monkeypatch.setattr(enrollment, "qr_payload", spy)
    _armed(box)
    box.client.get("/internal/owner-enroll", headers=box.wall())
    assert seen == ["https://brain.example.net"]
