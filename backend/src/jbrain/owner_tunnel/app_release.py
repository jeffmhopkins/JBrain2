"""The Android apps this box hands to the owner's devices: GitHub's latest unsigned builds, signed
here (docs/plans/ANDROID_APP_PLAN.md, design change 8). `owner-keys ensure` runs `sync` for each on
every update, once it has made the signing key.

Three builds, one key: the phone app (`PHONE`), the watch app (`WATCH`,
docs/plans/WATCH_APP_PLAN.md W3) and the phone keyboard (`KEYBOARD`, android/keyboard). The
watch's is signed with the phone app's key, so there is one
key to keep and one identity that can update either; each is fetched, kept and offered apart, so a
watch build that fails to sign never holds back the phone's. Sharing a signer makes the three
apps one trust domain to Android: a signature-level permission, a `sharedUserId` or a
`knownSigners` entry added to any manifest would let one reach into another, so none may be added
between them without that being the point of the change. The keyboard sees every keystroke, so
that goes doubly for it; the phone app's swipe-library provider is the one deliberate link.
Since 2026-12-24 the phone and watch apps also share one package name (`com.jbrain.app`), which
the watch's Bluetooth link to the phone app needs: so either signed build would install over the
other on one device, and only their two routes keep each to its own."""

import hashlib
import json
import time
from dataclasses import asdict, dataclass

import httpx

from jbrain.owner_tunnel import apk, keys
from jbrain.storage import OwnerKeyFiles

#: Where `.github/workflows/android.yml` leaves the build and what it says of it.
RELEASE = "https://github.com/jeffmhopkins/JBrain2/releases/download/android-latest"
MAX_APK = 100 * 1024 * 1024
#: For each of the two files: an update waits on this.
FETCH_S = 120


@dataclass(frozen=True)
class Build:
    """Which app: its files on the release and its two files here."""

    #: `<unsigned>.apk` and `<unsigned>.json` on the release.
    unsigned: str
    #: `<kept>.apk` and `<kept>.json` among the owner key files (`storage.OWNER_KEY_FILES`).
    kept: str


PHONE = Build("jbrain-unsigned", "app")
WATCH = Build("jbrain-watch-unsigned", "watch")
#: The phone keyboard (android/keyboard, our HeliBoard build, GPL-3.0), signed with the same key so
#: the phone app may install and update it as its installer of record.
KEYBOARD = Build("jbrain-keyboard-unsigned", "keyboard")


@dataclass(frozen=True)
class AppRelease:
    version: int
    sha256: str
    size: int
    #: SHA-256 of the signing certificate: a build signed by a lost key is made again.
    signer: str
    #: SHA-256 of GitHub's unsigned file, which is how the next update knows it has this one.
    unsigned: str


class ReleaseRefused(Exception):
    """What GitHub served is not a build this box can sign."""


def current(files: OwnerKeyFiles, build: Build = PHONE) -> AppRelease | None:
    """What this box offers, or None. A build signed by a key since replaced (a restored backup) is
    not offered: a phone that took it could never take the next one."""
    data = files.read(f"{build.kept}.json")
    if data is None:
        return None
    try:
        release = AppRelease(**json.loads(data))
        signer = keys.cert_sha256(keys.app_signer(files)[1])
    except (ValueError, TypeError, keys.KeysNotReady):
        return None
    return release if release.signer == signer else None


def signed_apk(files: OwnerKeyFiles, build: Build = PHONE) -> tuple[AppRelease, bytes] | None:
    """The app and what it is, or None when there is none or the two do not match (an update cut
    short between them; the next one writes both again)."""
    release, data = current(files, build), files.read(f"{build.kept}.apk")
    if release is None or data is None or hashlib.sha256(data).hexdigest() != release.sha256:
        return None
    return release, data


def _fetch(client: httpx.Client, name: str, limit: int) -> bytes:
    out = bytearray()
    deadline = time.monotonic() + FETCH_S
    with client.stream("GET", f"{RELEASE}/{name}", follow_redirects=True) as response:
        response.raise_for_status()
        for chunk in response.iter_bytes():
            out += chunk
            if len(out) > limit:
                raise ReleaseRefused(f"{name} is too large")
            if time.monotonic() > deadline:
                raise ReleaseRefused(f"{name} took too long")
    return bytes(out)


def sync(files: OwnerKeyFiles, client: httpx.Client, build: Build = PHONE) -> str:
    """Sign the build GitHub has unless it is the one we have, and say what was done. Its version is
    not compared: a phone refuses an older one itself, and a wrong high number, taken once, would
    otherwise keep every later build out."""
    key, cert = keys.app_signer(files)
    signer = keys.cert_sha256(cert)
    try:
        meta = json.loads(_fetch(client, f"{build.unsigned}.json", 4096))
        version, sha256 = int(meta["version"]), str(meta["sha256"])
    except (ValueError, KeyError, TypeError, OverflowError) as exc:
        raise ReleaseRefused("the build's description does not read") from exc
    have = signed_apk(files, build)
    if have is not None and have[0].unsigned == sha256:
        return f"version {have[0].version} is current"
    data = _fetch(client, f"{build.unsigned}.apk", MAX_APK)
    # Its description is uploaded last, so a release caught halfway does not match it.
    if hashlib.sha256(data).hexdigest() != sha256:
        raise ReleaseRefused("the build does not match its description")
    try:
        signed = apk.sign(data, key, cert)
    except apk.NotAnApk as exc:
        raise ReleaseRefused(str(exc)) from exc
    release = AppRelease(version, hashlib.sha256(signed).hexdigest(), len(signed), signer, sha256)
    files.write(f"{build.kept}.apk", signed)
    files.write(f"{build.kept}.json", json.dumps(asdict(release)).encode())
    return f"signed version {version}"
