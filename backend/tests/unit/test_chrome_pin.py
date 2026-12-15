"""The pinned Chrome every page-rendering sidecar runs, asserted on the files the box builds from.

htmlrender, the browser agent and the reader all render pages a model or the open web wrote.
Their base images lag Chrome's weekly security releases by months, so each one replaces its
bundled browser with the one Chrome for Testing build pinned in deploy/chrome/. These tests
keep a sidecar from quietly drifting back to its base image's browser, and drive the fetch
script that does the swap against a fake download.
"""

from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import re
import sys
import types
import zipfile
from pathlib import Path
from typing import Any

import pytest
import yaml

_DEPLOY = Path(__file__).resolve().parents[3] / "deploy"
_PIN = _DEPLOY / "chrome" / "chrome-for-testing.json"
# videorender runs the Chrome its HyperFrames release is tested against, pinned on its own.
_VIDEORENDER_PIN = _DEPLOY / "chrome" / "chrome-for-testing-videorender.json"
_FETCH = _DEPLOY / "chrome" / "fetch.py"
_SIDECARS = {
    "htmlrender": ("Dockerfile.htmlrender", "chrome-headless-shell"),
    "browser": ("Dockerfile.browser", "chrome"),
    "reader": ("Dockerfile.reader", "chrome"),
}
# How each base image's own browser is deleted, so nothing can fall back to it.
_REMOVALS = {
    "htmlrender": "rm -rf /ms-playwright/chromium*",
    "browser": "rm -rf /ms-playwright/chromium*",
    "reader": "dpkg --purge google-chrome-stable chromium",
}


def _compose() -> dict[str, Any]:
    return yaml.safe_load((_DEPLOY / "docker-compose.yml").read_text())


def _load(path: Path, name: str) -> Any:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_pin_names_a_stable_version_and_a_hash_for_every_artifact() -> None:
    pin = json.loads(_PIN.read_text())
    assert re.fullmatch(r"\d+\.0\.\d+\.\d+", pin["version"])
    wanted = {
        f"{product}-{plat}"
        for product in ("chrome", "chrome-headless-shell")
        for plat in ("linux64", "linux-arm64")
    }
    assert set(pin["sha256"]) == wanted
    assert all(re.fullmatch(r"[0-9a-f]{64}", h) for h in pin["sha256"].values())


@pytest.mark.parametrize("service", sorted(_SIDECARS))
def test_each_sidecar_installs_the_pinned_chrome_and_drops_its_own(service: str) -> None:
    dockerfile, product = _SIDECARS[service]
    text = (_DEPLOY / dockerfile).read_text()
    assert f"fetch.py {product} /opt/chrome" in text
    assert "COPY --from=chrome /opt/chrome /opt/chrome" in text
    assert _REMOVALS[service] in text
    spec = _compose()["services"][service]
    assert spec["build"]["dockerfile"] == f"deploy/{dockerfile}"
    assert spec["image"] == f"jbrain2-{service}:local"


def test_videorender_installs_its_own_pinned_headless_shell() -> None:
    pin = json.loads(_VIDEORENDER_PIN.read_text())
    assert re.fullmatch(r"\d+\.0\.\d+\.\d+", pin["version"])
    assert set(pin["sha256"]) == {
        "chrome-headless-shell-linux64",
        "chrome-headless-shell-linux-arm64",
    }
    assert all(re.fullmatch(r"[0-9a-f]{64}", h) for h in pin["sha256"].values())
    text = (_DEPLOY / "Dockerfile.videorender").read_text()
    assert f"fetch.py chrome-headless-shell /opt/chrome {_VIDEORENDER_PIN.name}" in text
    assert "COPY --from=chrome /opt/chrome /opt/chrome" in text
    assert "rm -rf /ms-playwright/chromium*" in text
    assert "ENV HYPERFRAMES_BROWSER_PATH=/opt/chrome/chrome-headless-shell" in text


