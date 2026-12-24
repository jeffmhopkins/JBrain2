"""The jerv web-search sidecar's deploy guarantees, asserted on the compose file.

SearXNG must be part of the stock stack (no compose profile) so it comes up with
every deploy and is recreated by `jbrain update` — the deploy tooling has no
per-service enable flag for it and the api points JBRAIN_SEARXNG_URL here by
default, so a gated service would just leave jerv reporting "unavailable". It
must also bind IPv4 explicitly: the granian-based image defaults to an IPv6 (::)
bind that crashes at boot on an IPv6-disabled Docker host."""

from pathlib import Path

import yaml

_DEPLOY = Path(__file__).resolve().parents[3] / "deploy"
_COMPOSE = _DEPLOY / "docker-compose.yml"
_SETTINGS = _DEPLOY / "searxng" / "settings.yml"


def _spec() -> dict:
    return yaml.safe_load(_COMPOSE.read_text())


def _settings() -> dict:
    return yaml.safe_load(_SETTINGS.read_text())


def test_searxng_is_in_the_stock_stack() -> None:
    searxng = _spec()["services"]["searxng"]
    # No profile: it starts with every `docker compose up -d`, unlike the
    # profile-gated geocoder/tunnel/mqtt services.
    assert "profiles" not in searxng, (
        "searxng must NOT be profile-gated — nothing in the deploy tooling "
        "activates a searxng profile, so a gated service never starts"
    )


def test_byparr_solver_is_in_the_stock_stack() -> None:
    # The bot-challenge solver is DEFAULT-ON (docs/plans/CHALLENGE_SOLVER_PLAN.md): no profile,
    # so a plain `docker compose up -d` — the command a PWA update runs — brings it up with no
    # CLI step, and the api's JBRAIN_SOLVER_URL defaults to it. A profile would strand it, since
    # nothing in the update tooling activates a `solver` profile.
    byparr = _spec()["services"]["byparr"]
    assert "profiles" not in byparr, (
        "byparr must NOT be profile-gated — the web_fetch solver tier is default-on and the "
        "update path only starts non-profiled services"
    )


def test_searxng_binds_ipv4() -> None:
    env = _spec()["services"]["searxng"]["environment"]
    # Guards against the granian default :: (IPv6) bind, which crashes the
    # container on hosts without IPv6 and makes searxng:8080 unreachable.
    assert env.get("GRANIAN_HOST") == "0.0.0.0"


def test_searxng_mounts_config_dir_not_settings_file() -> None:
    # Bind the /etc/searxng DIRECTORY, never the settings.yml file alone. A
    # single-file bind is a footgun: if the host file is missing when compose
    # runs, Docker creates an empty directory there, the image entrypoint sees
    # /etc/searxng/settings.yml as a directory, and the container crash-loops
    # ("not a valid file"). A directory bind can only ever be a directory.
    volumes = _spec()["services"]["searxng"]["volumes"]
    assert "./searxng:/etc/searxng" in volumes, (
        "searxng must bind the config directory so a missing host file cannot "
        "make Docker create a settings.yml directory that crash-loops the image"
    )
    assert not any(v.endswith("/etc/searxng/settings.yml") for v in volumes), (
        "a single-file settings.yml bind crash-loops when the host file is missing"
    )


def test_search_spreads_across_several_engines() -> None:
    # Redundancy against a single engine's rate-limit cooldown: several independent
    # sources are enabled so one engine's 429 (suspended_time) can't blank a query.
    settings = _settings()
    engines = {e["name"]: e for e in settings.get("engines", [])}
    for name in ("brave", "qwant", "wikipedia"):
        assert name in engines, f"{name} must be enabled to spread search load"
        assert engines[name].get("disabled") is not True, f"{name} must not be disabled"


def test_engines_behind_a_bot_puzzle_stay_off() -> None:
    # Upstream marks both inactive (a proof-of-work CAPTCHA for automated clients), so
    # `disabled: false` never loaded them; turning them on would mean solving it.
    engines = {e["name"]: e for e in _settings().get("engines", [])}
    for name in ("mojeek", "startpage"):
        assert engines[name].get("disabled") is True
        assert engines[name].get("inactive") is not False


def test_a_broken_engine_is_disabled_explicitly_not_merely_omitted() -> None:
    """`bing news` returns an empty body on every query from this box, so it was meant to be
    dropped — but under `use_default_settings` an OMITTED engine keeps its built-in def, and
    `bing news` ships enabled. Leaving it out therefore turned nothing off: it went on failing
    four to five times a day (once per news beat of the daily briefing) for as long as the
    settings file claimed it was gone. Turning an engine off takes an explicit entry."""
    engines = {e["name"]: e for e in _settings().get("engines", [])}
    assert engines.get("bing news", {}).get("disabled") is True, (
        "bing news must be listed with `disabled: true` — omitting it leaves the enabled "
        "built-in definition standing"
    )


