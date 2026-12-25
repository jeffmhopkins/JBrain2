"""The Android app this box signs and hands out (jbrain.owner_tunnel.apk and app_release).
`.github/workflows/android.yml` has Google's apksigner judge the same signing code; these tests
read the signature back on their own."""

import hashlib
import io
import json
import struct
import zipfile
from pathlib import Path

import httpx
import pytest
from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

from jbrain import cli
from jbrain.owner_tunnel import apk, app_release, keys
from jbrain.storage import FsOwnerKeyFiles


@pytest.fixture
def files(tmp_path: Path) -> FsOwnerKeyFiles:
    return FsOwnerKeyFiles(tmp_path / "private", tmp_path / "shared")


def _apk(filler: int = 0) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("AndroidManifest.xml", "manifest")
        z.writestr("big", b"\x01" * filler)
    return out.getvalue()


def _take(data: bytes) -> tuple[bytes, bytes]:
    size = struct.unpack_from("<L", data)[0]
    return data[4 : 4 + size], data[4 + size :]


def _verify(signed: bytes) -> x509.Certificate:
    """What Android does with a v3 block; raises when it would refuse the file."""
    offset = struct.unpack_from("<L", signed, len(signed) - 6)[0]
    assert signed[offset - 16 : offset] == b"APK Sig Block 42"
    size = struct.unpack_from("<Q", signed, offset - 24)[0]
    start = offset - size - 8
    assert struct.unpack_from("<Q", signed, start)[0] == size
    pair_size, block_id = struct.unpack_from("<QL", signed, start + 8)
    assert block_id == 0xF05368C0 and pair_size == size - 32
    signer, rest = _take(_take(signed[start + 20 : offset - 24])[0])
    assert rest == b""
    data, rest = _take(signer)
    assert rest[:8] == struct.pack("<2L", 28, 0x7FFFFFFF)
    signatures, rest = _take(rest[8:])
    spki, rest = _take(rest)
    assert rest == b""
    one = _take(signatures)[0]
    assert one[:4] == struct.pack("<L", 0x0202)
    key = serialization.load_der_public_key(spki)
    assert isinstance(key, ec.EllipticCurvePublicKey)
    key.verify(_take(one[4:])[0], data, ec.ECDSA(hashes.SHA512()))

    digests, rest = _take(data)
    certs, rest = _take(rest)
    cert = x509.load_der_x509_certificate(_take(certs)[0])
    assert cert.public_key() == key
    end = bytearray(signed[-22:])
    struct.pack_into("<L", end, 16, start)
    pieces = []
    for section in (signed[:start], signed[offset:-22], bytes(end)):
        for at in range(0, len(section), 1 << 20):
            piece = section[at : at + (1 << 20)]
            pieces.append(hashlib.sha512(b"\xa5" + struct.pack("<L", len(piece)) + piece).digest())
    whole = hashlib.sha512(b"\x5a" + struct.pack("<L", len(pieces)) + b"".join(pieces)).digest()
    if _take(_take(digests)[0][4:])[0] != whole:
        raise InvalidSignature
    return cert


@pytest.mark.parametrize("filler", [0, 3 << 20])
def test_a_signed_app_verifies_and_still_opens(files: FsOwnerKeyFiles, filler: int) -> None:
    keys.ensure(files)
    key, cert = keys.app_signer(files)
    signed = apk.sign(_apk(filler), key, cert)
    assert _verify(signed) == cert
    with zipfile.ZipFile(io.BytesIO(signed)) as z:
        assert z.testzip() is None and z.read("AndroidManifest.xml") == b"manifest"
    changed = bytearray(signed)
    changed[40] ^= 1
    with pytest.raises(InvalidSignature):
        _verify(bytes(changed))


def test_only_a_whole_unsigned_zip_is_signed(files: FsOwnerKeyFiles) -> None:
    keys.ensure(files)
    key, cert = keys.app_signer(files)
    whole = _apk()
    commented = io.BytesIO(whole)
    with zipfile.ZipFile(commented, "a") as z:
        z.comment = b"PK"
    for bad in (
        b"",
        b"x" * 100,
        whole[:-1],
        b"extra" + whole,
        commented.getvalue(),
        apk.sign(whole, key, cert),
    ):
        with pytest.raises(apk.NotAnApk):
            apk.sign(bad, key, cert)


