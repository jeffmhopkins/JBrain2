from pydantic_settings import BaseSettings, SettingsConfigDict

from jbrain.transcribe import stt_url

# Code mode's shipped executor/planner, and the fallback when a stored pick or the box's
# JCODE_MODEL names a model a catalog cut retired (local_catalog.live_pick). Gufo's Qwen4 (Q8
# engram), `local_catalog.GUFO_QWEN4_ID`: Gufo is the only engine left (owner, 2026-12-21).
JCODE_DEFAULT_MODEL = "qwen4-35b-a3b-q8e-gufo"


class Settings(BaseSettings):
    # env_ignore_empty: an unset compose var arrives as "" (e.g. ${FOO:-});
    # treat that as absent so it falls back to the default rather than failing to
    # parse — load-bearing for the wipe one-shot's off-by-default bool guard.
    model_config = SettingsConfigDict(
        env_prefix="JBRAIN_", env_file=".env", extra="ignore", env_ignore_empty=True
    )

    database_url: str = "postgresql+asyncpg://jbrain_app:jbrain_app@localhost:5432/jbrain"
    supervisor_url: str = "http://supervisor:9000"
    supervisor_token: str = ""
    # The api as the worker reaches it on the internal network — for the worker's pre-load
    # gateway-config re-stamp (jbrain.llm.gateway_regen). The compose service name and port, so
    # no `.env` entry is needed.
    internal_api_url: str = "http://api:8000"
    session_cookie: str = "jbrain_session"
    blob_dir: str = "/data/blobs"
    backups_dir: str = "/data/backups"
    # The `internal_secrets` volume: the api mints one bearer per /internal caller here
    # (wall, mosquitto) and those services mount it read-only, so a new caller secret
    # ships with the same update as the code that checks it — no `.env` key, no second
    # update (docs/archive/SECURITY_REVIEW_FIXES_PLAN.md S2.2).
    internal_secrets_dir: str = "/run/jbrain-internal"
    # The owner tunnel's key material (docs/plans/OWNER_TUNNEL_PLAN.md §3.1): CA private
    # keys in an api-only volume, the owner site's key and the certificates in a volume the
    # proxy mounts read-only.
    # The wall's enrollment-screen token, alone in a volume only the api and the wall
    # mount: the screen hands out the enrollment code, so its key must not sit beside the
    # tokens the cast sidecar and mosquitto can read (OWNER_TUNNEL_PLAN.md §3.5).
    enroll_secrets_dir: str = "/run/jbrain-enroll"
    # The GrowBot sidecar's token alone, in a volume only the api and that sidecar mount
    # (docs/plans/GROWBOT_PLAN.md §2).
    growbot_secrets_dir: str = "/run/jbrain-growbot"
    # The jcontrol sidecar's token alone, in a volume only the api and that sidecar mount:
    # the sidecar runs a binary fetched from GitHub (docs/runbooks/JCONTROL.md).
    jcontrol_secrets_dir: str = "/run/jbrain-jcontrol"
    camaudio_secrets_dir: str = "/run/jbrain-camaudio"
    # The Coder relay-secret key, in the `coder_secrets` volume only the api mounts
    # (docs/plans/CODER_SESSIONS_PLAN.md §3 step 1).
    coder_secrets_dir: str = "/var/lib/jbrain/coder_secrets"
    owner_keys_dir: str = "/run/jbrain-owner-keys"
    owner_site_dir: str = "/run/jbrain-owner-site"
    embed_url: str = "http://embed:80"
    embed_model: str = "BAAI/bge-small-en-v1.5"

    # The 1 Hz GPU sampler behind the vitals graph's history. On everywhere real; the test
    # suite turns it off, because a background writer that overwrites the ring once a
    # second makes any test that seeds it and then asserts on it a race — one that only
    # shows up once the suite runs parallel enough to widen the window.
    vitals_sampler_enabled: bool = True

    # Build provenance baked into the image at build time (deploy/update-inner.sh
    # computes it from the freshly-reset `src` worktree → Dockerfile ARG/ENV →
    # these JBRAIN_GIT_*/JBRAIN_BUILD_TIME vars). This is the git commit the RUNNING
    # server was actually built from, so the debug console can report what is
    # deployed instead of anyone guessing. Baked, not read at runtime: the container
    # has no .git, and the built image — not the src worktree, which can race ahead
    # of the last successful build — is the truth about what is running. "unknown"
    # on a dev or un-stamped build.
    git_sha: str = "unknown"
    git_describe: str = "unknown"
    build_time: str = "unknown"

    # MQTT secure spine (JBrain360, opt-in `mqtt` compose profile). The broker
    # (Mosquitto + go-auth) calls the API's /internal/mqtt-* endpoints; the ingest
    # consumer connects to the broker as a server-side subscriber authenticated by
    # `mqtt_ingest_secret` (a shared service secret, NOT a device key) and is granted
    # read-only `owntracks/#`. Empty secret disables that identity (fail-closed: the
    # endpoints reject it and the consumer does not start).
    mqtt_broker_host: str = "mqtt"
    mqtt_broker_port: int = 1883
    mqtt_ingest_username: str = "jbrain-ingest"
    mqtt_ingest_secret: str = ""
    # Device-facing broker coordinates returned in the OwnTracks pairing config (the
    # public hostname/port a phone connects to). Empty host until a deploy sets it.
    mqtt_public_host: str = ""
    mqtt_public_port: int = 8883
    # The dashboard URL the forked app's WebView loads; set when M4 lands.
    dashboard_url: str = ""
    # The public, internet-reachable base URL of this box (e.g. the Cloudflare
    # Tunnel host). Embedded in a minted debug-token payload so a handed-off token
    # points an EXTERNAL assistant at the public host — even when the token is
    # minted from the LAN PWA. The LAN-only web console ignores this (it calls the
    # API same-origin); only off-box clients use it. Empty = fall back to the
    # request origin (dev / single-host installs).
    public_base_url: str = ""
    # The box's public domain (JBRAIN_DOMAIN, the name the installer asked for). A fallback
    # for links meant for other people when `public_base_url` is unset: in tunnel mode the
    # api sees plain HTTP on that name and could not tell the visitor's scheme from a request.
    public_domain: str = ""
    # The Origins allowed to open the live WebSocket (CSWSH defense, plan B8): a
    # comma-separated allow-list. A browser always sends `Origin` on the WS
    # handshake, so a cross-site page on a victim's machine is rejected. Empty = a
    # present Origin must equal the request Host; when set, it must be on the list.
    # Native clients send no Origin and pass either way. See `origin_allowed`.
    dashboard_allowed_origins: str = ""

    @property
    def allowed_ws_origins(self) -> frozenset[str]:
        return frozenset(o.strip() for o in self.dashboard_allowed_origins.split(",") if o.strip())

    # Map basemap tiles, served through the server-side proxy/cache (api/tiles.py)
    # so the phone fetches tiles only from this box, never a third-party tile host.
    # A DELIBERATE relaxation of the location plan's L1 ("no tiles leave the box"):
    # the server fetches-and-caches upstream tiles, so the upstream learns the
    # coarse map areas the owner browses (tied to the server IP, never the device).
    #
    # Two selectable schemes — `dark` and `light` — each a separate upstream with its
    # OWN on-disk cache namespace, so the app's tile toggle never serves one scheme's
    # cached z/x/y under the other. The endpoint takes the scheme as a path segment
    # (/api/tiles/{scheme}/{z}/{x}/{y}.png); the default is what a request to an
    # unknown/legacy path resolves to. Empty disables THAT scheme (its requests 404
    # and the map degrades to the on-box schematic); an empty default scheme disables
    # tiles for clients that don't pin a scheme.
    # Defaults: CARTO "Dark Matter" / "Positron" — clean, minimal basemaps. Keyless;
    # © OpenStreetMap © CARTO. Swap either to any {z}/{x}/{y}.png raster style; the
    # cache namespaces by URL, so a change re-fetches cleanly (no stale-style tiles).
    tile_upstream_url: str = "https://a.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}.png"
    tile_upstream_url_light: str = "https://a.basemaps.cartocdn.com/light_all/{z}/{x}/{y}.png"
    tile_default_scheme: str = "dark"
    # Sent on every upstream tile fetch — OSM's tile policy requires an honest UA.
    tile_user_agent: str = "JBrain2 self-hosted personal instance"
    tile_cache_dir: str = "/data/tiles"
    tile_max_zoom: int = 19
    # Pinned, owner-configured base URLs for the egress connectors (#9). Free,
    # no-auth NLM services; the egress guard fills only typed slots, never a URL.
    rxnav_url: str = "https://rxnav.nlm.nih.gov"
    medlineplus_url: str = "https://connect.medlineplus.gov"
    # The self-hosted SearXNG metasearch instance backing the jerv chatbot's
    # web_search/web_fetch tools (docs/reference/ASSISTANT.md "Agent selection"). On-box, so
    # a jerv search leaves the box only via SearXNG's own upstreams — the same
    # local-first posture as the geocoder. The compose service is part of the stock
    # stack, so this default points at a running instance; empty disables web search
    # (the tool returns "not configured") but the sidecars still load so jerv always
    # has its handlers.
    searxng_url: str = "http://searxng:8080"
    # The CourtListener public-records source backing jerv's `public_records` tool — a
    # FREE, no-key REST API (Free Law Project) for court opinions + RECAP dockets, searched
    # by name (docs/reference/ASSISTANT.md "Agent selection"). Like SearXNG the base URL is
    # pinned here and never model-supplied; only a public name goes out. Empty disables the
    # tool (it reports "not configured") while the sidecar still loads. An optional API token
    # lifts the anonymous rate limit — leave it blank to run keyless (the default posture).
    courtlistener_url: str = "https://www.courtlistener.com"
    courtlistener_token: str = ""
    # Wikidata backing jerv's `resolve_identity` tool — a FREE, no-key API (search +
    # per-entity data) used to harvest a person's canonical name, ALL aliases (aka /
    # maiden / former names), occupation, and a few external IDs, so the records/license
    # searches can be re-run under every name variant (docs/reference/ASSISTANT.md "Agent
    # selection"). Like CourtListener the base URL is pinned here and never model-supplied;
    # only a public name goes out (with a descriptive User-Agent Wikidata requires). Empty
    # disables the tool (it reports "not configured") while the sidecar still loads.
    wikidata_url: str = "https://www.wikidata.org"
    # The NPPES NPI registry backing jerv's `provider_license` tool — the FREE, no-key
    # national provider registry (CMS) that returns a clinician's license number/state/
    # specialty and any `other_names` (a prior/maiden name), the pivot to the right state
    # board (docs/reference/ASSISTANT.md "Agent selection"). Pinned base URL, never
    # model-supplied; only a public name (and optional state) goes out. Empty disables the
    # tool (it reports "not configured") while the sidecar still loads.
    nppes_url: str = "https://npiregistry.cms.hhs.gov"
    # The Federal Register backing jerv's `federal_register` tool — the FREE, no-key API for
    # federal rules/notices, incl. FDA/agency debarments and enforcement actions, searched by
    # term (docs/reference/ASSISTANT.md "Agent selection"). Pinned base URL, never
    # model-supplied; only a public query goes out (with the descriptive User-Agent the API
    # requests). Empty disables the tool (it reports "not configured") while the sidecar loads.
    federal_register_url: str = "https://www.federalregister.gov"
    # FL Sunbiz corporation registry backing jerv's `portal_search(kind="business")` resolver —
    # a dynamic state portal a plain web_fetch can only see the search FORM of. The resolver
    # issues the portal's real SearchResults request through the shared SSRF-guarded WebFetcher
    # and returns each entity's STATIC detail URL (DYNAMIC_PORTAL_FETCH_PLAN.md). Pinned here,
    # never model-supplied; only a public entity name goes out. Empty disables the resolver (the
    # tool reports it "not configured") while the sidecar still loads.
    sunbiz_url: str = "https://search.sunbiz.org"
    # FL DFS licensee registry backing jerv's `portal_search(kind="license")` resolver — a
    # session + CSRF-gated ASP.NET search a plain web_fetch can't drive. The resolver replays the
    # portal's own GET-page→POST-form flow through the shared SSRF-guarded WebFetcher and returns
    # each licensee's STATIC /Licensee/<id> detail URL (DYNAMIC_PORTAL_FETCH_PLAN.md P2). Pinned
    # here, never model-supplied; only a public name goes out. Empty disables the resolver.
    dfs_licensee_url: str = "https://licenseesearch.fldfs.com"
    # A pinned reader endpoint web_fetch falls back to when a direct fetch is blocked
    # (bot-walled 403/429) or comes back empty (a JS-rendered shell our static extractor
    # can't see). A reader renders the page with a real browser and returns clean
    # markdown — the sanctioned, owner-controlled replacement for the model smuggling
    # `r.jina.ai/<url>` through web_fetch on its own (which leaks the target URL off-box
    # unmonitored). The reader is part of the stock compose stack, so this default points
    # at the on-box instance (local-first — only the public target URL leaves the box,
    # via a reader the owner runs); the base URL is pinned here and never model-supplied.
    # An empty field value disables the fallback (a blocked/empty fetch just reports
    # so) — but note env_ignore_empty above: an empty JBRAIN_READER_URL is treated as
    # absent and falls back to this default, so it does NOT disable it. To turn the
    # fallback off, remove the reader service or point this at a non-serving endpoint.
    reader_url: str = "http://reader:3000"
    # A pinned bot-challenge SOLVER endpoint web_fetch escalates to when the reader itself
    # comes back with a challenge interstitial (Cloudflare "Update Browser Required" / "Just
    # a moment…" etc. that the plain headless reader can't clear). It drives a stealth
    # browser (Byparr / a FlareSolverr-compatible `/v1` API) that defeats the JS/managed
    # challenge and returns the solved HTML, which extracts like a direct fetch. The `byparr`
    # compose service is part of the stock stack, so this default points at the on-box instance
    # (DEFAULT-ON, like the reader): a stealth browser IS heavier, but a solve only runs when a
    # fetch actually hits a wall the reader couldn't clear, so an idle box pays nothing. Like
    # the reader it is owner-pinned and never model-supplied; only the public target URL travels
    # in the request body. An empty field value disables the tier (a challenge just surfaces as
    # an honest block) — but note env_ignore_empty above: an empty JBRAIN_SOLVER_URL is treated
    # as absent and falls back to this default, so it does NOT disable it. To turn it off, point
    # JBRAIN_SOLVER_URL at a non-serving endpoint or remove the byparr service.
    solver_url: str = "http://byparr:8191"
    # The forward proxy the solver's browser must use, sent on every solve as byparr's
    # `X-Proxy-Server` header (its compose env also sets PROXY_SERVER). byparr sits on the fenced
    # `fetchers` network whose only way out is the squid egress (SECURITY_REVIEW_FIXES_PLAN.md
    # S2.3), so this is its route, not a preference. As with the URLs above, env_ignore_empty
    # means an empty JBRAIN_SOLVER_PROXY_URL falls back to this default rather than disabling it.
    solver_proxy_url: str = "http://egress:3128"
    # The same for the reader, sent as its `X-Proxy-Url` header: belt-and-braces beside the
    # proxy env compose gives it, since the reader image's Chromium launch is not ours to set.
    reader_proxy_url: str = "http://egress:3128"
    # Domains that go STRAIGHT to the challenge solver, skipping the direct+reader tiers that
    # only waste a round trip on them. A handful of majors (Reuters, WSJ, Bloomberg) run bot
    # management that rejects the plain fetch (401/403) AND rate-limits the headless reader
    # (429), so the direct→reader escalation always burns two failing legs before reaching the
    # stealth browser that has the only real chance. Listing a domain here routes its fetches
    # to the solver first; a solver miss still falls back to the normal path (so a byparr outage
    # degrades, never hard-fails). Suffix match, so `reuters.com` also covers `www.reuters.com`.
    # Empty disables the shortcut. Requires `solver_url` set (else the domain just fetches
    # normally). Superseded the prompt-level "avoid these outlets" steering — routing beats
    # asking the model to remember a blocklist.
    solver_first_domains: tuple[str, ...] = ("reuters.com", "wsj.com", "bloomberg.com")
    # Tavily Extract — a HOSTED fourth `web_fetch` recovery tier (after direct → reader →
    # byparr) that renders + un-walls a URL on Tavily's cloud, catching managed-wall / paywall
    # / JS-shell pages the on-box browser sidecars miss WITHOUT adding a sidecar the no-terminal
    # owner can't debug (docs/plans/TAVILY_FETCH_TIER_PLAN.md). The base URL + extract depth are
    # pinned here (never model-supplied); the API KEY and an on/off toggle are owner-set from the
    # PWA Settings panel (app.settings, the Gmail-credentials precedent), read live per fetch —
    # the stored key takes precedence over this env fallback, so the GUI is the live control
    # surface (no restart). Empty `tavily_url` disables the tier entirely; an empty key (stored
    # AND env) leaves it inert. Advanced depth un-walls harder at ~2× credits.
    tavily_url: str = "https://api.tavily.com"
    tavily_extract_depth: str = "advanced"
    tavily_api_key: str = ""
    # Brave Search API — web_search's metered middle tier (SearXNG → Brave → Tavily,
    # docs/plans/BROWSER_AGENT_PLAN.md B3). The base URL is pinned here; the key, toggle and
    # monthly query budget are owner-set from the PWA Settings panel, the stored key taking
    # precedence over this JBRAIN_BRAVE_API_KEY fallback. Empty `brave_url` unwires the tier.
    brave_url: str = "https://api.search.brave.com"
    brave_api_key: str = ""
    # Moltbook bearer key env fallback (docs/plans/JMOLT_PLAN.md). The stored key in
    # app.settings takes precedence; this JBRAIN_MOLTBOOK_API_KEY value is the fallback,
    # like the Tavily key. Empty (stored AND env) leaves jmolt unregistered/inert.
    moltbook_api_key: str = ""
    # Curated per-category RSS/Atom feeds backing jerv's `news_feed` tool (the daily brief's
    # discovery source, docs/plans/NEWS_FEED_PLAN.md). Keyed by a lowercase topic category; the
    # feed URLs are pinned here and never model-supplied — only the category name is chosen (and
    # validated against these keys). Feeds that carry `content:encoded` (NASA, Spaceflight Now,
    # Space.com, Space Coast Daily) return the FULL article body inline, so a full-text item is an
    # already-opened article rather than a lead. Local-first: a feed pull leaves the box only to
    # the pinned outlet, through the SSRF-guarded WebFetcher. Empty disables the tool (it reports
    # "not configured") while the sidecar still loads. Owner-editable feeds from PWA Settings are
    # NEWS_FEED_PLAN.md Wave C; this shipped map works with no operator action.
    news_feeds: dict[str, tuple[str, ...]] = {
        "space": (
            "https://www.nasa.gov/feed/",
            "https://spaceflightnow.com/feed/",
            "https://www.space.com/feeds.xml",
        ),
        "ai_tech": (
            "https://techcrunch.com/feed/",
            "https://www.theverge.com/rss/index.xml",
            "https://electrek.co/feed/",
        ),
        "national": (
            "https://feeds.npr.org/1001/rss.xml",
            "https://www.pbs.org/newshour/feeds/rss/headlines",
        ),
        "economy": (
            "https://feeds.bbci.co.uk/news/business/rss.xml",
            "https://feeds.npr.org/1006/rss.xml",
        ),
        "world": (
            "https://feeds.bbci.co.uk/news/world/rss.xml",
            "https://feeds.npr.org/1004/rss.xml",
        ),
        "local": ("https://spacecoastdaily.com/feed/",),
    }
    # The on-box RapidOCR sidecar — deterministic CPU OCR (docs/plans/RAPIDOCR_PLAN.md). It
    # cross-validates the VLM text extraction (both an `ocr` VLM row and a `tool="rapidocr"`
    # row are stored) and backs the direct `ocr` tools for jerv and the jcode sandbox. Part
    # of the stock stack, so this default points at the running service; empty degrades to
    # VLM-only OCR (the cross-check is skipped and the `ocr` tools report unavailable). The
    # base URL is pinned here, never model-supplied.
    rapidocr_url: str = "http://rapidocr:8000"
    # The `stems` sidecar (deploy/stems): Demucs on the CPU, splitting a song into vocals, drums,
    # bass and other for the song page's Stems tab and edit_music's `remove`
    # (docs/plans/YUE2_MUSIC_PLAN.md §6b). Stock stack, so this points at the running service;
    # empty turns stems off.
    stems_url: str = "http://stems:8000"
    # The `htmlrender` sidecar (deploy/htmlrender): HTML + CSS in, PNG out — the box's
    # general-purpose "render something visual to an image" service, first used by the
    # canvas tools and intended for any later tool wanting a flowchart/table/report card.
    # It renders MODEL-AUTHORED markup, which is only safe because the result is pixels
    # (never DOM the PWA executes) and because the container is egress-free by compose
    # topology. Part of the stock stack, so this default points at the running service;
    # empty disables the HTML lane (the canvas `html` op reports unavailable and the
    # shape-op lane keeps working). The base URL is pinned here, never model-supplied.
    htmlrender_url: str = "http://htmlrender:8000"
    # The `pysandbox` sidecar (deploy/pysandbox): Python code in, stdout + final value +
    # error out — the `run_python` tool's executor (docs/archive/EXACT_MATH_TOOLS_PLAN.md).
    # The api never executes the code; it POSTs here, which is what keeps ASSISTANT.md's
    # "no code execution in the agent" true with the tool shipped. The container is
    # egress-free by compose topology, read-only, holds no owner data and no credentials.
    # Part of the stock stack, so this default points at the running service; empty disables
    # the tool entirely — its sidecar is dropped from the registry and no persona is offered
    # it. The base URL is pinned here, never model-supplied.
    pysandbox_url: str = "http://pysandbox:8000"
    # The `videorender` sidecar (deploy/videorender, docs/plans/HTML_VIDEO_PLAN.md): an
    # animated HTML project in, an MP4 out. Egress-free by compose topology like the two
    # above, and sent owner pictures and audio only because of it. Stock stack, so this
    # points at the running service; empty disables video rendering. Never model-supplied.
    videorender_url: str = "http://videorender:8000"
    # The fenced headless browser (deploy/docker-compose.yml `browser`, playwright-mcp) the
    # `browse` sub-agent drives over MCP's streamable HTTP transport (docs/plans/
    # BROWSER_AGENT_PLAN.md). Stock stack, so this points at the running service (the
    # `pysandbox_url` pattern); empty drops the `browse` tool and the debug route reports
    # it unconfigured. Pinned here, never model-supplied.
    browser_mcp_url: str = "http://browser:8931/mcp"
    # The browse run's budgets: actions per run, wall-clock seconds, and distinct pages.
    browse_max_steps: int = 20
    browse_wall_seconds: float = 240.0
    browse_max_pages: int = 12
    # The `sdr` radio sidecar (deploy/sdr), OPT-IN behind the `sdr` compose profile and
    # egress-free by topology. Pinned here and never model-supplied: the SDR tools take a
    # frequency and a mode, never a URL, so the `stream.py` SSRF guard stays untouched
    # (docs/plans/SDR_RADIO_PLAN.md §4.4). Empty (the default) means no radio on this box,
    # and the probe/capture routes report that rather than failing obscurely.
    sdr_url: str = ""
    # The panel-flasher sidecar (deploy/endpoint), egress-free by topology. Pinned here
    # and never model-supplied — nothing about flashing is reachable by an agent, only by
    # the owner. Part of the stock stack, so this default points at the running service
    # (the `pysandbox_url` pattern, NOT `sdr_url`'s): a profile plus an empty default
    # would mean editing .env on the host to enable a feature the owner reaches only
    # through the PWA, which is the terminal dependency CLAUDE.md #10 exists to remove.
    # Empty still disables it, and Ops says so rather than failing obscurely.
    endpoint_url: str = "http://endpoint:8000"
    # The Minecraft sidecar's control surface (deploy/minecraft). Part of the stock stack
    # like `endpoint_url`, and for the same reason: on by default, so turning it on is
    # never a host .env edit. It runs on the HOST network (NetherNet needs the box's real
    # address), so it is reached through the host gateway and takes a bearer. Empty URL
    # disables the debug routes, which then say so.
    minecraft_url: str = "http://host.docker.internal:19180"
    minecraft_token: str = ""
    # The `camaudio` sidecar (deploy/camaudio, docs/plans/DOOR_TALK_PLAN.md §2): go2rtc, the
    # cameras' microphones and speakers. Its API and RTSP server answer on the `cameras`
    # network, which only it and the api join; `camaudio_clip_base` is where its ffmpeg fetches
    # a saying from the api. An empty `camaudio_url` leaves the box without camera audio.
    camaudio_url: str = ""
    camaudio_rtsp: str = "rtsp://camaudio:8554"
    camaudio_clip_base: str = "http://api:8000/internal/camaudio/clip"
    # The cast sidecar (deploy/cast, the jpanel Cast spike): the house's Chromecast TVs.
    # Host-networked like Minecraft, for mDNS; its bearer is `cast.token` from the
    # internal secrets, so there is no setting for it. Empty disables the debug routes.
    cast_url: str = "http://host.docker.internal:19190"
    # The jcontrol sidecar (deploy/jcontrol): Jerv's agent on the owner's PCs through
    # JControl. Host-networked for mDNS, listening on the bridge gateway only; its bearer
    # is `jcontrol.token`. Empty drops the `jcontrol` tool.
    jcontrol_url: str = "http://host.docker.internal:19191"
    # The house's DNS (deploy/adguard). Host-networked for port 53 on the LAN; its UI and
    # API listen only on the docker bridge gateway, which is what host.docker.internal
    # names. Its password is `adguard.token`, so there is no setting for it. Empty
    # disables the home-network routes, which then say so.
    adguard_url: str = "http://host.docker.internal:3053"
    # Read-only mount of this repo's `firmware/` directory, off the checkout the box
    # already keeps current (deploy/update-inner.sh). The panel firmware IS that checkout:
    # `version.txt` plus the built images in `dist/`, so a flash needs no network and no
    # credential, and `Ops -> Update` is what ships a new firmware (CLAUDE.md #10).
    firmware_dir: str = "/firmware"
    # The same, for the second board (`firmware-c6/`, the ESP32-C6 panel). One setting
    # per board rather than a parent mount: see `jbrain.api.endpoint.BOARDS`.
    firmware_c6_dir: str = "/firmware-c6"
    # The GrowBot's flash set (`growbot/firmware/`: the pinned MicroPython UF2, the patched
    # robot firmware and SHA256SUMS), mounted read-only off the checkout like the panels'.
    growbot_firmware_dir: str = "/growbot-firmware"
    # `growbot/patches/` off the same checkout, read for `upstream.json`: which upstream
    # GrowBot commit the served copy was built from, so the box can tell when the official
    # repo publishes new body policies (jbrain.growbot.upstream).
    growbot_patches_dir: str = "/growbot-patches"
    # The GrowBot sidecar, for its bearer-checked `/internal/robots` (who is on the relay)
    # and `/internal/robots/drop` (close a revoked robot). Reached on `growbot_lane`.
    growbot_url: str = "http://growbot:8810"
    # The box's own LAN address (`https://jbrain.local`), already set on the host as
    # JBRAIN_LAN_ADDR for Caddy's local HTTPS site — declared here so the api can read the
    # same value. A room endpoint sits on this LAN, so this is the address it should be
    # told to use: the alternative is whatever host the OWNER's browser happened to be on
    # when they pressed Flash, which sends every frame out through the tunnel and back.
    # Empty (no LAN site) falls back to that request address, which still works.
    lan_addr: str = ""
    # The neural wall display (deploy/wall) draws a reach-out tendril when jerv runs a web
    # tool. We POST a tiny {"kind": "web_search"|"web_fetch"} marker to the wall service —
    # best-effort, no owner data, failures ignored. Empty disables the emit (no web tendrils).
    brain_events_url: str = ""
    # The `tts-stt` speech service's Kokoro TTS base URL (deploy/tts-stt). The PWA read-aloud
    # proxy (/api/brain/tts, /api/brain/voices) targets it, and the tts_debug flag is pushed
    # to its /event. Separate from brain_events_url (the wall) since TTS is its own always-on
    # service now. Empty -> the read-aloud proxy 503s (no voices).
    brain_tts_url: str = ""
    # The Open-Meteo upstreams backing jerv's `weather` tool (docs/reference/ASSISTANT.md,
    # DESIGN.md "weather_card tool-view"). Free, no API key, so these default to the
    # public endpoints; empty disables the tool (it reports "not configured") while the
    # sidecar still loads. Like SearXNG, the base URLs are pinned here and never
    # model-supplied; only a public place name + a city-center coordinate go out.
    open_meteo_forecast_url: str = "https://api.open-meteo.com"
    open_meteo_geocode_url: str = "https://geocoding-api.open-meteo.com"
    # The Open-Meteo Archive upstream backing jerv's `weather_history` tool (past
    # temperature/humidity → computed heat index). Same family, key, and egress profile
    # as the forecast URLs (public place name + city-center coordinate only); empty
    # disables the tool (it reports "not configured") while the sidecar still loads.
    open_meteo_archive_url: str = "https://archive-api.open-meteo.com"
    # The NHC feed backing jerv's `hurricane` tool (DESIGN.md "hurricane_card
    # tool-view"). Free, no API key, so this defaults to the public endpoint; empty
    # disables the tool (it reports "not configured") while the sidecar still loads.
    # The base URL is pinned here and never model-supplied; it is the GLOBAL
    # active-storm list and takes no query, so the request carries no location at all
    # (the only place name that goes out is the shared weather geocoder).
    nhc_current_storms_url: str = "https://www.nhc.noaa.gov/CurrentStorms.json"
    # The forecast-track / cone + impact feeds for the tabbed hurricane card
    # (docs/archive/HURRICANE_TABS_PLAN.md). All free, no API key, pinned with public defaults;
    # empty disables that source (the card degrades gracefully). The NHC ArcGIS
    # MapServers are queried by storm identity (no location); the NWS API is queried by
    # the geocoded city center (the same coarseness as the weather tool's Open-Meteo
    # call — never the owner's precise fix). The track/cone and surge MapServers share
    # one base host today (both live under `.../tropical`) but stay independently
    # env-overridable so either can be repointed without the other.
    nhc_tropical_mapserver_url: str = (
        "https://mapservices.weather.noaa.gov/tropical/rest/services/tropical"
    )
    nhc_surge_mapserver_url: str = (
        "https://mapservices.weather.noaa.gov/tropical/rest/services/tropical"
    )
    nws_api_url: str = "https://api.weather.gov"
    # The external reverse-geocoder fallback (Phase 7 Wave 4b), Nominatim-compatible.
    # DEFAULT OFF: empty means the connector is never registered, so there is no
    # off-box geocoding path at all. When set, a lookup still leaves the box only on
    # an owner-approved egress Proposal (coordinates only — no free-text slot).
    external_geocoder_url: str = ""
    # jerv's nearby_places (owner, 2026-12-23: "OpenStreetMap, coarse area only"). Only a
    # grid-snapped search square is sent (jbrain/nearbyplaces.py). Empty turns it off.
    overpass_url: str = "https://overpass-api.de/api/interpreter"
    # Cookies require HTTPS in production; tests and local dev run plain HTTP.
    secure_cookies: bool = True
    # With secure_cookies on, the session cookie is `__Host-<session_cookie>`; a request still
    # carrying the legacy name is migrated silently (api/session_cookie.py). The legacy name
    # has no cut-off: a migrated browser never reads it again, and a client that never sees
    # the migration response (the owner app's OkHttp notification relay) must keep working.

    # One-time install reset (W3.3 cutover): when set, the `jbrain.install_wipe`
    # one-shot drops + rebuilds the schema, clears blob/backup storage, and
    # enables the v3 pipeline — then writes a sentinel so it NEVER runs twice.
    # Off by default; a deliberate, destructive opt-in for a fresh install.
    wipe_on_first_deploy: bool = False

    # Self-hosted local models: the only models there are (the cloud providers were
    # removed, owner 2026-12-19). Turned on by deploy/install.sh (the `local-llm` compose
    # profile + scripts/local-llm-setup.sh). When false the `local` client is still wired
    # but nothing routes to it, so a box without it has no model at all. Default off so a
    # dev/test process never reaches for a gateway that isn't there.
    local_llm_enabled: bool = False
    # OPT-IN owner debug console (docs/runbooks/DEBUG_ACCESS.md): the gate for the
    # capability-token surface (/api/debug/*) the owner uses to let an external
    # assistant run prompt iteration, read-only SQL, logs, and live LLM routing.
    # OFF by default — when false the debug router is not mounted and minting is
    # refused, so the feature adds zero surface unless the owner turns it on.
    debug_access_enabled: bool = False
    # Per-note pipeline flow trace (jbrain.analysis.flow_trace): the write path
    # emits one structured INFO event per seam — the attachment's vision read, then
    # each per-fact commit decision — each keyed by note_id, so an operator
    # tailing the worker logs can watch a single note's facts flow end to end and
    # see exactly where an edge is dropped, refreshed, or superseded. Pure
    # observability: it changes no disposition. AUTO-ARMS when debug_access_enabled
    # is on (an enabled console is the debugging session this is for); this flag is
    # an explicit override to trace WITHOUT the console. Read once per process, so
    # flip the env and restart the worker.
    analysis_trace: bool = False
    # Future-GPU escape hatch: any OpenAI-compatible server (the llama-swap gateway
    # the local-llm profile runs, or an Ollama default).
    local_llm_url: str = "http://localhost:11434/v1"
    # OPT-IN on-box image generation: a ComfyUI service (FLUX.2 klein on the owner's
    # Strix Halo box) JBrain manages through the `comfyui` compose profile, the
    # sibling of the local-llm gateway (docs/archive/IMAGE_GEN_SERVICE_PLAN.md). EMPTY URL
    # DISABLES the feature: main.py wires no client and the tools never reach the
    # registry — graceful degrade, mirroring a provider hidden when unkeyed. The URL
    # is the functional gate; `comfyui_enabled` mirrors the install-time choice for
    # parity with local_llm_enabled. scripts/comfyui-setup.sh sets both.
    comfyui_url: str = ""
    comfyui_enabled: bool = False
    # YuE2's music service (`gufo-music`, docs/plans/YUE2_MUSIC_PLAN.md): llama-swap in front
    # of Gufo's audio-generation server. Compose sets it on every box; the service exists only
    # while a gufo-backed model is installed, so unreachable is the normal state elsewhere.
    gufo_music_url: str = ""
    # Read-only mount of the provisioned image weights (./comfyui-models): a model is
    # installed when its files are here, and the settings screen reports each model's real
    # on-disk footprint for the shared RAM meter. The API only stats files here — host/infra
    # files, not application blobs, so the read sits outside the storage abstraction
    # (same rationale as local_models_dir / host_metrics' /proc read).
    comfyui_models_dir: str = "/data/comfyui-models"
    # Overall budget for ONE render (cold model load + sampling + tiled VAE decode).
    # klein's 4-step render takes seconds once warm, but a cold ~16 GB load on a busy box
    # can take minutes, so this is generous: it's the ceiling for a render that genuinely
    # hung, not the expected duration.
    comfyui_timeout: float = 1800.0
    # Local models on one box are slow — a 30B+ doing a long OCR/extraction at a few
    # dozen tok/s can run for minutes. A 120s default would time out mid-generation and
    # the job would retry-loop, never finishing. Give the client a generous ceiling;
    # queue backoff still covers a genuinely wedged server.
    local_llm_timeout: float = 600.0
    # The model name the bare `local` provider spec resolves to (local:<model>)
    # when no curated catalog model is selected — the local server's served model.
    # A plain default so the spec is always concrete.
    local_llm_model: str = "local"
    # Catalog ids (jbrain.llm.local_catalog) the operator has provisioned and wants
    # offered in the settings screen. Empty + enabled falls back to the single
    # generic `local_llm_model` escape-hatch choice. Set by the install/update path
    # (JBRAIN_LOCAL_MODELS) alongside the downloaded weights.
    local_models: list[str] = []
    # Read-only mount of the provisioned weights (scripts/local-llm-setup.sh's
    # ./local-models), so the settings screen can report each model's REAL on-disk
    # footprint instead of the catalog's nominal estimate. The API only stats files
    # here — host/infra files, not application blobs, so the read sits outside the
    # storage abstraction (same rationale as host_metrics' /proc read).
    local_models_dir: str = "/data/local-models"
    # The fraction of physical RAM the residency budget keeps FREE. The app is the box's sole
    # model evictor (the gateway never swaps on its own — every model is a llama-swap
    # `swap: false` member): before a model loads, jbrain.llm.residency.ensure_room evicts the
    # FEWEST resident models needed to keep >= this fraction free after it's resident (weights
    # + KV, biggest-first, staged last), so any model loads by unloading others until it fits.
    # Measured against live /proc/meminfo `used`, so image-gen and OS pressure count too. This
    # replaced the old all-or-nothing pin that hard-locked the host by co-residing ~91 GB with
    # no headroom (docs/runbooks/STRIX_HALO_SETUP.md "hard-freeze / OOM hardening"). 0.15 =
    # keep 15% free — low enough to co-reside the recommended gpt-oss-120b + Qwen3-VL set on a
    # 128 GB box, high enough to hold a real margin against the kernel-reclaim freeze the floor
    # exists to prevent. Lower it (e.g. 0.125) for more co-residence room at a thinner margin;
    # raise it for more safety at the cost of more eviction.
    local_llm_free_ram_fraction: float = 0.15
    # On-box speech-to-text: Parakeet, in the same `tts-stt` service as Kokoro and on the same
    # port (docs/plans/PARAKEET_STT_PLAN.md), so its URL is `brain_tts_url`'s; see `stt_url`.
    # It loads on the first clip and unloads itself when idle. Audio and video attachments
    # transcribe through it, and jerv gets a transcribe tool; with no TTS server configured
    # no client is wired, audio attachments extract to nothing, and the tool reports "not
    # configured".
    #
    # Generous ceiling for one transcription: Parakeet queues a clip that finds it busy
    # rather than refusing it, and a three-hour recording runs for minutes on the CPU. Queue
    # backoff still covers a genuinely wedged server.
    stt_timeout: float = 1800.0
    # Per-attachment size budget (the docs/reference/ANALYSIS.md "Dispatcher-level policy"
    # cap, OCR's MAX_OCR_BYTES sibling): ingest skips enqueueing transcription for
    # larger files, with a logged warning and no cache row, so a smaller re-upload
    # transcribes normally. 100 MB ~ a long lossy recording.
    stt_max_bytes: int = 100 * 1024 * 1024

    @property
    def stt_url(self) -> str:
        return stt_url(self.brain_tts_url)

    # OPT-IN Gmail access for the `archivist` persona (docs/archive/EMAIL_ARCHIVIST_PLAN.md):
    # OAuth2 client credentials + a long-lived refresh token, minted once by
    # scripts/gmail-oauth-bootstrap.py and pasted here. No token table, no DB — a
    # single-owner box, so a config secret mirrors `mqtt_ingest_secret`. EMPTY
    # `gmail_refresh_token` DISABLES the feature (fail-closed): the client is not
    # wired and the gmail_* tools drop from the registry, the same graceful degrade
    # as comfyui_url. The scope minted is `gmail.modify` (read + label +
    # archive, never delete); `gmail_api_url`/`gmail_token_url` are pinned, never
    # model-supplied.
    gmail_client_id: str = ""
    gmail_client_secret: str = ""
    gmail_refresh_token: str = ""
    gmail_api_url: str = "https://gmail.googleapis.com/gmail/v1"
    gmail_token_url: str = "https://oauth2.googleapis.com/token"

    # OPT-IN code mode (docs/archive/JCODE_PLAN.md): a sandboxed coding-session
    # SIDECAR running xAI's Grok Build (`grok`) against an on-box coder model, fronted
    # by the PWA. NOT a knowledge agent — it reads no notes and is not in the agent
    # loop; the api only PROXIES its control surface to the owner (Wave J2). EMPTY
    # `jcode_url` DISABLES the feature (fail-closed): no jcode routes, no launcher tile
    # — the same graceful degrade as comfyui_url. `jcode_token` is the
    # shared bearer the api presents to the internal control server; `jcode_enabled`
    # mirrors the install-time choice for parity with the other opt-in services.
    jcode_url: str = ""
    jcode_enabled: bool = False
    jcode_token: str = ""
    jcode_model: str = JCODE_DEFAULT_MODEL
    # The planner model for code mode's grok `plan` subagent (routed to
    # `[subagents.models] plan`). Split from jcode_model so the owner can run a separate
    # reasoner for planning while the coder executes — the second half of the jcode LLM
    # card. The api resolves the stored override (Settings → LLM), the "same" sentinel
    # (single-model: planner == executor, no separate pin), or this default, and passes
    # the served name per session as JCODE_GROK_PLAN_MODEL — grok-config.sh omits the pin
    # when it's empty. Both default to Gufo's Qwen4, the engine's own model.
    jcode_planner_model: str = JCODE_DEFAULT_MODEL
    # Host-mode web preview (docs/archive/JCODE_PREVIEW_HOST_PLAN.md): the zone previews hang
    # under, so a session is reachable at https://<slug>-preview.<jcode_preview_base_host>.
    # The preview proxy enforces this in-process (the request Host must be exactly
    # `<slug>-preview.<base>`) so a sandbox-run dev app can never be served on the owner
    # origin even if the edge is misconfigured. Empty (the default) fail-closes the proxy.
    jcode_preview_base_host: str = ""
    # Caddy's main site address (JBRAIN_SITE_ADDR): `http://<name>` in Cloudflare tunnel mode,
    # a bare name when Caddy fetches its own certificate. Only tunnel mode renders the GrowBot
    # away site (deploy/proxy-preview-conf.sh), so only it may hand out its link.
    site_addr: str = ""
    # The shared jcode token the in-sandbox grok CLI presents to the api's residency-aware
    # jcode LLM proxy (Authorization: Bearer). The external-LLM endpoint forwards straight
    # to the local-llm gateway (JBRAIN_LOCAL_LLM_URL), so it needs no separate shim URL;
    # off the jcode profile the coder isn't resident and that endpoint fail-closes.
    jcode_gateway_token: str = ""

    # OPT-IN job launcher (docs/archive/JLAUNCH_PLAN.md): a sidecar control server that runs
    # a registered long-running one-shot computation (the Erdos-Straus census is the first
    # spec) as a supervised job with a live terminal, start/stop/kill, and a public,
    # shareable results page + artifact. EMPTY `jlaunch_url` DISABLES the feature
    # (fail-closed): no jlaunch routes, no launcher tile — the same graceful degrade as
    # jcode/comfyui. `jlaunch_token` is the shared bearer the api presents to the internal
    # control server; `jlaunch_enabled` mirrors the install-time choice for parity.
    jlaunch_url: str = ""
    jlaunch_enabled: bool = False
    jlaunch_token: str = ""

    # JPet — the family wall pet (docs/archive/JPET_PLAN.md). The drives tick runs in
    # the web process on this cadence (brisker than the tasks tick so the pet feels
    # live); it's pure arithmetic, never the job queue, so the pet always takes
    # second seat. The pet lives in `jpet_domain` — the safe family domain the kids
    # can reach, NEVER health/finance/location — and starts named `jpet_name`.
    jpet_tick_seconds: float = 30.0
    jpet_domain: str = "general"
    jpet_name: str = "Blink"

    # JSON object of per-task "provider:model" overrides, merged over the
    # adapter defaults — see jbrain.llm.router.TASK_DEFAULTS.
    llm_tasks: dict[str, str] = {}
    # JSON object of capability-tier "provider:model" overrides (high/low/vision),
    # merged over jbrain.llm.router.TIER_DEFAULTS. A prompt file declares the tier
    # it needs (strength:); the router resolves that tier to a model here — unless
    # the task is explicitly pinned in llm_tasks, which wins.
    llm_tiers: dict[str, str] = {}
    # "provider:model" -> $/M tokens, applied at query time over llm_usage —
    # docs/reference/ANALYSIS.md "Cost estimates". Empty: every model runs on the box, so
    # tokens cost nothing per call; old cloud rows in the ledger just show no cost.
    llm_prices: dict[str, dict[str, float]] = {}


def get_settings() -> Settings:
    return Settings()