def test_bing_is_disabled_explicitly() -> None:
    """From this box's IP Bing searches only the query's FIRST word (2026-12-14: three brown
    pelican searches, one limited to bird sites, all led by Brown University). Its hits looked
    like a healthy blend, so web_search never fell through to the hosted tiers. Keep it off
    until a multi-word query is measured answering on topic again."""
    engines = {e["name"]: e for e in _settings().get("engines", [])}
    assert engines.get("bing", {}).get("disabled") is True


def test_duckduckgo_is_disabled_explicitly() -> None:
    """DuckDuckGo CAPTCHAs every query from this box and SearXNG never benches it
    (`suspended_time=0`), so it is turned off — explicitly, since an omitted engine keeps its
    enabled built-in definition (see the test above)."""
    engines = {e["name"]: e for e in _settings().get("engines", [])}
    assert engines.get("duckduckgo", {}).get("disabled") is True


def test_image_search_spreads_across_several_image_engines() -> None:
    """2026-12-19: hunting a photo, jerv could only reach Wikimedia Commons, and a run of 429s
    from it ended the hunt. image_search asks the images category, so it must have several
    independent indexes on, and the two that fail from this IP explicitly off."""
    engines = {e["name"]: e for e in _settings().get("engines", [])}
    for name in ("google images", "qwant images", "openverse", "flickr", "wikicommons.images"):
        assert engines.get(name, {}).get("disabled") is False, f"{name} must be enabled"
    for name in ("duckduckgo images", "bing images"):
        assert engines.get(name, {}).get("disabled") is True, f"{name} must be disabled"


def test_arxiv_has_a_raised_per_engine_timeout() -> None:
    # arXiv's export API routinely edges past the global 6s request_timeout and gets dropped,
    # so it carries its own higher timeout (up to max_request_timeout) to actually contribute.
    settings = _settings()
    engines = {e["name"]: e for e in settings.get("engines", [])}
    default_timeout = settings["outgoing"]["request_timeout"]
    max_timeout = settings["outgoing"]["max_request_timeout"]
    arxiv_timeout = engines["arxiv"].get("timeout")
    assert arxiv_timeout is not None, "arxiv needs its own timeout — its API is slower than 6s"
    assert arxiv_timeout > default_timeout, "arxiv timeout must beat the default"
    assert arxiv_timeout <= max_timeout, "a per-engine timeout cannot exceed max_request_timeout"


def test_engine_merge_relies_on_default_settings() -> None:
    # The per-name engine merge (each entry overrides only its fields, the rest of the
    # built-in def stands) is only valid with use_default_settings on — without it, a
    # bare `- name: bing` is an incomplete engine def and searxng fails to start.
    assert _settings().get("use_default_settings") is True


# Known-valid SearXNG built-in engine ids (searx/settings.yml). A configured name that is
# NOT one of these is an unknown engine: with use_default_settings on, the merge finds no
# base def, so searxng fails to load it and returns 500s / crash-loops on the next deploy —
# a failure this YAML-only test would otherwise miss (a typo like `startpge` passes every
# other assertion). This closes that gap without booting a container; widen the set when
# adding a genuinely new engine (verify the id against searx/settings.yml first).
_KNOWN_SEARXNG_ENGINES = frozenset(
    {
        "duckduckgo",
        "brave",
        "bing",
        "mojeek",
        "qwant",
        "startpage",
        "google",
        "wikipedia",
        # News-category engines (news_search) — SearXNG built-ins.
        "google news",
        "bing news",  # listed only to turn it OFF (see the disabled-engines test below)
        # Science-category engines (science_search) — SearXNG built-ins.
        "arxiv",
        "pubmed",
        "semantic scholar",
        "crossref",
        "google scholar",
        # Image-category engines (image_search) — SearXNG built-ins.
        "google images",
        "qwant images",
        "openverse",
        "flickr",
        "wikicommons.images",
        "duckduckgo images",  # listed only to turn it OFF, like duckduckgo
        "bing images",  # listed only to turn it OFF, like bing
    }
)


def test_configured_engine_names_are_real_searxng_ids() -> None:
    for engine in _settings().get("engines", []):
        assert engine["name"] in _KNOWN_SEARXNG_ENGINES, (
            f"{engine['name']!r} is not a known SearXNG engine id — a typo/unknown name "
            "fails to load and crash-loops searxng, killing all of jerv's web search"
        )


def test_wikimedia_engines_have_a_contact_to_identify_with() -> None:
    # Since 2026.12 SearXNG's wikipedia and wikidata engines refuse to load without a
    # contact URL (Wikimedia's User-Agent policy); losing them loses the knowledge panel.
    contact = (_settings().get("general") or {}).get("contact_url")
    assert isinstance(contact, str) and contact.startswith("https://")
    engines = {e["name"]: e for e in _settings().get("engines", [])}
    assert engines["wikipedia"].get("disabled") is False


def test_searxng_is_pinned_to_a_build_with_the_wikimedia_user_agent() -> None:
    image = _spec()["services"]["searxng"]["image"]
    tag = image.rsplit(":", 1)[-1].rstrip("}")
    built = tuple(int(part) for part in tag.split("-")[0].split("."))
    assert built >= (2026, 12, 23), f"{image} predates the identified Wikimedia engines"