def test_the_signing_key_is_private_kept_and_replaced_only_when_unusable(
    files: FsOwnerKeyFiles, tmp_path: Path
) -> None:
    with pytest.raises(keys.KeysNotReady):
        keys.app_signer(files)
    assert "app signing key" in keys.ensure(files)
    _, cert = keys.app_signer(files)
    assert (tmp_path / "private" / "app-signer.key").stat().st_mode & 0o777 == 0o600
    assert not (tmp_path / "shared" / "app-signer.key").exists()
    # Past its dates too: Android ignores them, and a new key would end every phone's updates.
    late = cert.not_valid_after_utc.replace(year=cert.not_valid_after_utc.year + 1)
    keys.ensure(files, now=late)
    assert keys.app_signer(files)[1] == cert
    files.write("app-signer.key", b"garbage")
    assert "app signing key" in keys.ensure(files)
    assert keys.app_signer(files)[1] != cert


class GitHub:
    def __init__(self, version: int = 7, data: bytes | None = None) -> None:
        self.data = _apk() if data is None else data
        self.meta = json.dumps(
            {"version": version, "sha256": hashlib.sha256(self.data).hexdigest()}
        ).encode()
        self.asked: list[str] = []

    def client(self) -> httpx.Client:
        def answer(request: httpx.Request) -> httpx.Response:
            name = str(request.url).rsplit("/", 1)[1]
            self.asked.append(name)
            return httpx.Response(200, content=self.meta if name.endswith("json") else self.data)

        return httpx.Client(transport=httpx.MockTransport(answer))


def test_sync_signs_a_newer_build_once(files: FsOwnerKeyFiles) -> None:
    keys.ensure(files)
    assert app_release.signed_apk(files) is None
    hub = GitHub(7)
    assert app_release.sync(files, hub.client()) == "signed version 7"
    found = app_release.signed_apk(files)
    assert found is not None and found[0].version == 7 and found[0].size == len(found[1])
    assert _verify(found[1]) == keys.app_signer(files)[1]

    hub.asked.clear()
    assert app_release.sync(files, hub.client()) == "version 7 is current"
    assert hub.asked == ["jbrain-unsigned.json"]
    # One absurd version, taken once, doesn't keep the real ones out.
    assert app_release.sync(files, GitHub(10**12, _apk(1)).client()) == f"signed version {10**12}"
    assert app_release.sync(files, GitHub(8, _apk(2)).client()) == "signed version 8"


def test_sync_signs_again_after_a_new_key_or_a_half_written_app(files: FsOwnerKeyFiles) -> None:
    keys.ensure(files)
    app_release.sync(files, GitHub(7).client())
    files.write("app-signer.key", b"gone")
    assert app_release.current(files) is None
    keys.ensure(files)
    # The old key's build is not handed out while GitHub can't be reached for a new one.
    assert app_release.current(files) is None and app_release.signed_apk(files) is None
    assert app_release.sync(files, GitHub(7).client()) == "signed version 7"
    files.write("app.apk", b"half")
    assert app_release.signed_apk(files) is None
    assert app_release.sync(files, GitHub(7).client()) == "signed version 7"
    files.write("app.json", b"[]")
    assert app_release.current(files) is None


def test_sync_refuses_what_does_not_match(
    files: FsOwnerKeyFiles, monkeypatch: pytest.MonkeyPatch
) -> None:
    keys.ensure(files)
    halfway = GitHub()
    halfway.data = _apk(10)
    with pytest.raises(app_release.ReleaseRefused, match="does not match"):
        app_release.sync(files, halfway.client())
    odd = GitHub()
    for odd.meta in (b"<html>", b'{"version": Infinity, "sha256": ""}'):
        with pytest.raises(app_release.ReleaseRefused, match="does not read"):
            app_release.sync(files, odd.client())
    with pytest.raises(app_release.ReleaseRefused, match="end record"):
        app_release.sync(files, GitHub(data=b"not a zip, long enough to hold one").client())
    monkeypatch.setattr(app_release, "MAX_APK", 10)
    with pytest.raises(app_release.ReleaseRefused, match="too large"):
        app_release.sync(files, GitHub().client())
    monkeypatch.setattr(app_release, "FETCH_S", -1)
    with pytest.raises(app_release.ReleaseRefused, match="too long"):
        app_release.sync(files, GitHub().client())
    assert files.read("app.apk") is None


