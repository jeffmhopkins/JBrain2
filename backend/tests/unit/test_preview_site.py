"""The opt-in tunnel wildcard sites, asserted on the deploy config. A stock deploy renders
none; setting JBRAIN_JCODE_PREVIEW_BASE_HOST makes the proxy add growbot.<host> and a
catch-all *.<host> site that 404s every other subdomain. The retired jcode preview
(docs/archive/JCODE_PREVIEW_HOST_PLAN.md) introduced the key; its own route is gone. The
sites are rendered from the env at container start by deploy/proxy-preview-conf.sh."""

import subprocess
from pathlib import Path

import yaml

_DEPLOY = Path(__file__).resolve().parents[3] / "deploy"
_COMPOSE = _DEPLOY / "docker-compose.yml"
_CADDYFILE = _DEPLOY / "Caddyfile"
_DOCKERFILE = _DEPLOY / "Dockerfile.proxy"
_CONF = _DEPLOY / "proxy-preview-conf.sh"


def test_proxy_gets_the_preview_base_host_from_the_shared_env() -> None:
    env = yaml.safe_load(_COMPOSE.read_text())["services"]["proxy"]["environment"]
    # Shares the .env var with the api; empty by default (off).
    assert env["JBRAIN_JCODE_PREVIEW_BASE_HOST"] == "${JCODE_PREVIEW_BASE_HOST:-}"


def test_caddy_imports_the_wildcard_sites_and_names_no_jcode_route() -> None:
    caddyfile = _CADDYFILE.read_text()
    # The optional sites, from a glob that matches nothing when unrendered.
    assert "import /etc/caddy/preview/*.caddy" in caddyfile
    # jcode's preview prefix and its gateway bridge are retired with it (C5).
    assert "/__jcode_preview" not in caddyfile and "/api/jcode/llm" not in caddyfile


def test_proxy_image_renders_the_preview_site() -> None:
    dockerfile = _DOCKERFILE.read_text()
    assert "proxy-preview-conf.sh" in dockerfile
    # The entrypoint runs it at start (alongside the LAN renderer).
    assert "proxy-preview-conf.sh" in (_DEPLOY / "proxy-entrypoint.sh").read_text()


# Tunnel mode (Cloudflare terminates TLS) is the host-preview deployment model; the
# renderer skips otherwise (an http:// wildcard in direct mode would have no cert).
_TUNNEL_ENV = {"JBRAIN_SITE_ADDR": "http://box.example", "PATH": "/usr/bin:/bin"}


def _run(conf_dir: Path, **env: str) -> None:
    subprocess.run(["sh", str(_CONF), str(conf_dir)], check=True, env={**_TUNNEL_ENV, **env})


def test_conf_renders_the_wildcard_site_when_base_host_set(tmp_path: Path) -> None:
    _run(tmp_path, JBRAIN_JCODE_PREVIEW_BASE_HOST="box.example")
    rendered = (tmp_path / "preview.caddy").read_text()
    # Every subdomain but GrowBot's (its own, more specific site) and a Coder preview's
    # `<16 hex>-coder` is refused; a preview reaches only the api's /__coder_preview, under
    # the ingress name only this site stamps.
    assert rendered.startswith("http://*.box.example {\n")
    assert "@coder header_regexp coder Host ^([0-9a-f]{16})-coder\\.\n" in rendered
    assert "rewrite * /__coder_preview/{re.coder.1}{uri}" in rendered
    assert "header_up X-JBrain-Ingress coder-preview" in rendered
    assert rendered.endswith("\thandle {\n\t\trespond 404\n\t}\n}\n")
    assert "http://growbot.box.example {" in (tmp_path / "growbot.caddy").read_text()


def test_conf_renders_nothing_and_clears_stale_when_unset(tmp_path: Path) -> None:
    stale = tmp_path / "preview.caddy"
    stale.write_text("http://*.old.example {\n}\n")
    _run(tmp_path)  # no base host
    # Blanking/removing the base host tears the preview site back down.
    assert not stale.exists()


def test_conf_skips_in_direct_mode(tmp_path: Path) -> None:
    # A bare (auto-TLS) JBRAIN_SITE_ADDR isn't tunnel mode — render nothing rather than
    # stand up an http:// wildcard that can't get a certificate.
    subprocess.run(
        ["sh", str(_CONF), str(tmp_path)],
        check=True,
        env={
            "JBRAIN_JCODE_PREVIEW_BASE_HOST": "box.example",
            "JBRAIN_SITE_ADDR": "box.example",
            "PATH": "/usr/bin:/bin",
        },
    )
    assert not (tmp_path / "preview.caddy").exists()


def test_conf_fails_closed_on_a_malformed_base_host(tmp_path: Path) -> None:
    # A typo'd host with a space would emit an invalid site address and crash-loop the
    # whole proxy — fail closed (no file) instead.
    _run(tmp_path, JBRAIN_JCODE_PREVIEW_BASE_HOST="bad host.example")
    assert not (tmp_path / "preview.caddy").exists()


def test_app_sites_refuse_framing_but_the_preview_site_does_not(tmp_path: Path) -> None:
    # Security plan S1.3 (d): a preview page is same-site with the app, so the app must
    # refuse to be framed by it. The headers live in the shared (app) snippet, which the
    # public and LAN sites import; the preview site must stay frameable by the PWA's pane.
    caddyfile = _CADDYFILE.read_text()
    snippet = caddyfile[caddyfile.index("(app) {") : caddyfile.index("{$JBRAIN_SITE_ADDR} {")]
    assert "header Content-Security-Policy \"frame-ancestors 'self'\"" in snippet
    assert 'header X-Frame-Options "SAMEORIGIN"' in snippet
    _run(tmp_path, JBRAIN_JCODE_PREVIEW_BASE_HOST="box.example")
    rendered = (tmp_path / "preview.caddy").read_text()
    assert "frame-ancestors" not in rendered and "X-Frame-Options" not in rendered
    assert "import app" not in rendered