def test_fetch_reads_a_named_pin_and_refuses_a_path(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    module, urls = _fetcher(monkeypatch, tmp_path, "0" * 64)
    other = tmp_path / "other.json"
    digest = hashlib.sha256(_archive()).hexdigest()
    other.write_text(json.dumps({"version": "2.0.0.2", "sha256": {"chrome-linux64": digest}}))
    module.main("chrome", tmp_path / "opt", other)
    assert "/2.0.0.2/" in urls[0]
    import subprocess

    refused = subprocess.run(
        [sys.executable, "-I", str(_FETCH), "chrome", str(tmp_path / "x"), "../evil.json"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert refused.returncode != 0 and "bare name" in refused.stderr


@pytest.mark.parametrize(
    ("service", "arg"), [("browser", "BROWSER_BASE"), ("reader", "READER_BASE")]
)
def test_the_upstream_images_stay_pinned_by_digest(service: str, arg: str) -> None:
    base = _compose()["services"][service]["build"]["args"][arg]
    default = base.split(":-", 1)[1].rstrip("}")
    assert re.search(r"@sha256:[0-9a-f]{64}$", default)
    assert f"ARG {arg}\n" in (_DEPLOY / _SIDECARS[service][0]).read_text()


def test_the_browser_agent_launches_the_pinned_chrome() -> None:
    assert "--executable-path=/opt/chrome/chrome" in _compose()["services"]["browser"]["command"]


def test_the_reader_points_puppeteer_at_the_pinned_chrome() -> None:
    text = (_DEPLOY / "Dockerfile.reader").read_text()
    assert "ENV PUPPETEER_EXECUTABLE_PATH=/opt/chrome/chrome\n" in text


@pytest.mark.asyncio
async def test_htmlrender_launches_the_binary_its_image_names(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    launched: dict[str, Any] = {}

    class _Chromium:
        async def launch(self, **kwargs: Any) -> object:
            launched.update(kwargs)
            return object()

    class _Playwright:
        chromium = _Chromium()

    class _Starter:
        async def start(self) -> _Playwright:
            return _Playwright()

    fake = types.ModuleType("playwright.async_api")
    fake.Browser = object  # type: ignore[attr-defined]
    fake.async_playwright = _Starter  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "playwright", types.ModuleType("playwright"))
    monkeypatch.setitem(sys.modules, "playwright.async_api", fake)
    monkeypatch.setenv("HTMLRENDER_CHROME", "/opt/chrome/chrome-headless-shell")
    server = _load(_DEPLOY / "htmlrender" / "server.py", "htmlrender_chrome_under_test")
    await server._get_browser()
    assert launched["executable_path"] == "/opt/chrome/chrome-headless-shell"
    assert "/opt/chrome/chrome-headless-shell" in (_DEPLOY / "Dockerfile.htmlrender").read_text()


# --- fetch.py ---------------------------------------------------------------------------


def _archive(extra: str | None = None) -> bytes:
    # Every entry is a ZipInfo with the default fixed date: `writestr(name, …)` stamps the
    # current time, so two calls straddling a second boundary made different bytes and the
    # digest taken up front no longer matched the archive the fake download served.
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        if extra:
            zf.writestr(zipfile.ZipInfo(extra), b"x")
        exe = zipfile.ZipInfo("chrome-linux64/chrome")
        exe.external_attr = 0o100755 << 16
        zf.writestr(exe, b"\x7fELF")
        zf.writestr(zipfile.ZipInfo("chrome-linux64/locales/en-US.pak"), b"pak")
    return buf.getvalue()


def _fetcher(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, digest: str) -> tuple[Any, list[str]]:
    module = _load(_FETCH, "chrome_fetch_under_test")
    pin = tmp_path / "pin.json"
    pin.write_text(json.dumps({"version": "1.0.0.1", "sha256": {"chrome-linux64": digest}}))
    urls: list[str] = []

    def _urlopen(url: str, timeout: float) -> io.BytesIO:
        urls.append(url)
        return io.BytesIO(_archive())

    monkeypatch.setattr(module, "_PIN", pin)
    monkeypatch.setattr(module.platform, "machine", lambda: "x86_64")
    monkeypatch.setattr(module.urllib.request, "urlopen", _urlopen)
    return module, urls


def test_fetch_installs_the_verified_build_flat_and_executable(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    module, urls = _fetcher(monkeypatch, tmp_path, hashlib.sha256(_archive()).hexdigest())
    dest = tmp_path / "opt"
    module.main("chrome", dest)
    assert urls == [
        "https://storage.googleapis.com/chrome-for-testing-public/1.0.0.1/linux64/chrome-linux64.zip"
    ]
    assert (dest / "chrome").stat().st_mode & 0o111
    assert (dest / "locales" / "en-US.pak").read_bytes() == b"pak"


def test_fetch_refuses_a_download_that_does_not_match_the_pin(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    module, _ = _fetcher(monkeypatch, tmp_path, "0" * 64)
    dest = tmp_path / "opt"
    with pytest.raises(SystemExit, match="sha256"):
        module.main("chrome", dest)
    assert not dest.exists()


def test_fetch_refuses_an_entry_that_climbs_out_of_dest(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    evil = _archive("chrome-linux64/../../escaped")
    module, _ = _fetcher(monkeypatch, tmp_path, hashlib.sha256(evil).hexdigest())
    monkeypatch.setattr(module.urllib.request, "urlopen", lambda url, timeout: io.BytesIO(evil))
    with pytest.raises(SystemExit, match="refusing"):
        module.main("chrome", tmp_path / "opt")
    assert not (tmp_path / "escaped").exists()