def test_the_update_signs_the_app_and_goes_on_without_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("JBRAIN_OWNER_KEYS_DIR", str(tmp_path / "k"))
    monkeypatch.setenv("JBRAIN_OWNER_SITE_DIR", str(tmp_path / "s"))
    away = httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(404)))
    clients = [GitHub().client(), away]
    monkeypatch.setattr(cli.httpx, "Client", lambda **_: clients.pop())
    assert cli.main(["owner-keys", "ensure"]) == 0
    assert "[android-app] kept what there was" in capsys.readouterr().out
    assert cli.main(["owner-keys", "ensure"]) == 0
    assert "[android-app] signed version 7" in capsys.readouterr().out


def test_a_full_disk_never_leaves_half_an_app(
    files: FsOwnerKeyFiles, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    files.write("app.apk", b"whole")

    def full(_fd: int) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr("jbrain.storage.os.fsync", full)
    with pytest.raises(OSError, match="No space"):
        files.write("app.apk", b"half")
    assert files.read("app.apk") == b"whole"
    assert [p.name for p in (tmp_path / "private").iterdir()] == ["app.apk"]


class BothBuilds(GitHub):
    """A release with the phone app and the watch app beside it, each its own build."""

    def __init__(self) -> None:
        super().__init__()
        self.watch = _apk(5)
        self.watch_meta = json.dumps(
            {"version": 9, "sha256": hashlib.sha256(self.watch).hexdigest()}
        ).encode()

    def client(self) -> httpx.Client:
        def answer(request: httpx.Request) -> httpx.Response:
            name = str(request.url).rsplit("/", 1)[1]
            self.asked.append(name)
            if name.startswith("jbrain-watch-unsigned"):
                return httpx.Response(
                    200, content=self.watch_meta if name.endswith("json") else self.watch
                )
            return httpx.Response(200, content=self.meta if name.endswith("json") else self.data)

        return httpx.Client(transport=httpx.MockTransport(answer))


def test_the_watch_app_is_signed_apart_with_the_phone_apps_key(files: FsOwnerKeyFiles) -> None:
    keys.ensure(files)
    hub = BothBuilds()
    assert app_release.sync(files, hub.client(), app_release.WATCH) == "signed version 9"
    assert hub.asked == ["jbrain-watch-unsigned.json", "jbrain-watch-unsigned.apk"]
    watch = app_release.signed_apk(files, app_release.WATCH)
    assert watch is not None and watch[0].version == 9
    # The phone app's key: one identity for both, so either can take the other's next build.
    assert _verify(watch[1]) == keys.app_signer(files)[1]
    # Kept apart: the phone app is still to be signed, and signing it leaves the watch's alone.
    assert app_release.signed_apk(files) is None
    assert app_release.sync(files, hub.client()) == "signed version 7"
    assert app_release.sync(files, hub.client(), app_release.WATCH) == "version 9 is current"
    phone = app_release.signed_apk(files)
    assert phone is not None and phone[1] != watch[1]


def test_the_keyboard_is_signed_apart_with_the_phone_apps_key(files: FsOwnerKeyFiles) -> None:
    keys.ensure(files)
    board = _apk(6)
    meta = json.dumps({"version": 11, "sha256": hashlib.sha256(board).hexdigest()}).encode()
    asked: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        name = str(request.url).rsplit("/", 1)[1]
        asked.append(name)
        assert name.startswith("jbrain-keyboard-unsigned")
        return httpx.Response(200, content=meta if name.endswith("json") else board)

    client = httpx.Client(transport=httpx.MockTransport(answer))
    assert app_release.sync(files, client, app_release.KEYBOARD) == "signed version 11"
    assert asked == ["jbrain-keyboard-unsigned.json", "jbrain-keyboard-unsigned.apk"]
    signed = app_release.signed_apk(files, app_release.KEYBOARD)
    assert signed is not None and signed[0].version == 11
    # The phone app's key, so the app can see the keyboard is its own and update it unasked.
    assert _verify(signed[1]) == keys.app_signer(files)[1]
    assert app_release.signed_apk(files) is None
    assert app_release.signed_apk(files, app_release.WATCH) is None


def test_a_watch_build_that_wont_sign_keeps_neither_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("JBRAIN_OWNER_KEYS_DIR", str(tmp_path / "k"))
    monkeypatch.setenv("JBRAIN_OWNER_SITE_DIR", str(tmp_path / "s"))
    hub = BothBuilds()
    hub.watch_meta = b"not json"
    made = hub.client()
    monkeypatch.setattr(cli.httpx, "Client", lambda **_: made)
    assert cli.main(["owner-keys", "ensure"]) == 0
    out = capsys.readouterr().out
    assert "[android-app] signed version 7" in out
    assert "[watch-app] kept what there was" in out
