import asyncio
import datetime as dt
import functools
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Any

import httpx
import structlog
from fastapi import FastAPI, Request
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from jbrain import (
    box_events,
    box_updates,
    external_calls,
    model_calls,
    phone_trail,
    public_base,
)
from jbrain.access_log import hide_secret_params
from jbrain.agent.agents import MINECRAFT_DAVE_INGAME_TOOLS
from jbrain.agent.artifact_labels import ArtifactLabelRepo
from jbrain.agent.attachments import TurnAttachmentRepo
from jbrain.agent.brainevents import (
    build_event_emitter,
    build_flag_emitter,
    build_value_emitter,
)
from jbrain.agent.browse import BrowseAgent
from jbrain.agent.browsetools import build_browse_handlers
from jbrain.agent.camera_alerts import CameraAlertRunner, run_camera_alert_loop
from jbrain.agent.cameraaudiotools import build_camera_audio_handlers
from jbrain.agent.camerachat import ChatCameraGate
from jbrain.agent.cameraeventtools import build_camera_event_handlers
from jbrain.agent.cameratools import build_camera_handlers
from jbrain.agent.cardtools import build_card_handlers
from jbrain.agent.casttools import build_cast_handlers, cast_artifacts
from jbrain.agent.chat_media import ChatMediaReaper
from jbrain.agent.chat_relays import ChatRelays
from jbrain.agent.chat_reread import ChatRereads
from jbrain.agent.chat_retention import chat_retention_loop
from jbrain.agent.chat_search_asks import ChatSearchAsks
from jbrain.agent.chatrelaytools import build_chat_message_handlers
from jbrain.agent.chatsearchtools import build_chat_search_handlers
from jbrain.agent.continuation import (
    InChatSteps,
    PlanContinuationRunner,
    run_plan_continuation_loop,
)
from jbrain.agent.croptools import build_crop_handlers
from jbrain.agent.desktoptools import JervDesktop, build_desktop_handlers
from jbrain.agent.drawtools import build_canvas_handlers
from jbrain.agent.externaltools import build_external_handlers
from jbrain.agent.fetchtools import build_fetch_image_handlers
from jbrain.agent.foodlogtools import build_food_log_handlers
from jbrain.agent.future_task_board import FutureTaskBoard
from jbrain.agent.future_task_turns import FutureTaskLane
from jbrain.agent.futuretasktools import FutureTaskLaneRepo, FutureTaskRepo
from jbrain.agent.genmodeltools import build_generation_model_handlers
from jbrain.agent.gmailtools import build_gmail_handlers
from jbrain.agent.grabtools import build_grab_frame_handlers
from jbrain.agent.grokipediatools import build_grokipedia_handlers
from jbrain.agent.handoff import HandoffRunner, build_handoff_handlers
from jbrain.agent.hurricanetools import build_hurricane_handlers
from jbrain.agent.imagegentools import build_image_handlers
from jbrain.agent.imagemaketools import build_image_make_handlers
from jbrain.agent.inline_video import InlineVideos
from jbrain.agent.jcontroltools import build_jcontrol_handlers
from jbrain.agent.jmolt_digest import JmoltDigest
from jbrain.agent.jmolt_integrity import JmoltIntegrity, run_jmolt_integrity_loop
from jbrain.agent.jmolt_night import (
    JmoltNightRunner,
    SingleFlightLane,
    run_jmolt_night_loop,
)
from jbrain.agent.jmolt_sweep import JmoltSweep, run_jmolt_sweep_loop
from jbrain.agent.jstreamtools import build_jstream_handlers
from jbrain.agent.kept_artifacts import KeptArtifactRepo
from jbrain.agent.locationtools import chat_location_switch
from jbrain.agent.loop import ToolHandler
from jbrain.agent.media_results import MediaResults
from jbrain.agent.memory import MemoryRepo, MemoryService
from jbrain.agent.minecraftadmin import build_minecraft_admin_handlers
from jbrain.agent.minecraftmap import build_minecraft_map_handlers
from jbrain.agent.minecraftmarkers import build_minecraft_markers_handlers
from jbrain.agent.minecraftreplicator import build_minecraft_replicator_handlers
from jbrain.agent.minecrafttools import build_minecraft_handlers
from jbrain.agent.minecrafttransport import build_minecraft_transport_handlers
from jbrain.agent.minecraftwormhole import build_minecraft_wormhole_handlers
from jbrain.agent.moltbooktools import build_moltbook_handlers
from jbrain.agent.moltbookwritetools import build_moltbook_write_handlers
from jbrain.agent.musicmaketools import build_music_make_handlers
from jbrain.agent.musicmaketools import render_failure as music_failure
from jbrain.agent.musicrenders import ChatMusicRenders
from jbrain.agent.narrationjobs import NarrationJobs
from jbrain.agent.ocrtools import build_ocr_handlers
from jbrain.agent.paneltools import build_panel_handlers
from jbrain.agent.pdfreadtools import build_pdf_read_handlers
from jbrain.agent.pdftools import build_pdf_handlers
from jbrain.agent.portaltools import build_portal_handlers
from jbrain.agent.priming import persona_prompts
from jbrain.agent.proposals import ProposalRepo
from jbrain.agent.publicrecordstools import build_public_records_handlers
from jbrain.agent.puppettools import build_puppet_handlers
from jbrain.agent.pythontools import build_python_handlers, music_audio
from jbrain.agent.readtools import build_registry
from jbrain.agent.relay_turns import RelayRunner, run_relay_loop
from jbrain.agent.reminder_turns import ReminderRunner, run_reminder_loop
from jbrain.agent.remindertools import ReminderRepo
from jbrain.agent.researchtools import build_research_report_handlers
from jbrain.agent.rpgtools import RulesPrompt
from jbrain.agent.run_bus import RunBus
from jbrain.agent.runlog import AgentRunLog, RunLogReader, reap_stranded_loop
from jbrain.agent.sandbox_inputs import artifact_inputs
from jbrain.agent.savetools import build_save_file_handlers
from jbrain.agent.sdrtools import build_sdr_handlers
from jbrain.agent.session import AgentSessionRepo
from jbrain.agent.streamtools import build_stream_handlers
from jbrain.agent.task_pads import TaskPads
from jbrain.agent.tiletools import build_tile_ring_handlers
from jbrain.agent.tool_artifacts import ToolArtifactRepo
from jbrain.agent.transcribetools import build_transcribe_handlers
from jbrain.agent.transcript_store import AgentTranscript
from jbrain.agent.turn_feed import PREFIX as TURN_PREFIX
from jbrain.agent.turn_feed import RemoteTurns
from jbrain.agent.videoassettools import build_video_asset_handlers
from jbrain.agent.videomaketools import build_video_make_handlers, video_watch
from jbrain.agent.videotools import build_video_handlers
from jbrain.agent.videowatchtools import build_video_watch_handlers, whisper_hear
from jbrain.agent.visiontools import build_compare_handlers
from jbrain.agent.watches import WatchRepo
from jbrain.agent.watchlane import SharedFetches, WatchLane, WatchWakeRunner, run_widget_watch_loop
from jbrain.agent.weatherhistorytools import build_weather_history_handlers
from jbrain.agent.weathertools import build_weather_handlers, build_weather_umbrella
from jbrain.agent.webtools import build_web_handlers
from jbrain.agent.widgethelper import ResearchRunner
from jbrain.agent.widgetlibrary import LibraryRepo, WidgetLibrary
from jbrain.agent.widgets import WidgetRepo
from jbrain.agent.widgettools import WidgetRunner, build_widget_handlers
from jbrain.agent.wikiwritetools import build_wiki_write_handlers
from jbrain.analysis.converse import NOTE_CONVERSE_SPEC
from jbrain.analysis.hygiene import ENTITY_HYGIENE_SPEC
from jbrain.analysis.rebuild import GRAPH_REBUILD_SPEC
from jbrain.analysis.reembed import REEMBED_SPEC
from jbrain.analysis.repo import SqlAnalysisRepo
from jbrain.analysis.tagconsolidate import TAG_CONSOLIDATE_SPEC
from jbrain.api import (
    agent,
    analysis,
    auth,
    brain,
    cast_notices,
    chat_attachments,
    chat_share,
    debug,
    debug_cast,
    debug_chat_relays,
    debug_expiry,
    debug_image,
    debug_jlaunch,
    debug_lanwatch,
    debug_minecraft,
    debug_panel,
    debug_puppets,
    debug_tokens,
    debug_toolreview,
    debug_tracker,
    debug_tts,
    debug_video,
    debug_widgets,
    devices,
    external_llm,
    feed,
    food,
    growbot,
    growbot_body,
    growbot_bodytests,
    growbot_brain,
    growbot_brainlog,
    growbot_calls,
    growbot_dream_art,
    growbot_flash,
    growbot_llm,
    growbot_personas,
    growbot_policies,
    growbot_upstream,
    growbot_voices,
    health,
    home_network,
    image_assist,
    images,
    images_render,
    install,
    intake,
    internal_auth,
    jlaunch,
    jlaunch_share,
    jlaunch_terminal,
    jshare,
    jshare_public,
    lan_ca,
    llm_internal,
    location_app,
    locations,
    minecraft_share,
    mqtt,
    music_assist,
    music_render,
    notes,
    notifications,
    ops,
    owner_devices,
    owner_tunnel,
    owntracks,
    pairing,
    panel_agent,
    panel_alarms,
    panel_convo,
    panel_debug,
    panel_messages,
    panel_notice,
    panel_settings,
    phone_logs,
    phone_widgets,
    plans,
    proposals,
    research_library,
    research_share,
    runs,
    sdr,
    search,
    sessions,
    tiles,
    updates,
    videos,
    watch_talk,
    wiki,
)
from jbrain.api import (
    appointments as appointments_api,
)
from jbrain.api import brave_settings as brave_settings_api
from jbrain.api import camera_audio as camera_audio_api
from jbrain.api import camera_cast as camera_cast_api
from jbrain.api import camera_motion as camera_motion_api
from jbrain.api import camera_settings as camera_settings_api
from jbrain.api import cameras as cameras_api
from jbrain.api import card_prices_settings as card_prices_settings_api
from jbrain.api import cards as cards_api
from jbrain.api import chat_relays as chat_relays_api
from jbrain.api import chat_search as chat_search_api
from jbrain.api import client_frames as client_frames_api
from jbrain.api import client_ip as client_ip_api
from jbrain.api import dictate as dictate_api
from jbrain.api import door_talk as door_talk_api
from jbrain.api import drills as drills_api
from jbrain.api import (
    endpoint as endpoint_api,
)
from jbrain.api import (
    engine as engine_api,
)
from jbrain.api import future_tasks as future_tasks_api
from jbrain.api import gmail_settings as gmail_settings_api
from jbrain.api import image_settings as image_settings_api
from jbrain.api import jcontrol as jcontrol_api
from jbrain.api import jpanel as jpanel_api
from jbrain.api import kept as kept_api
from jbrain.api import keyboard as keyboard_api
from jbrain.api import (
    lan_devices as lan_devices_api,
)
from jbrain.api import lists as lists_api
from jbrain.api import llm_settings as llm_settings_api
from jbrain.api import map_places as map_places_api
from jbrain.api import medical_refs as medical_refs_api
from jbrain.api import minecraft as minecraft_api
from jbrain.api import moltbook_settings as moltbook_settings_api
from jbrain.api import panel_ws as panel_ws_api
from jbrain.api import pet as pet_api
from jbrain.api import puppets as puppets_api
from jbrain.api import reddit_settings as reddit_settings_api
from jbrain.api import rpg_campaigns as rpg_campaigns_api
from jbrain.api import rpg_characters as rpg_characters_api
from jbrain.api import rpg_games as rpg_games_api
from jbrain.api import rpg_pictures as rpg_pictures_api
from jbrain.api import rpg_seat_links as rpg_seat_links_api
from jbrain.api import rpg_snapshots as rpg_snapshots_api
from jbrain.api import rpg_traveller as rpg_traveller_api
from jbrain.api import rpg_traveller_creation as rpg_traveller_creation_api
from jbrain.api import rpg_voice as rpg_voice_api
from jbrain.api import settings as settings_api
from jbrain.api import shared_pads as shared_pads_api
from jbrain.api import (
    task_attachments as task_attachments_api,
)
from jbrain.api import (
    tasks as tasks_api,
)
from jbrain.api import tavily_settings as tavily_settings_api
from jbrain.api import themes as themes_api
from jbrain.api import tile_settings as tile_settings_api
from jbrain.api import widget_library as widget_library_api
from jbrain.api import widget_share as widget_share_api
from jbrain.api import widgets as widgets_api
from jbrain.api.brain import qwen_installed
from jbrain.api.debug_activity import DebugActivity
from jbrain.api.research_service import ResearchLibrary
from jbrain.api.same_site import SameSiteGuard
from jbrain.appointments.repo import SqlAppointmentsRepo
from jbrain.audio.tagger import SoundTagger
from jbrain.audio.tts import speak as tts_speak
from jbrain.audio.voice_clones import VoiceCloneRepo
from jbrain.audio.voiceprint import VoiceprintClient
from jbrain.auth.owner import owner_principal_id
from jbrain.auth.repo import SqlAuthRepo
from jbrain.cameras.activity import CameraActivityRepo
from jbrain.cameras.audio import CameraAudio, ClipShelf, Go2rtcApi
from jbrain.cameras.audio import sync_loop as camera_audio_sync_loop
from jbrain.cameras.chat_switches import ChatCameras, RunCameraOpener
from jbrain.cameras.config import CameraConfig, load_cameras
from jbrain.cameras.door_cast import DoorCast
from jbrain.cameras.ear import Ear, run_ear_loop
from jbrain.cameras.follow import CameraFollow
from jbrain.cameras.motion import MotionPipeline, run_return_loop
from jbrain.cameras.motion_store import MotionEvent, MotionEventRepo, MotionSettingsRepo, ZoneRepo
from jbrain.cameras.objects import ObjectDetectClient
from jbrain.cameras.package_store import PackageRepo
from jbrain.cameras.packages import PackageWatch, run_package_loop
from jbrain.cameras.retention import camera_retention_loop
from jbrain.cameras.stills import camera_still_keeper, camera_still_loader
from jbrain.cameras.talk_grants import TalkGrants
from jbrain.cameras.thingino import ThinginoCamera
from jbrain.cameras.views import CameraViewRepo
from jbrain.cameras.watcher import MotionWatcher, run_watch_loop
from jbrain.captions import fetch_caption_transcript
from jbrain.cards.graded import GradedPrices
from jbrain.cards.uploads import card_upload_sweep_loop
from jbrain.cast.briefing import BriefingCasts
from jbrain.cast.service import CastService, meta_line
from jbrain.cast.sidecar import Sidecar
from jbrain.citygeocode import CityGeocoder
from jbrain.coder import llm_route as coder_llm_route
from jbrain.coder import mcp_route as coder_mcp_route
from jbrain.coder import preview as coder_preview
from jbrain.coder import pty_bridge as coder_pty
from jbrain.coder import routes as coder_routes
from jbrain.coder import supervisor as coder_sup
from jbrain.coder import vnc_bridge as coder_vnc
from jbrain.coder import web_tools
from jbrain.coder.bookkeeping import run_sweeps, sweep_sessions
from jbrain.coder.public_address import PublicAddress
from jbrain.coder.registry import CoderRegistry
from jbrain.coder.runner import CoderRunner, CoderTurn
from jbrain.coder.secrets import RelayKey
from jbrain.coder.sessions import CoderDeps, SandboxRepo
from jbrain.config import Settings, get_settings
from jbrain.connectors.base import ConnectorRegistry
from jbrain.connectors.geocoding import geocode_connectors
from jbrain.connectors.medical import medical_connectors
from jbrain.connectors.repo import SqlConnectorCache
from jbrain.connectors.service import ConnectorService
from jbrain.db.session import SessionContext, scoped_session
from jbrain.devices.repo import SqlDeviceRepo, count_unroled_reporting_devices
from jbrain.doortalk.engine import DoorTalks
from jbrain.doortalk.store import DoorTalkRepo
from jbrain.drill.runner import DrillRunner, web_searcher
from jbrain.drill.store import SqlDrillRuns
from jbrain.embed import TeiEmbedClient
from jbrain.food import refs as food_refs
from jbrain.geocode import NominatimReverseClient, NominatimSearchClient
from jbrain.gmail import GmailClientProvider
from jbrain.gmail.triage import TRIAGE_INBOX_SPEC
from jbrain.growbot.body import SqlBodyRepo
from jbrain.growbot.bodytests import SqlBodyTests
from jbrain.growbot.calls import SqlCallLog
from jbrain.growbot.dream_art import DreamArt
from jbrain.growbot.journal import SqlJournal
from jbrain.growbot.personas import SqlPersonaRepo
from jbrain.growbot.policies import SqlPolicyRepo
from jbrain.growbot.repo import SqlGrowbotRepo
from jbrain.growbot.upstream import MAX_COMPARE_BYTES as GROWBOT_COMPARE_MAX_BYTES
from jbrain.growbot.upstream import NOTIFY_KIND as GROWBOT_UPSTREAM_NOTIFY_KIND
from jbrain.growbot.upstream import UpstreamWatch, read_pin, run_upstream_loop
from jbrain.growbot.upstream_site import FILE_DEADLINE_S as GROWBOT_SITE_FILE_DEADLINE_S
from jbrain.growbot.upstream_site import MAX_FILE_BYTES as GROWBOT_SITE_MAX_BYTES
from jbrain.growbot.upstream_site import SITE_BASE as GROWBOT_SITE_BASE
from jbrain.growbot.upstream_site import SiteUnreadable, read_site_pin
from jbrain.growbot.voices import SqlVoices
from jbrain.host_settings import kernel_has_eviction_fixes
from jbrain.htmlrender import HtmlRenderClient
from jbrain.image_gen import catalog as image_catalog
from jbrain.image_gen.comfyui import ComfyUiImageGen
from jbrain.image_gen.comfyui_restart import SupervisorComfyUi
from jbrain.image_gen.gateway import ComfyUiGatewayClient
from jbrain.image_gen.gufo_music import GufoMusicGen, GufoMusicMemory, GufoMusicMemoryError
from jbrain.image_gen.llm_lend import lent_here
from jbrain.image_gen.render import (
    BesideGufoWindow,
    ImageRenderService,
    gufo_ledger_room,
    gufo_render_pause,
)
from jbrain.intake.repo import SqlIntakeRepo
from jbrain.intake.sweep import intake_reaper_loop
from jbrain.jcontrol.sidecar import JControlSidecar
from jbrain.jlaunch import JlaunchClient
from jbrain.jpanel.notice_service import NoticeService
from jbrain.jpanel.sweep import jpanel_retention_loop
from jbrain.jpet.broadcast import PetBroadcaster
from jbrain.jpet.repo import SqlJpetRepo
from jbrain.jpet.scheduler import run_jpet_loop
from jbrain.jstream.link import JStreamLink, sidecar_discover
from jbrain.lanwatch import sidecar as lanwatch_sidecar
from jbrain.lanwatch import watch as lan_watch
from jbrain.lanwatch.devices import SqlLanDevices
from jbrain.lanwatch.events import LanEvents
from jbrain.lanwatch.sidecar import LanwatchSidecar
from jbrain.lists.repo import SqlListsRepo
from jbrain.live_hub import LiveHub
from jbrain.llm import build_router, dictation_hold, drain, engine_switch, gpu_guard
from jbrain.llm import engine as engine_mod
from jbrain.llm.engine_effort import EngineEffortCache
from jbrain.llm.ledger import ReservationLedger
from jbrain.llm.local_gateway import LocalGatewayClient
from jbrain.llm.prefill_meter import PrefillMeter
from jbrain.llm.residency import (
    ResidencyCoordinator,
    ResidencyWiring,
    pg_box_lock,
    pg_box_try_lock,
)
from jbrain.llm.slot_roles import SlotRole
from jbrain.llm.warm_keeper import WarmKeeper
from jbrain.locations import SqlLocationRepo
from jbrain.locations.appsource import SqlAppSource
from jbrain.locations.pairing import SqlPairingRepo
from jbrain.locations.ratelimit import TokenBucket
from jbrain.locations.turnposition import OwnerTurnPosition
from jbrain.mapplaces import SqlMapPlaces
from jbrain.mapplaces.loader import PlaceLoader
from jbrain.media import ffmpeg_available
from jbrain.medical import refs as medical_refs
from jbrain.minecraft import textures as mc_textures
from jbrain.minecraft.botbrain import BotBrain, bot_executor, build_bot_handlers
from jbrain.minecraft.changelog import Changelog as MinecraftChangelog
from jbrain.minecraft.door import DaveDoor, run_dave_door
from jbrain.minecraft.sessions import SessionDrain, run_session_drain
from jbrain.minecraft.timelapse import NAMESPACE as TIMELAPSE_NAMESPACE
from jbrain.minecraft.timelapse import Media
from jbrain.minecraft.travel import TrackDrain, run_track_drain
from jbrain.models.images import GeneratedImageRepo
from jbrain.models.music import GeneratedMusic, GeneratedMusicRepo
from jbrain.models.telemetry import DeployHistoryRepo
from jbrain.models.video import GeneratedVideoRepo, VideoAssetsRepo, VideoDraftRepo
from jbrain.music.lyric_checker import LyricChecker
from jbrain.music.stems import StemsClient
from jbrain.nearbyplaces import OverpassClient
from jbrain.notes.repo import SqlNotesRepo
from jbrain.notify import Notification, NotifyBus, notify_owner
from jbrain.notify.outbox import SqlOwnerOutbox, prune_loop
from jbrain.notify.replies import ReplyNotifier
from jbrain.owner_tunnel.devices import SqlOwnerDeviceRepo
from jbrain.owner_tunnel.enrollment import EnrollmentWindow
from jbrain.owner_tunnel.guard import OwnerDeviceGuard
from jbrain.owner_tunnel.pairing_tv import PairingTv
from jbrain.phone_trail import PhoneTrail
from jbrain.pysandbox import PySandboxClient
from jbrain.queue import SYSTEM_CTX, PgJobQueue
from jbrain.rpg.campaign import Campaigns, SettingLibrary
from jbrain.rpg.intake import SqlIntakes
from jbrain.rpg.pictures import ART_NAMESPACE, ScenePainter
from jbrain.rpg.pictures import NAMESPACE as PICTURE_NAMESPACE
from jbrain.rpg.portrait import NAMESPACE as PORTRAIT_NAMESPACE
from jbrain.rpg.runner import RpgRunner
from jbrain.rpg.seat_links import SqlSeatLinks
from jbrain.rpg.store import SqlRpg
from jbrain.rpg.traveller.books import SqlBooks
from jbrain.rpg.traveller.pack import RulesLibrary
from jbrain.rpg.voice_maker import VoiceMaker as RpgVoiceMaker
from jbrain.sdr.aprslog import AprsLog, run_aprs_backfill_loop, run_aprs_log_loop
from jbrain.sdr.gate import CommandGate, heard_from_row
from jbrain.sdr.resolve import for_purpose
from jbrain.sdr.roles import Choice
from jbrain.search.repo import SqlSearchRepo
from jbrain.search.service import SearchService
from jbrain.settings_store import (
    JERV_DESKTOP_SID_KEY,
    CoderSettings,
    SqlSettingsStore,
)
from jbrain.storage import (
    DERIVED_DIR,
    FsBackupShelf,
    FsBlobStore,
    FsDerivedStore,
    FsInternalSecrets,
    InternalSecrets,
)
from jbrain.stream import resolve_stream, ytdlp_available
from jbrain.tasks.attachments import ArtifactCopier, RunFiles, TaskAttachmentRepo
from jbrain.tasks.repo import TaskGroupRepo, TaskRepo, TaskRunRepo
from jbrain.tasks.runner import LoopTurnExecutor, TaskRunner
from jbrain.tasks.scheduler import _owner_principal_id, run_tasks_loop
from jbrain.tasks.scheduler import waker as tasks_waker
from jbrain.theme_backgrounds import NIGHTLY_SPEC as THEME_BACKGROUNDS_SPEC
from jbrain.theme_backgrounds import BackgroundPainter, SqlPictureRows
from jbrain.theme_store import ThemeStore
from jbrain.tile_trackers.listener import BoxListener, RadioHold, run_tile_listener_loop
from jbrain.tile_trackers.phone_ring import RingChallenges
from jbrain.tile_trackers.places import TilePlaces, home_spot
from jbrain.tile_trackers.ring import TileRinger
from jbrain.tile_trackers.sightings import SqlSightings
from jbrain.tiles import (
    CACHE_DIR_NAME,
    FsMapCache,
    HttpMapFetcher,
    MapService,
    retire_old_tile_sets,
)
from jbrain.toolreview.announce import run_announce_loop
from jbrain.toolreview.nightly import REPORT_SPEC as TOOL_REVIEW_REPORT_SPEC
from jbrain.toolreview.nightly import REVIEW_SPEC as TOOL_REVIEW_SPEC
from jbrain.toolreview.repo import ToolReviewRepo
from jbrain.transcribe import STT_MODEL, SttClient
from jbrain.usage import SqlUsageRecorder
from jbrain.video.render import VideoRenderService
from jbrain.videorender import VideoRenderClient
from jbrain.vision import RapidOcrClient
from jbrain.vision.rapidocr import depth_map
from jbrain.vitals_ring import VitalsRing, sample_loop
from jbrain.web import (
    BraveConfig,
    BraveSearch,
    BraveUsage,
    CourtListenerClient,
    DomainSkipRepo,
    FaviconFetcher,
    FederalRegisterClient,
    FeedClient,
    GrokipediaClient,
    HurricaneClient,
    MoltbookClient,
    NhcGisClient,
    NhcSurgeClient,
    NppesClient,
    NwsClient,
    SearxngClient,
    TavilySearch,
    WeatherClient,
    WeatherHistoryClient,
    WebFetcher,
    WebFetchError,
    WikidataClient,
)
from jbrain.web.github import GitHubReader
from jbrain.web.mcp_client import McpHttpClient
from jbrain.web.portals import FlDfsResolver, FlSunbizResolver
from jbrain.web.reddit import RedditReader
from jbrain.web.tavily_health import NOTIFY_KIND as TAVILY_NOTIFY_KIND
from jbrain.web.tavily_health import TavilyHealth
from jbrain.web.tavily_usage import TavilyUsage
from jbrain.web.x_card import XCardFetcher
from jbrain.web.youtube import youtube_page
from jbrain.web.youtube_card import YouTubeCardFetcher
from jbrain.wiki.actions import WIKI_SPECS
from jbrain.wiki.lint import WIKI_LINT_SPEC
from jbrain.wiki.readstore import WikiReadStore
from jbrain.wiki.talkstore import WikiTalkStore
from jbrain.workflow.automations import AutomationsReader
from jbrain.workflow.registry import ACTION_SPECS
from jbrain.workflow.registry import build_registry as build_action_registry
from jbrain.workflow.scheduler import (
    GEOFENCE_SWEEP_ACTION,
    PURGE_ACTION,
    RECONCILE_PENDING_INTEGRATION_ACTION,
    RECONCILE_PENDING_NOTES_ACTION,
    RECONCILE_UNEMBEDDED_NOTES_ACTION,
)

structlog.configure(
    processors=[structlog.processors.TimeStamper(fmt="iso"), structlog.processors.JSONRenderer()]
)
hide_secret_params()

#: How long shutdown waits for an in-flight SDR recording to finalize. Bounded, because
#: an Ops → Update must not hang on a wedged sidecar — but long enough for the blob
#: rename and the row write, because a recording interrupted by a deploy is still a
#: recording (docs/plans/SDR_RECORDING_PLAN.md §2). A module constant so the finalize is
#: testable without a ten-second test.
SDR_FINALIZE_TIMEOUT_S = 10.0

# The action specs the API's registry carries: the shipped six plus every in-code
# action the worker can dispatch that the Ops surface must resolve — the purge sweep,
# the three reconcilers, the geofence sweep, the Phase-6 hygiene sweeps, the wiki
# builder, and the archivist's inbox triage. An action with a seeded manual trigger
# MUST be here, or `fire_trigger` -> `registry.get` raises and "Run now" fails; the
# Catalog/Automations surface renders this set. (Dispatch-only actions with no Ops
# trigger — transcribe/video — live only in the worker's registry.) A module constant
# so the seeded-trigger lockstep is unit-testable (test_main_registry).
API_ACTION_SPECS = (
    *ACTION_SPECS,
    PURGE_ACTION,
    RECONCILE_PENDING_NOTES_ACTION,
    RECONCILE_PENDING_INTEGRATION_ACTION,
    RECONCILE_UNEMBEDDED_NOTES_ACTION,
    GEOFENCE_SWEEP_ACTION,
    ENTITY_HYGIENE_SPEC,
    REEMBED_SPEC,
    TAG_CONSOLIDATE_SPEC,
    *WIKI_SPECS,
    WIKI_LINT_SPEC,
    TRIAGE_INBOX_SPEC,
    GRAPH_REBUILD_SPEC,
    # Event-bound, never Ops-fireable — but the Automations surface resolves every
    # seeded pipeline's steps through THIS registry, and an action it does not carry
    # renders as "not in the action registry" beside the integrate trigger it now
    # runs next to.
    NOTE_CONVERSE_SPEC,
    TOOL_REVIEW_SPEC,
    TOOL_REVIEW_REPORT_SPEC,
    THEME_BACKGROUNDS_SPEC,
)


def _prefix_lost_notifier(app: FastAPI) -> Callable[[str], None]:
    """Bridge residency → WarmKeeper without an import cycle or a construction-order
    constraint: residency reports a served name whose primed KV it just dropped, and the
    keeper forgets its memo so the next tick re-primes on the eager cadence."""

    def notify(served_model: str) -> None:
        keeper = getattr(app.state, "warm_keeper", None)
        if keeper is not None:
            keeper.note_prefix_lost(served_model)

    return notify


def _start_coder_tasks(
    app: FastAPI, settings: Settings, ledger: ReservationLedger
) -> list[asyncio.Task[None]]:
    """The Coder background work that lives in the api (CODER_SESSIONS_PLAN §3 Bookkeeping):
    the 60 s public-address lookup that keeps coder-egress's ACL current, and the sweep (ledger
    orphans and sessions) at start and every 10 minutes. Off on a box with no supervisor or
    local models, where no sandbox can run; the address then stays unknown and `coder_deps`
    unset, which refuses every smoke and session."""
    repo = SandboxRepo(app.state.session_maker)
    # The model route's fallback from the smoke's in-memory tokens to sessions' hashes.
    app.state.coder_token_lookup = repo.by_token
    if not settings.supervisor_token or not settings.local_llm_enabled:
        return []
    client = app.state.supervisor_client
    token = settings.supervisor_token
    registry: CoderRegistry = app.state.coder_registry
    store: SqlSettingsStore = app.state.settings_store
    active = getattr(app.state, "active_engine", None)

    async def push(ips: list[str], open_: bool) -> None:
        await coder_sup.egress_acl(client, token, public_ips=ips, open_=open_)

    async def limits() -> CoderSettings:
        return await store.coder_settings(SYSTEM_CTX)

    async def engine() -> engine_mod.Engine:
        return await active.get() if active is not None else engine_mod.DEFAULT_ENGINE

    async def code_hosts() -> tuple[str, ...]:
        return await store.coder_code_hosts(SYSTEM_CTX)

    address = PublicAddress(push)
    app.state.coder_public_address = address
    deps = CoderDeps(
        repo=repo,
        registry=registry,
        residency=getattr(app.state, "residency", None),
        ledger=ledger,
        supervisor=client,
        token=token,
        relay_key=RelayKey(FsInternalSecrets(settings.coder_secrets_dir)),
        limits=limits,
        engine=engine,
        public_address=address,
        code_hosts=code_hosts,
    )
    app.state.coder_deps = deps
    runner = CoderRunner(
        deps,
        runlog=app.state.agent_runlog,
        transcript=app.state.agent_transcript,
        live_turns=app.state.live_turns,
        run_bus=app.state.run_bus,
    )
    app.state.coder_runner = runner
    # The MCP tools' own SearXNG client (no hosted tier) and fetcher (coder-egress only).
    app.state.coder_web = coder_mcp_route.CoderWeb(
        web_tools.search_client(settings.searxng_url), web_tools.CoderFetcher()
    )

    async def sweep() -> None:
        await sweep_sessions(deps)
        await runner.sweep()

    return [
        # Until boot has found the live turns, their completions are held `reattach`.
        asyncio.create_task(runner.boot()),
        asyncio.create_task(runner.watch_updates(lambda: coder_sup.update_running(client, token))),
        asyncio.create_task(address.run()),
        asyncio.create_task(
            run_sweeps(
                ledger,
                lambda: coder_sup.list_coder(client, token),
                registry,
                sessions=sweep,
            )
        ),
    ]


def _mint_internal_secrets(store: InternalSecrets) -> None:
    """Best-effort: an api that cannot write the volume still serves the owner; its
    /internal routes then refuse every caller until the tokens exist (fail closed)."""
    for caller in internal_auth.CALLERS:
        try:
            store.ensure(caller)
        except OSError as exc:
            structlog.get_logger().error(
                "internal_secrets.mint_failed", caller=caller, error=repr(exc)
            )


def _mint_enroll_secret(store: InternalSecrets) -> None:
    """Best-effort, like the others: without it the enrollment screen refuses the wall."""
    try:
        store.ensure(internal_auth.WALL_ENROLL)
    except OSError as exc:
        structlog.get_logger().error("enroll_secrets.mint_failed", error=repr(exc))


GROWBOT_UPSTREAM_KEY = "growbot_upstream"


def _growbot_compare_fetch(fetcher: WebFetcher) -> Callable[[str], Awaitable[bytes]]:
    async def fetch(url: str) -> bytes:
        _, body = await fetcher.fetch_bytes(url, max_bytes=GROWBOT_COMPARE_MAX_BYTES)
        return body

    return fetch


def _growbot_site_fetch(fetcher: WebFetcher) -> Callable[[str], Awaitable[bytes | None]]:
    """growbot.dev's raw bytes for the U5 read, None for a file it doesn't serve (404). Never
    `fetch`, whose reader fallback is a cloud service. A redirect off growbot.dev, or a body
    cut by the cap, is unreadable rather than hashed as the site's file."""

    async def fetch(url: str) -> bytes | None:
        try:
            async with asyncio.timeout(GROWBOT_SITE_FILE_DEADLINE_S):
                got = await fetcher.fetch_file(
                    url, max_bytes=GROWBOT_SITE_MAX_BYTES, page_bytes=GROWBOT_SITE_MAX_BYTES
                )
        except WebFetchError as exc:
            if exc.status == 404:
                return None
            raise
        if not got.final_url.startswith(f"{GROWBOT_SITE_BASE}/"):
            raise SiteUnreadable("growbot.dev sent the box somewhere else")
        if got.truncated:
            raise SiteUnreadable("a growbot.dev file is far bigger than the app's")
        return got.body

    return fetch


def _notify_heard(bus: NotifyBus | None, note: Notification) -> bool:
    """Notify the owner and say whether any device was connected to hear it."""
    notify_owner(bus, note)
    return bus is not None and bus.subscriber_count > 0


def _yield_follow(app: FastAPI, camera_id: str) -> None:
    follow = getattr(app.state, "camera_follow", None)
    if follow is not None:
        follow.yield_now(camera_id)


def _mint_growbot_secret(store: InternalSecrets) -> None:
    """Best-effort, like the others: without it the GrowBot sidecar is refused."""
    try:
        store.ensure(internal_auth.GROWBOT)
    except OSError as exc:
        structlog.get_logger().error("growbot_secrets.mint_failed", error=repr(exc))


def _mint_jcontrol_secret(store: InternalSecrets) -> None:
    """Best-effort, like the others: without it the jcontrol sidecar refuses the api."""
    try:
        store.ensure(internal_auth.JCONTROL)
    except OSError as exc:
        structlog.get_logger().error("jcontrol_secrets.mint_failed", error=repr(exc))


def _mint_lanwatch_secret(store: InternalSecrets) -> None:
    """Best-effort, like the others: without it the lanwatch sidecar refuses the api."""
    try:
        store.ensure(internal_auth.LANWATCH)
    except OSError as exc:
        structlog.get_logger().error("lanwatch_secrets.mint_failed", error=repr(exc))


def _mint_camaudio_secret(store: InternalSecrets) -> None:
    """Best-effort, like the others: without it go2rtc's API and the clip route refuse."""
    try:
        store.ensure(internal_auth.CAMAUDIO)
    except OSError as exc:
        structlog.get_logger().error("camaudio_secrets.mint_failed", error=repr(exc))


async def _warn_unroled_panels(maker: async_sessionmaker[AsyncSession]) -> None:
    """Log the live device keys with no `device_role` that have reported as panels.

    Panel routes now refuse a role-less key (a phone's), so such a unit would 401 — this puts
    the count in the debug logs, where the owner's console can see it, instead of leaving a
    dark wall to explain itself. Detached and best-effort: it never delays or fails boot."""
    try:
        count = await count_unroled_reporting_devices(maker, SYSTEM_CTX)
    except Exception:  # noqa: BLE001 - a diagnostic must never crash boot
        structlog.get_logger().info("panel_auth.unroled_check_failed", exc_info=True)
        return
    if count:
        structlog.get_logger().warning(
            "panel_auth.unroled_panels",
            count=count,
            hint="a device key with no device_role is a phone; re-flash the panel to give it one",
        )


async def _card_public_base(app: FastAPI, settings: Settings) -> str:
    """The origin a card stack's page link names in the chat, as JShare's own list would."""
    base = await public_base.resolve(getattr(app.state, "settings_store", None), settings)
    if base:
        return base
    return f"https://{settings.public_domain}" if settings.public_domain else ""


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = create_async_engine(settings.database_url)
        maker = async_sessionmaker(engine, expire_on_commit=False)
        app.state.engine = engine
        app.state.session_maker = maker
        # Mint the /internal callers' tokens before anything can call in; the wall and
        # mosquitto read them from the shared volume (api/internal_auth.py).
        _mint_internal_secrets(app.state.internal_secrets)
        _mint_enroll_secret(app.state.enroll_secrets)
        _mint_growbot_secret(app.state.growbot_secrets)
        _mint_jcontrol_secret(app.state.jcontrol_secrets)
        _mint_lanwatch_secret(app.state.lanwatch_secrets)
        _mint_camaudio_secret(app.state.camaudio_secrets)
        # The box's narration of its own GPU work (model loads, evictions, renders), which
        # the vitals surface reads back so a pinned trace with an empty roster explains
        # itself. Wired per PROCESS, not per request: the writers sit inside the gateway
        # client, which has no session of its own. See jbrain.box_events.
        box_events.configure(maker, source="api")
        # Every model call this process makes, for the same surface (jbrain.model_calls).
        model_calls.configure(maker, source="api")
        # A running call's token count, from its slot (never characters over four). A test app
        # built without the gateway runs with no reader: its calls count nothing live.
        gateway = getattr(app.state, "local_gateway", None)
        model_calls.configure_slots(gateway.slots_now if gateway is not None else None)
        await model_calls.settle_orphans()
        # A food-table download dies with the process that ran it (jbrain.food.refs).
        with suppress(Exception):
            await food_refs.mark_interrupted(maker, SYSTEM_CTX)
        with suppress(Exception):
            await medical_refs.mark_interrupted(maker, SYSTEM_CTX)
        # Every call to an outside service, so "how often do we use X" has an answer that
        # outlives the container log (jbrain.external_calls).
        external_calls.configure(maker, source="api")
        # When this process came up — the debug /version route pairs it with the
        # image's baked build_time so an operator can tell a freshly-published build
        # from one still running behind an un-recreated container.
        app.state.started_at = dt.datetime.now(dt.UTC)
        # Record the running build in deploy_history so any timestamped record can later
        # be tied to the version that was live when it was produced. Only for a STAMPED
        # image (a real deploy carries a git_sha) — a dev/un-stamped build is skipped, so
        # this never touches the DB in tests — and strictly best-effort: a telemetry write
        # must never block or fail app startup. record_if_changed dedupes a plain restart.
        if settings.git_sha != "unknown":
            try:
                async with scoped_session(maker, SYSTEM_CTX) as session:
                    await DeployHistoryRepo().record_if_changed(
                        session,
                        git_sha=settings.git_sha,
                        git_describe=settings.git_describe,
                        build_time=settings.build_time,
                    )
            except Exception:  # noqa: BLE001 - telemetry must never crash boot
                structlog.get_logger().warning("deploy_history.record_failed", exc_info=True)
        # In-flight chat turns, detached from their SSE response so a backgrounded PWA
        # can't kill them; keyed by run_id for the Stop endpoint and shutdown cleanup.
        app.state.live_turns = {}
        # Each live turn's start and end, for an open PWA chat that did not start it (the desk
        # panel's spoken turn): GET /api/chat/events (agent.run_bus).
        app.state.run_bus = RunBus()
        # Model text written outside this process's open streams, LISTENed for (live_hub): a
        # meal estimate, a card scan, a worker turn and a model call's newest words.
        app.state.live_hub = LiveHub(engine)
        # The turns with no live handle here (a note's pass, a task, a helper), mirrored off
        # the hub so their chat and Box vitals follow them as a chat turn (agent/turn_feed).
        app.state.remote_turns = RemoteTurns(app.state.run_bus)
        app.state.live_hub.tap(TURN_PREFIX, app.state.remote_turns.hear)
        app.state.remote_turns.start()
        app.state.live_hub.start()
        # "A turn is starting for this session" markers (session_id → monotonic ts), set by
        # /chat before it registers in live_turns, read by the plan-continuation sweep so it
        # yields to an owner turn mid-startup (JERV_PLANNING_TOOL_PLAN.md).
        app.state.turn_starting = {}
        # Runs an approval to search past chats has just started, by run id, until they are live.
        app.state.chat_search_starting = {}
        # "A foreground client is watching this session's plan" markers (session_id → monotonic
        # ts), set by the live-run poll endpoint, read by the plan-continuation sweep so a step
        # fired while the owner is present runs SUPERVISED — the lifted per-turn budget.
        app.state.plan_presence = {}
        app.state.auth_repo = SqlAuthRepo(maker)
        app.state.owner_device_repo = SqlOwnerDeviceRepo(maker)
        app.state.growbot_repo = SqlGrowbotRepo(maker)
        app.state.growbot_body = SqlBodyRepo(maker)
        app.state.growbot_policies = SqlPolicyRepo(maker)
        app.state.growbot_calls = SqlCallLog(maker)
        app.state.growbot_journal = SqlJournal(maker)
        app.state.growbot_bodytests = SqlBodyTests(maker)
        app.state.growbot_voices = SqlVoices(maker)
        app.state.growbot_personas = SqlPersonaRepo(
            maker, FsBlobStore(settings.blob_dir).namespace("growbot-memories")
        )
        app.state.intake_repo = SqlIntakeRepo(maker)
        app.state.device_repo = SqlDeviceRepo(maker)
        app.state.location_repo = SqlLocationRepo(maker)
        app.state.map_places = SqlMapPlaces(maker)
        app.state.map_places_loader = PlaceLoader(app.state.map_places)
        app.state.location_app_source = SqlAppSource(maker)
        # Where the owner is for the turns jerv starts itself (reminders, tasks, plan steps).
        turn_position = OwnerTurnPosition(
            app.state.location_repo, app.state.device_repo, app.state.location_app_source
        )
        app.state.pairing_repo = SqlPairingRepo(maker)
        # Self-hosted owner notifications: the native app streams these over SSE and posts
        # them locally (task-ready, ...). Each is stored first, so a phone that was out of
        # reach catches up when it reconnects (OWNER_NOTIFICATIONS_PLAN.md N1).
        app.state.notify_outbox = SqlOwnerOutbox(maker, lambda: owner_principal_id(maker))
        app.state.notify_bus = NotifyBus(store=app.state.notify_outbox)
        # Anti-brute-force on the unauthenticated redeem endpoint: ~10 attempts
        # burst per source IP, refilling 1 every 10s.
        app.state.pairing_rate_limiter = TokenBucket(capacity=10, refill_per_sec=0.1)
        # The proxy's and tunnel connector's addresses, kept resolved off the request path:
        # every limiter keys on the client `client_ip` reads through them (api/client_ip.py).
        client_ip_task = asyncio.create_task(client_ip_api.refresh_forever())
        unroled_task = asyncio.create_task(_warn_unroled_panels(maker))
        # Server-side basemap proxy/cache: the maps load their style, tiles, fonts and
        # sprite only from this box (api/tiles.py); the upstream is fetched once and
        # cached. Empty upstream disables the map (it falls back to the schematic).
        tile_root = Path(settings.tile_cache_dir)
        retired = await asyncio.to_thread(retire_old_tile_sets, tile_root)
        if retired:
            structlog.get_logger().info("tiles.retired_old_sets", removed=retired)
        app.state.map_service = MapService(
            FsMapCache(tile_root / CACHE_DIR_NAME),
            HttpMapFetcher(settings.tile_user_agent),
            upstream=settings.map_upstream_url,
            styles={"dark": settings.map_style_dark, "light": settings.map_style_light},
        )
        # Per-device ingest cap: 60 fixes/min sustained, burst 120 so a batched
        # offline backfill (up to MAX_BATCH=100 fixes in one POST) is accepted at
        # once. A flooding device still 429s and backs off; one token per fix.
        app.state.location_rate_limiter = TokenBucket(capacity=120, refill_per_sec=1.0)
        # Rings from the phone, counted at each found Tile: a ceiling, not a pace.
        app.state.phone_ring_limiter = TokenBucket(capacity=20, refill_per_sec=60 / 3600)
        app.state.tile_ring_challenges = RingChallenges()
        # The phone sends its trail in a few batches each time the box answers it; a phone whose
        # line keeps dropping may connect every minute, and still fits.
        app.state.phone_trail = PhoneTrail(maker=maker, ctx=SYSTEM_CTX)
        # Kept through a box update (jbrain.phone_trail).
        try:
            await asyncio.wait_for(app.state.phone_trail.load(), timeout=5.0)
        except Exception as exc:  # noqa: BLE001 - an empty trail is better than no api
            structlog.get_logger().warning("phone_trail.load_failed", error=repr(exc))
        phone_trail.configure(app.state.phone_trail)
        app.state.phone_trail_limiter = TokenBucket(capacity=30, refill_per_sec=0.1)
        app.state.notes_repo = SqlNotesRepo(maker)
        app.state.lists_repo = SqlListsRepo(maker)
        app.state.appointments_repo = SqlAppointmentsRepo(maker)
        app.state.blob_store = FsBlobStore(settings.blob_dir)
        food_refs.clear_spool(app.state.blob_store)
        medical_refs.clear_spool(app.state.blob_store)
        # Small versions of photos (api/small_versions.py), beside the blobs they come from,
        # where `FsBlobStore.delete` removes them with their blob.
        app.state.derived_store = FsDerivedStore(Path(settings.blob_dir) / DERIVED_DIR)
        app.state.generated_image_repo = GeneratedImageRepo()
        # The agents' reader: blind to the retired NSFW klein's renders, so no tool can show,
        # edit or compose one, whatever id it is handed.
        app.state.agent_image_repo = GeneratedImageRepo(
            hidden_models=image_catalog.RETIRED_HIDDEN_IDS
        )
        app.state.generated_music_repo = GeneratedMusicRepo()
        app.state.backup_shelf = FsBackupShelf(settings.backups_dir)
        app.state.job_queue = PgJobQueue(maker)
        # Deferred media-analysis results (DEFERRED_TOOL_CALLS_PLAN.md P2): the store the
        # analyze_stream deferral writes to and the task_status card polls / cancels.
        app.state.media_results = MediaResults(maker)
        # The action registry the emergency-trigger control resolves a sweep's
        # pipeline through (workflow/scheduler.fire_trigger) and the Automations
        # surface renders the Catalog from. Composed from API_ACTION_SPECS (module
        # scope, so the seeded-trigger lockstep is unit-tested) — every action with a
        # seeded manual trigger must be in it, or "Run now" raises ActionRegistryError.
        action_registry = build_action_registry(API_ACTION_SPECS)
        app.state.action_registry = action_registry
        app.state.search_service = SearchService(
            SqlSearchRepo(maker), TeiEmbedClient(settings.embed_url)
        )
        app.state.analysis_repo = SqlAnalysisRepo(maker)
        app.state.wiki_read_store = WikiReadStore(maker)
        app.state.wiki_talk_store = WikiTalkStore(maker)
        # Shared embedder for read-side embedding lookups (the review predicate
        # picker's on-demand suggestions).
        app.state.embed_client = TeiEmbedClient(settings.embed_url)
        settings_store = SqlSettingsStore(maker)
        app.state.settings_store = settings_store

        async def _owner_speak(words: str) -> bytes:
            # A camera's speaker and door talk, in the owner's read-aloud voice (a cloned one
            # included), resolved per line so a change in Settings is heard at once.
            owner_id = await owner_principal_id(maker)
            voice = (
                await panel_agent.owner_voice(
                    settings_store, SessionContext(principal_id=owner_id, principal_kind="owner")
                )
                if owner_id is not None
                else None
            )
            return await tts_speak(settings.brain_tts_url, voice, words)

        async def _tile_names(ctx: SessionContext) -> dict[str, str]:
            return {t["tile_uuid"]: t["name"] for t in await settings_store.tile_trackers(ctx)}

        app.state.tile_sightings = SqlSightings(maker, places=TilePlaces(maker, _tile_names))
        # The LAN cameras' saved views and activity log (LAN_CAMERAS_PLAN.md W3a), shared by
        # jerv's camera tools and the PWA's /api/cameras routes.
        app.state.camera_views = CameraViewRepo(maker)
        app.state.camera_activity = CameraActivityRepo(maker)
        # Motion detection's settings, zones and events (W3b), for the /api/cameras motion
        # routes, the camera's webhook and the pipeline below.
        app.state.camera_motion_settings = MotionSettingsRepo(maker)
        app.state.camera_zones = ZoneRepo(maker)
        app.state.camera_motion_events = MotionEventRepo(maker)
        # Package drop-offs at a camera's door (W3g).
        app.state.camera_packages = PackageRepo(maker)
        app.state.camera_detector = ObjectDetectClient(settings.rapidocr_url)
        # The cameras' microphones and speakers (DOOR_TALK_PLAN.md A1), through the camaudio
        # sidecar; the grants say which chat holds each one.
        app.state.camera_talk_grants = TalkGrants()
        # Which cameras each chat may use without asking (DOOR_TALK_PLAN.md A1b).
        app.state.camera_chat_switches = ChatCameras()

        def _camaudio_token() -> str:
            raw = app.state.camaudio_secrets.read(internal_auth.CAMAUDIO)
            return raw.decode() if raw else ""

        app.state.camera_audio = (
            CameraAudio(
                Go2rtcApi(settings.camaudio_url, token=_camaudio_token),
                ClipShelf(),
                clip_base=settings.camaudio_clip_base,
                rtsp_base=settings.camaudio_rtsp,
                token=_camaudio_token,
            )
            if settings.camaudio_url
            else None
        )
        app.state.sound_tagger = (
            SoundTagger(settings.brain_tts_url) if settings.brain_tts_url else None
        )
        app.state.voiceprints = (
            VoiceprintClient(settings.brain_tts_url) if settings.brain_tts_url else None
        )
        app.state.camera_stt = (
            SttClient(settings.stt_url, timeout=120.0) if settings.stt_url else None
        )
        # Clear jmolt's stranded night hold at startup: a crash mid-night could otherwise leave
        # the box reserved forever (the worker paused). Boot is safe: no night is in flight yet.
        with suppress(Exception):
            await settings_store.set_night_hold_names(SYSTEM_CTX, [])
        # And a render's: one in flight died with the process, so its language model must load.
        with suppress(Exception):
            await settings_store.set_render_hold(SYSTEM_CTX, None)
        # Budget and WATCH every load against the iGPU's device pool (GTT), not just system
        # RAM. The two are accounted separately on an APU, and counting only system RAM let
        # loads whose real device cost far exceeded their catalog estimate freeze this host —
        # three times, once with ~105 GiB of system RAM free. The supervisor already reads
        # these counters for the Ops screen; this points the load decision at them.
        # LATE-BOUND, like on_prefix_lost below: the supervisor client is created further down
        # this same startup, so the lambda resolves it at call time and degrades to an
        # unmeasurable pool (unguarded loads, today's behavior) if it never appears.
        gpu_probe = gpu_guard.SupervisorGpuMemProbe(
            lambda: getattr(app.state, "supervisor_client", None), settings.supervisor_token
        )
        # Admin client for the local-model gateway (runtime loaded-state + unload).
        # Best-effort; the settings screen tolerates it being unreachable.
        # The probe goes on the GATEWAY, not just the residency coordinator: `load()` is the
        # one chokepoint every caller passes through, so a guard there is one no caller can
        # skip — which is precisely how the three freezes got past the coordinator's guard.
        # The window/slot loaders make the guard reserve for the window llama-swap will REALLY
        # serve (the operator's `-c` override), not the catalog default — KV is linear in it.
        # The reservation ledger (docs/plans/LOCAL_MODEL_LEDGER_PLAN.md), AUTHORITATIVE: it
        # charges every real load this process runs and refuses ones that don't fit. One
        # instance, handed to BOTH the gateway (which charges through it) and the residency
        # coordinator below (which plans evictions with its arithmetic) — two readers of one
        # set of rows, never two budgets.
        api_reservations = ReservationLedger(
            maker, source="api", device_probe=gpu_probe, shadow=False
        )
        # The Coder smoke reserves its sandbox's memory here, and its sweep releases orphans.
        app.state.reservation_ledger = api_reservations
        app.state.local_gateway = LocalGatewayClient(
            settings.local_llm_url,
            gpu_probe=gpu_probe,
            reservations=api_reservations,
            windows_loader=lambda: settings_store.llm_local_context_windows(SYSTEM_CTX),
            slots_loader=lambda: settings_store.llm_local_parallel_slots(SYSTEM_CTX),
            # Re-stamp the gateway config HERE rather than on every settings edit: rewriting
            # it makes llama-swap reload, and its reload kills every running model, not just
            # the edited one. See LocalGatewayClient._config_regen.
            config_regen=lambda: llm_settings_api.regen_gateway_config(settings, settings_store),
            # Lets a finished load drop the page-cache copy of the weights it just read.
            models_dir=settings.local_models_dir,
        )
        # The top bar's prefill trace: whatever the engine is reading this second, from every
        # process and route, read off `/slots` at the bottom of the stack.
        app.state.prefill_meter = PrefillMeter(
            app.state.local_gateway.running_states, app.state.local_gateway.slots_if_ready
        )
        # The box's sole model evictor/restorer: ensure_room frees the fewest models to hold
        # the free-RAM floor before each local load (passed to build_router below as its
        # residency, so every local completion admits through this same instance),
        # free_room does the same for the settings screen's deliberate load, plan_load previews
        # an eviction without touching the box, and schedule_restore puts back whatever a
        # transient displacement (image render, code session) removed at end of turn instead of
        # cold-loading it. Inert with local hosting off.
        #
        # The active on-box engine, one TTL-cached read shared by residency's admission gate
        # and the Coder model route so they agree on which gateway is running,
        # and a live switch (the F2 debug route, the F3 switch) is seen without a restart.
        app.state.active_engine = engine_mod.ActiveEngine(
            lambda: settings_store.llm_local_engine_effective(SYSTEM_CTX)
        )
        # The engine switch's drain (jbrain.llm.drain): closed while a switch swaps engines,
        # read by this process's router and coordinator (the worker reads the same row).
        app.state.admission_gate = drain.AdmissionGate(
            lambda: settings_store.llm_local_admission(SYSTEM_CTX)
        )
        # Background model work waits while the owner dictates (jbrain.llm.dictation_hold);
        # the dictation routes mark it, the worker reads the same row.
        app.state.dictation_hold = dictation_hold.DictationHold(
            lambda: settings_store.dictation_hold(SYSTEM_CTX),
            lambda row: settings_store.set_dictation_hold(SYSTEM_CTX, row),
        )
        # The switch's memory-settle wait and the engine card read device memory through it.
        app.state.gpu_probe = gpu_probe
        app.state.residency = ResidencyCoordinator(
            app.state.local_gateway,
            ResidencyWiring(
                windows_loader=lambda: settings_store.llm_local_context_windows(SYSTEM_CTX),
                slots_loader=lambda: settings_store.llm_local_parallel_slots(SYSTEM_CTX),
                models_dir=settings.local_models_dir,
                enabled=settings.local_llm_enabled,
                free_ram_fraction=settings.local_llm_free_ram_fraction,
                # The live operator override of the floor (Settings → LLM); falls back to the
                # free_ram_fraction config default above when unset. Read per load, so a change
                # applies with no restart. Wired identically in the worker (jbrain.worker).
                fraction_loader=lambda: settings_store.llm_local_free_ram_fraction(SYSTEM_CTX),
                # The operator's keep-resident pins (Settings → LLM). Models pinned here are
                # evicted LAST — the answer to a 4 GB pet model displacing a 59 GB assistant,
                # which no ranking by size could have got right. Read per load, identically
                # wired in the worker.
                keep_loaded_loader=lambda: settings_store.llm_local_keep_loaded(SYSTEM_CTX),
                # The box reservation an owner-approved music render holds: while set,
                # ensure_room refuses every load. Read per load (SYSTEM_CTX), identically wired
                # in the worker.
                hold_loader=lambda: settings_store.load_hold_names(SYSTEM_CTX),
                # The operator's end-of-turn restore switch (Settings → LLM). Read per restore,
                # so flipping it takes effect on the next turn with no restart.
                auto_restore_loader=lambda: settings_store.llm_local_auto_restore(SYSTEM_CTX),
                # Serialize evict+load against the worker process (which runs its own coordinator
                # over the same box) so a deferred worker load can't co-load past the floor here.
                box_lock=pg_box_lock(maker),
                # Restore's lock is the NON-blocking one. It must skip rather than queue: a restore
                # that waits is restoring to a steady state another process is already changing,
                # and while it waits it can hold the per-process load lock against a chat turn.
                box_try_lock=pg_box_try_lock(maker),
                # Tell the WarmKeeper when an eviction or a bare restore-load drops a model's
                # primed prefix. LATE-BOUND on purpose: the keeper is constructed further down
                # this same startup, so the lambda resolves it at call time and degrades to a
                # no-op on a build with no agent wired.
                on_prefix_lost=_prefix_lost_notifier(app),
                # Same probe the gateway guards with, here for the post-load MEASUREMENT: what a
                # load actually cost in device memory, logged beside what the catalog predicted,
                # so those numbers get corrected from data rather than from the next freeze.
                gpu_probe=gpu_probe,
                # The SAME ledger instance the gateway charges through, so the eviction plan
                # and the admission verdict come from one arithmetic (L3).
                ledger=api_reservations,
                # Only the active engine's models are loaded or restored (§4d).
                engine_loader=app.state.active_engine.get,
                admission_gate=app.state.admission_gate.wait_open,
            ),
        )
        # Serializes the code model route's swaps (coder.llm_route): one model loading/serving
        # at a time on the box, so a parallel agent cold-swaps instead of stacking two large
        # models. Bound to this app's event loop. Named for the jcode slot role it serves.
        app.state.jcode_llm_swap_lock = asyncio.Lock()
        # The same for the GrowBot creature's turns (api.growbot_llm), its own lock so a
        # robot's one-line reply never queues behind a long coding turn.
        app.state.growbot_llm_lock = asyncio.Lock()
        # The owner's per-engine reasoning levels, TTL-cached and shared by the router and the
        # Coder model route; the settings routes' writes invalidate it (jbrain.llm.engine_effort).
        app.state.engine_efforts = EngineEffortCache(
            lambda: settings_store.llm_engine_efforts(SYSTEM_CTX)
        )
        # Any API-side LLM call must flow through this router so its tokens
        # land in app.llm_usage like the worker's do. The overrides loader reads
        # the live per-task routing/reasoning settings (SYSTEM_CTX owner session)
        # on each call so the settings screen takes effect without a restart.
        app.state.llm_router = build_router(
            settings,
            recorder=SqlUsageRecorder(maker),
            overrides_loader=lambda: settings_store.llm_task_overrides(SYSTEM_CTX),
            local_windows_loader=lambda: settings_store.llm_local_context_windows(SYSTEM_CTX),
            # The router admits every local load through THIS coordinator — the same
            # instance the settings screen (plan_load/free_room) and the chat endpoint
            # (schedule_restore/note_evicted) drive, so admission and displacement
            # bookkeeping stay coherent.
            residency=app.state.residency,
            # Turns on the prefill diagnostic: on a local turn slow to say anything, this
            # reads `/slots` off the SAME gateway the coordinator drives.
            slots_probe=app.state.local_gateway.slots,
            # The engine remap (plan §4c) and the switch's drain, read through the same
            # instances the coordinator above uses.
            engine_loader=app.state.active_engine.get,
            admission_gate=dictation_hold.gate(
                app.state.admission_gate.wait_open, app.state.dictation_hold
            ),
            # The owner's Flash-Next reasoning levels, TTL-cached; the settings routes'
            # writes invalidate it in this process (jbrain.llm.engine_effort).
            engine_efforts_loader=app.state.engine_efforts.get,
        )
        # The agent: Tier-A memory, the tool registry (validated against the .tool
        # sidecars at startup), the session capability store, and the run log.
        app.state.agent_memory = MemoryService(
            MemoryRepo(maker), TeiEmbedClient(settings.embed_url), settings.embed_model
        )
        app.state.agent_proposals = ProposalRepo(maker)
        # The egress chokepoint: a fixed allowlist of connectors, served only on an
        # approved egress Proposal (invariant #9).
        connector_registry = ConnectorRegistry(
            [
                *medical_connectors(settings.rxnav_url, settings.medlineplus_url),
                *geocode_connectors(settings.external_geocoder_url),
            ]
        )
        app.state.connector_service = ConnectorService(connector_registry, SqlConnectorCache(maker))
        # The jerv chatbot's on-box internet tools — direct, sandboxed web access
        # (no owner data in context; docs/reference/ASSISTANT.md "Agent selection").
        # One best-effort emitter to the on-box wall display, shared by the web tools
        # (content-free markers) and the agent turn (opt-in LLM text streaming, gated on
        # the brain_llm_stream setting in jbrain.api.agent).
        brain_emit = build_event_emitter(settings.brain_events_url)
        app.state.brain_emit = brain_emit
        # A separate emitter for the wall's persistent config flags (read_aloud): boolean
        # display config, not owner text, so it is not gated by the per-turn text switch.
        app.state.brain_flag_emit = build_flag_emitter(settings.brain_events_url)
        # Sibling emitter for numeric/bool read-aloud config (answer_speed/pitch/chorus), so the
        # wall display reflects the owner's chosen voice effects live, without a redeploy.
        app.state.brain_value_emit = build_value_emitter(settings.brain_events_url)
        # The wall base URL (events URL minus /event) — kept for any wall-direct call.
        app.state.brain_base_url = settings.brain_events_url.removesuffix("/event")
        # TTS moved into the `tts-stt` service: the authenticated /api/brain/tts +
        # /api/brain/voices proxy reaches its Kokoro renderer here (so the PWA read-aloud +
        # voice picker never touch an unauthenticated service directly), and the tts_debug
        # flag is pushed to its /event (not the wall's).
        tts_base = settings.brain_tts_url.rstrip("/")
        app.state.brain_tts_base_url = tts_base
        app.state.brain_tts_flag_emit = build_flag_emitter(f"{tts_base}/event" if tts_base else "")

        # The hosted Tavily Extract tier reads its toggle + key LIVE from app.settings on each
        # fetch (SYSTEM_CTX owner session), the stored key taking precedence over the env
        # fallback — so the PWA Settings panel is the live control surface with no restart,
        # exactly like the LLM router's live overrides (docs/plans/TAVILY_FETCH_TIER_PLAN.md).
        async def _tavily_settings() -> tuple[bool, str]:
            enabled = await settings_store.tavily_enabled(SYSTEM_CTX)
            key = await settings_store.tavily_api_key(SYSTEM_CTX) or settings.tavily_api_key
            return enabled, key

        # The per-domain fetch-health store (app.blocked_domains) also backs the LEARNED
        # Tavily-first routing: when byparr genuinely misses but Tavily recovers a page, the
        # fetcher records the domain (`record_solver_failed`) so a future fetch routes it straight
        # to Tavily (`tavily_first_hosts`), skipping the doomed on-box legs. Created here (before
        # the fetcher) so those two thin callbacks can be injected; also shared on app.state below
        # for the 24h paywall/bot-wall skip list the web handlers consult.
        domain_skips = DomainSkipRepo(maker)

        # One record of whether the owner's Tavily key still works, shared by search and fetch:
        # a spent free-tier allowance is announced on his devices and shown in Settings, never
        # left to a log line he cannot read.
        def _tavily_notice(title: str, body: str) -> None:
            notify_owner(
                app.state.notify_bus,
                Notification(kind=TAVILY_NOTIFY_KIND, title=title, body=body),
            )

        tavily_health = TavilyHealth(
            load=lambda: settings_store.tavily_health(SYSTEM_CTX),
            save=lambda record: settings_store.set_tavily_health(SYSTEM_CTX, record),
            notify=_tavily_notice,
        )
        app.state.tavily_health = tavily_health
        web_fetcher = WebFetcher(
            reader_url=settings.reader_url,
            solver_url=settings.solver_url,
            solver_proxy_url=settings.solver_proxy_url,
            reader_proxy_url=settings.reader_proxy_url,
            solver_first_domains=settings.solver_first_domains,
            tavily_url=settings.tavily_url,
            tavily_extract_depth=settings.tavily_extract_depth,
            tavily_settings=_tavily_settings,
            tavily_first_hosts=domain_skips.tavily_first_hosts,
            record_solver_failed=domain_skips.record_solver_failed,
            tavily_health=tavily_health,
        )

        # web_search asks SearXNG first, then Brave, then Tavily (docs/plans/BROWSER_AGENT_PLAN.md
        # B3): the on-box metasearch is free, and the metered tiers spend only on what it can't
        # carry. Brave's toggle, key and monthly budget are read LIVE from app.settings like
        # Tavily's (stored key over the env fallback); its usage counter lives there too, so the
        # Settings panel shows the month's spend. Tavily keeps the same live toggle + key as the
        # fetch tier, so its panel governs both.
        async def _brave_settings() -> BraveConfig:
            return BraveConfig(
                enabled=await settings_store.brave_enabled(SYSTEM_CTX),
                api_key=await settings_store.brave_api_key(SYSTEM_CTX) or settings.brave_api_key,
                budget=await settings_store.brave_monthly_budget(SYSTEM_CTX),
            )

        brave_search = BraveSearch(
            settings.brave_url,
            _brave_settings,
            BraveUsage(
                load=lambda: settings_store.brave_usage(SYSTEM_CTX),
                save=lambda record: settings_store.set_brave_usage(SYSTEM_CTX, record),
            ),
            save_error=lambda record: settings_store.set_brave_last_error(SYSTEM_CTX, record),
        )
        app.state.brave_search = brave_search
        searxng = SearxngClient(
            settings.searxng_url,
            brave=brave_search.search,
            hosted=TavilySearch(settings.tavily_url, _tavily_settings, health=tavily_health).search,
        )
        # Curated per-category RSS/Atom feeds backing jerv's `news_feed` tool
        # (docs/plans/NEWS_FEED_PLAN.md). Fetches feed bytes through the shared SSRF-guarded
        # web_fetcher (all egress in one place) and parses them offline; the pinned feed map
        # comes from config, never the model.
        news_feeds = FeedClient(web_fetcher, settings.news_feeds)

        # The jmolt persona's pinned Moltbook client (docs/plans/JMOLT_PLAN.md). Its bearer
        # key is read LIVE from owner-only app.settings on each request (stored key over the
        # JBRAIN_MOLTBOOK_API_KEY env fallback), so the PWA registration panel is the live
        # control surface and the key never transits the agent loop (M17). Shared on
        # app.state so the registration router and the nightly lane reuse the one instance.
        async def _moltbook_key() -> tuple[str, str]:
            key = await settings_store.moltbook_api_key(SYSTEM_CTX) or settings.moltbook_api_key
            handle = await settings_store.moltbook_handle(SYSTEM_CTX)
            return key, handle

        moltbook_client = MoltbookClient(_moltbook_key)
        app.state.moltbook_client = moltbook_client
        moltbook_handlers = build_moltbook_handlers(moltbook_client)

        # jmolt's write tools stage into the outbox with the M8/M9/M10 guards. With the
        # autonomy switch ON they then publish that row immediately, through the sweep's own
        # publish path, so jmolt's writes are visible to its own next read — the loop whose
        # absence produced seventeen comments on one post. With the switch OFF the row waits
        # for the owner's release and the drip, and jmolt is paced identically either way.
        #
        # Late-bound: the sweep is built further down, and this runs at tool-call time.
        async def _publish_row_now(row_id: str) -> tuple[str, str]:
            sweep = getattr(app.state, "jmolt_sweep", None)
            if sweep is None:
                return "deferred", ""
            return await sweep.publish_row_now(row_id)

        moltbook_write_handlers = build_moltbook_write_handlers(
            maker, settings_store, publish_now=_publish_row_now
        )
        # Shared on app.state so the Coder MCP route's web_search / web_fetch reach the SAME
        # cached instances jerv uses; a sandbox never touches searxng directly.
        app.state.searxng = searxng
        app.state.web_fetcher = web_fetcher
        # The plan's credits as Tavily counts them, for the Settings line (jbrain.web.tavily_usage).
        app.state.tavily_usage = TavilyUsage(settings.tavily_url)
        # The deterministic OCR sidecar client (docs/plans/RAPIDOCR_PLAN.md): shared on
        # app.state so the ingest cross-validation, and the jerv `ocr` tool reach the
        # one pinned instance. Empty url ⇒ degrade to VLM-only OCR.
        app.state.rapidocr = RapidOcrClient(settings.rapidocr_url)
        # The stems sidecar (YUE2_MUSIC_PLAN §6b): the song page's Stems tab and edit_music's
        # `remove` split a take through it.
        app.state.stems = StemsClient(settings.stems_url)
        # The HTML -> PNG renderer (docs/plans/AGENT_CANVAS_PLAN.md §3b): shared on
        # app.state so the canvas `html` op — and any later tool wanting a flowchart,
        # table, or report card — reaches the one pinned, egress-free instance rather
        # than shipping model-authored markup to the PWA. Empty url ⇒ the html lane
        # reports unavailable and the shape ops keep working.
        app.state.htmlrender = HtmlRenderClient(settings.htmlrender_url)
        # The Python sandbox (docs/archive/EXACT_MATH_TOOLS_PLAN.md): the `run_python` tool's
        # executor, in its own egress-free, read-only container. On app.state like every
        # other sidecar client; an empty url ⇒ the tool is absent from the registry entirely
        # rather than offered and failing.
        app.state.pysandbox = PySandboxClient(settings.pysandbox_url)
        # The HTML -> MP4 renderer (docs/plans/HTML_VIDEO_PLAN.md): egress-free like the
        # two above. V0 reaches it only from the debug probe; empty url => unavailable.
        app.state.videorender = VideoRenderClient(settings.videorender_url)
        # Jerv's renders of that sidecar (plan §6): polled from here, recorded on the row so a
        # restart can re-attach them; the boot sweep below runs once the app is wired.
        app.state.generated_video_repo = GeneratedVideoRepo()
        app.state.video_render = VideoRenderService(
            maker,
            app.state.blob_store,
            app.state.videorender,
            notify=app.state.notify_bus,
            videos=app.state.generated_video_repo,
            # The parallax's depth maps come from the OCR sidecar, which already holds the
            # onnxruntime they need; with no sidecar the pictures play flat.
            depth=functools.partial(depth_map, app.state.rapidocr),
        )
        # A YouTube URL through web_fetch reads as a lightweight title+channel+description+
        # captions view (jbrain.web.youtube) — no media download or GPU, unlike analyze_video.
        # Bound to the tested yt-dlp resolver + caption fetcher; the blocking resolve runs off
        # the loop. Gated on yt-dlp: a stripped env falls back to a normal HTML fetch.
        youtube_fetch = (
            functools.partial(
                youtube_page,
                resolver=resolve_stream,
                caption_fetcher=fetch_caption_transcript,
                run_blocking=asyncio.to_thread,
            )
            if ytdlp_available()
            else None
        )
        # Cross-turn tool-result store (docs/plans/CROSS_TURN_TOOL_RESULTS_PLAN.md): a fetched
        # page's full text is persisted (heavy text in the blob store, metadata + paging cursor
        # in the row) so a follow-up turn re-reads/continues it via read_artifact instead of a
        # network re-fetch. Its own AgentSessionRepo (app.state.agent_sessions is built later).
        app.state.tool_artifacts = ToolArtifactRepo(maker, AgentSessionRepo(maker))
        # Names, notes and Final / Source marks on a chat's artifacts (migrations 0316, 0320).
        app.state.artifact_labels = ArtifactLabelRepo(maker, AgentSessionRepo(maker))
        # A chat's pending reminders, for the strip pinned under its title (migration 0329).
        app.state.reminders = ReminderRepo(maker, AgentSessionRepo(maker))
        # Its future tasks, for the chat's cards and its Settings tab (migration 0358).
        app.state.future_tasks = FutureTaskRepo(maker, AgentSessionRepo(maker))
        # Every chat's future tasks at once, for the Tasks page's Upcoming section.
        app.state.future_task_board = FutureTaskBoard(maker, AgentSessionRepo(maker))
        # Its widgets, for the tool and the approval card's routes (migration 0389).
        app.state.widgets = WidgetRepo(maker, AgentSessionRepo(maker))
        # Their watches (W3): `chat_reminders` rows of kind 'watch'.
        app.state.watches = WatchRepo(maker)
        # The 24h paywall/bot-wall skip list (docs/archive/DOMAIN_HEALTH_PLAN.md): global SYSTEM
        # reference data (app.blocked_domains), so it needs only the sessionmaker — it reads and
        # records under SYSTEM_CTX. web_fetch short-circuits a listed host and records a fresh
        # persistent block; web_search drops listed hosts from its results.
        app.state.domain_skips = domain_skips
        # Reddit URLs read through the official API with the owner's own app key, read live
        # from Settings per fetch; with no key set they read the ordinary way.
        app.state.reddit_reader = RedditReader(
            lambda: settings_store.reddit_credentials(SYSTEM_CTX)
        )
        app.state.graded_prices = GradedPrices(
            lambda: settings_store.card_prices_api_key(SYSTEM_CTX)
        )
        web_handlers = build_web_handlers(
            searxng,
            web_fetcher,
            emit=brain_emit,
            youtube=youtube_fetch,
            artifacts=app.state.tool_artifacts,
            blobs=app.state.blob_store,
            domain_skips=app.state.domain_skips,
            feeds=news_feeds,
            # Public GitHub repos read from an in-memory tarball snapshot through the same
            # SSRF-guarded fetcher (docs/archive/GITHUB_FETCH_PLAN.md).
            github=GitHubReader(web_fetcher),
            reddit=app.state.reddit_reader,
        )
        # Fetches a source site's favicon on-box for web citation chips, so the PWA
        # renders a tappable logo without ever touching the third-party host (#9).
        app.state.favicon_fetcher = FaviconFetcher()
        # The thumbnail and title behind a chat reply's YouTube link card, fetched on-box.
        app.state.youtube_card_fetcher = YouTubeCardFetcher()
        # The account and words behind an X post card a reply asks to show, fetched on-box.
        app.state.x_card_fetcher = XCardFetcher()
        # jerv's weather lookup (docs/reference/DESIGN.md "weather_card tool-view") — a direct,
        # pinned Open-Meteo upstream, the same sandboxed-web posture as search. Merged
        # into the web handlers so it rides the existing `web` permission gate; the
        # offline city geocoder (set below) keeps the owner's precise fix on-box.
        weather_client = WeatherClient(
            settings.open_meteo_forecast_url, settings.open_meteo_geocode_url
        )
        # jerv's historical weather lookup — the Open-Meteo Archive twin of the forecast
        # tool. It reuses weather_client's geocoder so the location firewall is identical;
        # it fetches the hourly past record and computes the heat index on-box (the
        # per-year figure web search can't find). Merged into the web handlers below.
        weather_history_client = WeatherHistoryClient(settings.open_meteo_archive_url)
        # jerv's hurricane lookup (DESIGN.md "hurricane_card tool-view") — a direct,
        # pinned NHC upstream (the global active-storm list, no query), the same
        # sandboxed-web posture as weather. It reuses the weather geocoder + the
        # offline city geocoder so the location firewall is identical; distance and
        # bearing to a storm are computed on-box.
        hurricane_client = HurricaneClient(settings.nhc_current_storms_url)
        # The tabbed hurricane card's detail feeds (docs/archive/HURRICANE_TABS_PLAN.md): the
        # forecast track + cone (NHC GIS, queried by storm identity — no location), and
        # the official alert + local timeline (NWS) + peak-surge band (NHC), queried by
        # the geocoded city center only. All free, no key; each degrades gracefully.
        nhc_gis_client = NhcGisClient(settings.nhc_tropical_mapserver_url)
        nws_client = NwsClient(settings.nws_api_url)
        nhc_surge_client = NhcSurgeClient(settings.nhc_surge_mapserver_url)
        # The archivist persona's Gmail tools. Always wired over a provider that reads
        # the OAuth credentials live from the settings panel (env fallback), so a saved
        # change takes effect with no restart; until a refresh token exists the tools
        # report "connect Gmail in Settings" (docs/archive/EMAIL_ARCHIVIST_PLAN.md).
        app.state.gmail_provider = GmailClientProvider(
            settings_store,
            settings,
            base_url=settings.gmail_api_url,
            token_url=settings.gmail_token_url,
        )
        gmail_handlers = build_gmail_handlers(app.state.gmail_provider.client)
        # The on-box geocoder: an offline nearest-city reverse lookup (no resident
        # service, no RAM at rest, no egress) shared by the curator's geocode_reverse,
        # the map's reverse-geocode endpoint, and jerv's current_location. The
        # owner-configured external geocoder is the direct street-address fallback for
        # jerv (default off when external_geocoder_url is unset).
        app.state.city_geocoder = CityGeocoder()
        # jerv's Grokipedia tools (GROKIPEDIA_TOOL_PLAN.md) — search/outline/section/
        # citations/related over xAI's encyclopedia. Open-internet only (no xAI key):
        # API-first via Grokipedia's own endpoints, SSR-HTML fallback. Merged into the web
        # handlers so they ride the existing `web` permission gate, the same sandboxed-web
        # posture as web_search; a browser UA + cookie jar handle Cloudflare, per-slug cache
        # collapses a drill-down to one fetch.
        web_handlers.update(build_grokipedia_handlers(GrokipediaClient(), emit=brain_emit))
        # jerv's free public-records lookup (docs/reference/ASSISTANT.md "Agent selection") —
        # The public_records umbrella (docs/plans/TOOL_CATALOG_PLAN.md): ONE `web`-gated
        # tool fanning a name across four FREE, keyless sources — court (CourtListener
        # opinions + RECAP dockets + judges/officials alias lookup), identity (Wikidata
        # aliases/maiden/former names + occupation), license (NPPES NPI registry: license +
        # other_names), federal_register (agency debarments/enforcement). Base URLs pinned
        # from config, only a public name/term goes out; merged into the web handlers so it
        # rides the same `web` gate + sandboxed-web posture as web_search. Clients are shared
        # on app.state so every caller (like searxng/web_fetcher) reaches one instance each.
        app.state.courtlistener = CourtListenerClient(
            settings.courtlistener_url, settings.courtlistener_token
        )
        app.state.wikidata = WikidataClient(settings.wikidata_url)
        app.state.nppes = NppesClient(settings.nppes_url)
        app.state.federal_register = FederalRegisterClient(settings.federal_register_url)
        web_handlers.update(
            build_public_records_handlers(
                app.state.courtlistener,
                app.state.wikidata,
                app.state.nppes,
                app.state.federal_register,
                emit=brain_emit,
            )
        )
        # Portal-search resolvers (DYNAMIC_PORTAL_FETCH_PLAN.md): each pinned state portal is
        # constructed here (like the public-records clients) and passed to the one `portal_search`
        # tool, which reaches it through the shared SSRF-guarded web_fetcher. Adding a portal is a
        # new adapter + one construction line here. Always registered so the sidecar has its
        # handler; an unconfigured resolver reports "not configured".
        app.state.portal_resolvers = (
            FlSunbizResolver(settings.sunbiz_url),
            FlDfsResolver(settings.dfs_licensee_url),
        )
        web_handlers.update(
            build_portal_handlers(web_fetcher, app.state.portal_resolvers, emit=brain_emit)
        )
        web_handlers.update(
            build_weather_umbrella(
                build_weather_handlers(weather_client, app.state.city_geocoder, nws_client)[
                    "weather"
                ],
                build_weather_history_handlers(
                    weather_history_client, weather_client, app.state.city_geocoder
                )["weather_history"],
                build_hurricane_handlers(
                    hurricane_client,
                    weather_client,
                    app.state.city_geocoder,
                    nhc_gis_client,
                    nws_client,
                    nhc_surge_client,
                )["hurricane"],
            )
        )
        external_reverse = NominatimReverseClient(settings.external_geocoder_url)
        # Built before the registry: analyze_image resolves a chat attachment's bytes
        # through the same TurnAttachmentRepo, so it must exist first.
        app.state.agent_sessions = AgentSessionRepo(maker)
        app.state.turn_attachments = TurnAttachmentRepo(maker, app.state.agent_sessions)
        # The owner's local image stack (docs/archive/IMAGE_GEN_PLAN.md): the launcher's
        # render service, which jerv's generate_image/edit_image also drive. Wired only when
        # a host-managed ComfyUI is configured; None otherwise, so an unconfigured box
        # silently lacks the feature — the registry then drops that pair. The
        # client is dedicated because ComfyUI's long generations want their own timeout
        # budget, set inside ComfyUiImageGen.
        image_gen_client: httpx.AsyncClient | None = None
        if settings.comfyui_url:
            image_gen_client = httpx.AsyncClient()
            app.state.image_gen = ComfyUiImageGen(
                settings.comfyui_url, image_gen_client, timeout=settings.comfyui_timeout
            )
            # The management client (status/free) for the owner image-settings surface
            # — the sibling of app.state.local_gateway, wired on the same gate.
            app.state.comfyui_gateway = ComfyUiGatewayClient(settings.comfyui_url)
            # YuE2's songs (docs/plans/YUE2_MUSIC_PLAN.md): the driver and the unload, both
            # through the `gufo-music` service's llama-swap. Compose sets the URL on every box;
            # one without the service just finds it unreachable.
            gufo_music = gufo_memory = None
            if settings.gufo_music_url:
                gufo_music = GufoMusicGen(settings.gufo_music_url, image_gen_client)
                gufo_memory = GufoMusicMemory(settings.gufo_music_url, image_gen_client)
                # A song process outlives an api restart, and nothing here holds it warm any
                # more: unload it now rather than leave its memory with no timer.
                try:
                    await asyncio.wait_for(gufo_memory.unload_if_running(), 15.0)
                except (TimeoutError, GufoMusicMemoryError):
                    structlog.get_logger().warning(
                        "image_gen.boot_gufo_unload_failed", exc_info=True
                    )
            # Opened only by `POST /debug/image/beside-gufo`, for a watched test render.
            app.state.beside_gufo = BesideGufoWindow()
            # The render core (Wave L2): the Images launcher (api/images_render) and jerv's
            # generate_image/edit_image (agent/imagemaketools) both drive this one path, an
            # "API" any feature can call (owner, 2026-12-13). It owns the co-load budget
            # (render beside the resident LLM or refuse, never evict it), the blob put, and
            # the RLS-scoped row insert.
            app.state.image_render = ImageRenderService(
                app.state.image_gen,
                app.state.blob_store,
                app.state.generated_image_repo,
                maker,
                app.state.comfyui_gateway,
                # The weights mount: a model is installed when its files are here, and a
                # render drops their page-cache copy so it never counts against the budget.
                models_dir=settings.comfyui_models_dir,
                keep_warm_loader=lambda: settings_store.image_keep_warm_s(SYSTEM_CTX),
                models_off_loader=lambda: settings_store.gen_models_off(SYSTEM_CTX),
                music_repo=app.state.generated_music_repo,
                # On Gufo, memory its pool was promised but has not touched yet reads as free.
                ledger_room=gufo_ledger_room(
                    app.state.active_engine,
                    lambda: getattr(app.state, "reservation_ledger", None),
                ),
                # A render beside Gufo hung the box on kernel 7.0 (2026-12-18); renders run
                # beside it only on a kernel with the GPU queue-eviction fixes.
                render_pause=gufo_render_pause(
                    app.state.active_engine,
                    lambda: getattr(app.state, "reservation_ledger", None),
                    lent_here,
                    app.state.beside_gufo,
                    kernel_has_eviction_fixes,
                ),
                gufo_music=gufo_music,
                gufo_memory=gufo_memory,
                # ComfyUI's free can leave gigabytes held here: a restart gives them back.
                comfyui_process=SupervisorComfyUi(
                    lambda: getattr(app.state, "supervisor_client", None),
                    settings.supervisor_token,
                    app.state.comfyui_gateway,
                ),
            )
            # Dave's dream art and the RPG's pictures gate on the switches synchronously, so
            # they must read the owner's set before the first render does, not after.
            await app.state.image_render.models_off()
        else:
            app.state.image_gen = None
            app.state.comfyui_gateway = None
            app.state.image_render = None
            app.state.beside_gufo = None
            app.state.lyric_checker = None
        # The creature's dream pictures paint through the render core, or not at all.
        app.state.growbot_dream_art = DreamArt(app.state.image_render)
        # The chat's background pictures (theme_backgrounds.py): made on the render core in
        # this process, one at a time behind every other picture; the nightly workflow only
        # marks the night due. The store's lock is shared with the /themes routes.
        app.state.theme_store = ThemeStore(lambda: app.state.settings_store)
        app.state.theme_painter = BackgroundPainter(
            app.state.theme_store,
            lambda: app.state.settings_store,
            lambda: getattr(app.state, "image_render", None),
            SqlPictureRows(app.state.blob_store, app.state.generated_image_repo, maker, SYSTEM_CTX),
            SYSTEM_CTX,
        )
        theme_painter_task = asyncio.create_task(app.state.theme_painter.run())
        # analyze_image needs the vision router and the attachment store, NOT ComfyUI, so
        # it is wired unconditionally (generate/edit join it below on the ComfyUI gate):
        # every box with a vision route can analyze an attached image, and the chat
        # capability below is what keeps the composer's paperclip offered for a
        # text-only agent model.
        image_handlers = build_image_handlers(
            app.state.blob_store,
            app.state.agent_image_repo,
            app.state.turn_attachments,
            maker,
            # Routes analyze_image's vision read (the `agent.vision` task) so a
            # text-only agent model can still see an image via a vision model.
            app.state.llm_router,
            # The deterministic OCR sidecar, used by analyze_image as a fast CPU
            # text-detector: it gates the verbatim vision-OCR pass so a document/screenshot
            # comes back with its exact text appended, and a text-less photo doesn't.
            rapidocr=app.state.rapidocr,
        )
        # The chat composer's paperclip gate for text-only agent models (the PWA reads
        # it off /chat/capabilities): an attached image is useful without vision exactly
        # when the agent can analyze_image it by id.
        app.state.chat_can_analyze_images = "analyze_image" in image_handlers
        # jerv's generate_image / edit_image: the same render core as the Images launcher
        # (co-load budget, keep-warm, owner rows), so they exist exactly when it does.
        if app.state.image_render is not None:
            image_handlers |= build_image_make_handlers(
                app.state.image_render,
                app.state.blob_store,
                app.state.agent_image_repo,
                app.state.turn_attachments,
                maker,
            )
            # A sung track's lyric check (music/lyric_checker.py): Parakeet hears it and the
            # router settles the doubtful lines. Only where the box has speech-to-text.
            app.state.lyric_checker = (
                LyricChecker(
                    SttClient(settings.stt_url, timeout=settings.stt_timeout),
                    app.state.blob_store,
                    app.state.generated_music_repo,
                    maker,
                    app.state.llm_router,
                )
                if settings.stt_url
                else None
            )

            # jerv's generate_music and make_loop: the Music launcher's render core, on the
            # same gate, and the loop toolkit over the tracks it stores.
            # A chat's tracks render beside the turn; the card and the owner's Stop reach them
            # through `app.state.music_renders` (api/music_render.py).
            async def stored_track(ctx: SessionContext, row_id: uuid.UUID) -> GeneratedMusic | None:
                async with scoped_session(maker, ctx) as session:
                    return await app.state.generated_music_repo.get(session, str(row_id))

            app.state.music_renders = ChatMusicRenders(
                failure=music_failure, find_row=stored_track, notify=app.state.notify_bus
            )
            image_handlers |= build_music_make_handlers(
                app.state.image_render,
                app.state.blob_store,
                app.state.generated_music_repo,
                maker,
                lyric_checker=app.state.lyric_checker,
                stems_client=app.state.stems,
                renders=app.state.music_renders,
            )
            # Which models those four run on, so jerv's prompt research names the real ones.
            image_handlers |= build_generation_model_handlers(app.state.image_render)

        # jerv's on-box audio transcription (docs/archive/WHISPER_TRANSCRIPTION_PLAN.md).
        # Wired only when the whisper gateway is configured; the registry drops the
        # `transcribe` sidecar otherwise (graceful degrade, like the image tools).
        # The gateway frees the model after each call (load-on-demand / unload-after).
        # jerv's radio tools. Present only when the box has an SDR — and load-bearing
        # for the GUI: `radio`'s listen is what takes the tuner lease, and the composer's
        # radio icon exists only while a session holds it, so without this tool the
        # tuner surface cannot be reached at all (SDR_RADIO_PLAN.md D7).
        async def _pick_radio(ctx: SessionContext, want: str) -> Choice:
            """Which radio a tool should open, by the owner's settings.

            Reads app.state at CALL time rather than build time: these handlers are
            constructed during startup, and binding the client and store here would
            capture whatever they happened to be then."""
            return await for_purpose(
                app.state.supervisor_client,
                settings.supervisor_token,
                app.state.settings_store,
                ctx,
                want,
                settings.sdr_url,
            )

        sdr_handlers: dict[str, ToolHandler] = build_sdr_handlers(settings.sdr_url, _pick_radio)
        transcribe_handlers: dict[str, ToolHandler] = {}
        if settings.stt_url:
            transcribe_handlers = build_transcribe_handlers(
                SttClient(settings.stt_url, timeout=settings.stt_timeout),
                app.state.blob_store,
                app.state.turn_attachments,
                STT_MODEL,
                max_bytes=settings.stt_max_bytes,
            )
        # The job launcher (docs/archive/JLAUNCH_PLAN.md): the api proxies its control surface
        # and streams its artifact into the blob store at share time. None (empty url) =
        # fail-closed: the /jlaunch routes 404 and the launcher tile is hidden.
        app.state.jlaunch_client = (
            JlaunchClient(settings.jlaunch_url, settings.jlaunch_token)
            if settings.jlaunch_url
            else None
        )
        # jerv's on-box video analysis (docs/archive/VIDEO_ANALYSIS_PLAN.md): sample + caption
        # frames and transcribe the audio inline, like analyze_image/transcribe. Wired
        # only when ffmpeg can sample frames, so a box without it silently lacks the
        # feature (the registry drops the `analyze_video` sidecar, graceful degrade like
        # the image/whisper tools). Whisper is optional — frames-only without it.
        video_handlers: dict[str, ToolHandler] = {}
        if ffmpeg_available():
            video_handlers = build_video_handlers(
                app.state.blob_store,
                app.state.turn_attachments,
                app.state.llm_router,
                transcribe=(
                    SttClient(settings.stt_url, timeout=settings.stt_timeout)
                    if settings.stt_url
                    else None
                ),
                transcribe_model=STT_MODEL,
            )
        # jerv's HTML videos (HTML_VIDEO_PLAN.md §5): gather the chat's assets, then render,
        # check or read a page on the videorender sidecar. Only with the sidecar configured;
        # the registry drops all four otherwise.
        if app.state.video_render.enabled:
            video_assets_repo = VideoAssetsRepo()
            # A long narration speaks beside the turn; the chat's `wait` ends when it lands.
            app.state.narration_jobs = NarrationJobs()
            video_handlers |= build_video_asset_handlers(
                blobs=app.state.blob_store,
                maker=maker,
                attachments=app.state.turn_attachments,
                images=app.state.agent_image_repo,
                music=app.state.generated_music_repo,
                assets=video_assets_repo,
                settings_store=settings_store,
                tts_url=settings.brain_tts_url,
                drafts=VideoDraftRepo(),
                videos=app.state.generated_video_repo,
                narrations=app.state.narration_jobs,
            )
            video_handlers |= build_video_make_handlers(
                service=app.state.video_render,
                client=app.state.videorender,
                blobs=app.state.blob_store,
                maker=maker,
                assets=video_assets_repo,
                drafts=VideoDraftRepo(),
                videos=app.state.generated_video_repo,
                narrations=app.state.narration_jobs,
            )
            # The puppets a video puts on screen talking, and drawing a new one (PUPPETS_PLAN
            # §4): only where videos are made, since a puppet is only ever drawn in one.
            video_handlers |= build_puppet_handlers(
                maker=maker, router=app.state.llm_router, htmlrender=app.state.htmlrender
            )
        # jerv's own watch of a render or an attached video (agent/videowatchtools.py): needs
        # ffmpeg to cut the span; renders only where the sidecar makes them.
        if ffmpeg_available():
            video_handlers |= build_video_watch_handlers(
                blobs=app.state.blob_store,
                attachments=app.state.turn_attachments,
                maker=maker if app.state.video_render.enabled else None,
                videos=app.state.generated_video_repo if app.state.video_render.enabled else None,
                hear=(
                    whisper_hear(
                        SttClient(settings.stt_url, timeout=settings.stt_timeout),
                        None,
                        STT_MODEL,
                    )
                    if settings.stt_url
                    else None
                ),
            )
        # A short chat video jerv's own model watches inline (NATIVE_VIDEO_PLAN §5); the same
        # ffmpeg gate, since the clip is transcoded once and cached on its attachment row.
        app.state.inline_videos = (
            InlineVideos(
                app.state.turn_attachments,
                app.state.blob_store,
                transcribe=(
                    SttClient(settings.stt_url, timeout=settings.stt_timeout)
                    if settings.stt_url
                    else None
                ),
                transcribe_model=STT_MODEL,
            )
            if ffmpeg_available()
            else None
        )
        # jerv's URL-sourced stream/video analysis (docs/archive/STREAM_ANALYSIS_PLAN.md):
        # resolve a video URL with yt-dlp and sample it with ffmpeg, then reuse the
        # analyze_video caption→fuse→reduce core. Wired only when BOTH ffmpeg and yt-dlp
        # are present; the registry drops the `analyze_stream` sidecar otherwise (graceful
        # degrade). Whisper is optional — frames-only without it, like analyze_video.
        stream_handlers: dict[str, ToolHandler] = {}
        if ffmpeg_available() and ytdlp_available():
            stream_handlers = build_stream_handlers(
                app.state.blob_store,
                app.state.llm_router,
                transcribe=(
                    SttClient(settings.stt_url, timeout=settings.stt_timeout)
                    if settings.stt_url
                    else None
                ),
                transcribe_model=STT_MODEL,
                # The deferred path (DEFERRED_TOOL_CALLS_PLAN.md P2): a full/long analysis
                # kicks the analyze_stream_url job and stores its result for the status card.
                queue=app.state.job_queue,
                media_results=app.state.media_results,
            )
        # jerv's single-frame grab (VIDEO_IMAGE_TOOLS_PLAN.md): extract a still from a
        # video URL or attachment at a timestamp and persist it as a first-class chat
        # image (analyze_image/compare_images read it by id). Wired only when ffmpeg can
        # sample frames; the URL path also uses yt-dlp (degrades cleanly without it).
        grab_handlers: dict[str, ToolHandler] = {}
        if ffmpeg_available():
            grab_handlers = build_grab_frame_handlers(
                app.state.blob_store,
                app.state.turn_attachments,
                app.state.agent_image_repo,
                maker,
                app.state.llm_router,
            )
        # jerv's LAN cameras (LAN_CAMERAS_PLAN.md): a still from, or a move of, a pan/tilt
        # camera on the house network. Always wired: the cameras are read from settings at
        # call time, so one added in Settings works with no restart.
        camera_handlers = build_camera_handlers(
            lambda: app.state.settings_store,
            app.state.blob_store,
            app.state.agent_image_repo,
            maker,
            views=app.state.camera_views,
            activity=app.state.camera_activity,
            # A camera following someone gives way before jerv's move (W3h); read late,
            # since the follow is made after the tools.
            on_aim=lambda camera_id: _yield_follow(app, camera_id),
            gate=ChatCameraGate(
                lambda: app.state.settings_store,
                app.state.camera_chat_switches,
                app.state.agent_proposals,
            ),
        )
        # Looking back over the cameras' motion (W3g): what an hourly review task reads.
        camera_handlers |= build_camera_event_handlers(
            lambda: app.state.settings_store,
            app.state.camera_motion_events,
            camera_still_loader(maker, app.state.blob_store),
            gate=ChatCameraGate(
                lambda: app.state.settings_store,
                app.state.camera_chat_switches,
                app.state.agent_proposals,
            ),
        )
        if app.state.camera_audio is not None:
            camera_handlers |= build_camera_audio_handlers(
                lambda: app.state.settings_store,
                app.state.camera_audio,
                speak=_owner_speak,
                tagger=app.state.sound_tagger,
                stt=app.state.camera_stt,
                grants=app.state.camera_talk_grants,
                proposals=app.state.agent_proposals,
            )
        # jerv's web-image fetch (VIDEO_IMAGE_TOOLS_PLAN.md): fetch a web image's bytes
        # through the same SSRF-guarded fetcher web_fetch uses and persist it as a chat
        # image (analyze_image/compare_images read it by id) — jerv's only way to see a
        # picture on the web, since web_fetch is text-only. Always wired (the fetcher +
        # image storage always exist); jerv reaches it by allowlist, curator never does.
        fetch_image_handlers = build_fetch_image_handlers(
            web_fetcher,
            app.state.blob_store,
            app.state.agent_image_repo,
            maker,
            emit=brain_emit,
        )
        # `save_file` rides the same sidecar set: a web picture or file kept in the chat's
        # Artifacts (agent/savetools.py), on the same fetcher and storage.
        fetch_image_handlers |= build_save_file_handlers(
            web_fetcher,
            app.state.blob_store,
            app.state.agent_image_repo,
            app.state.turn_attachments,
            maker,
            emit=brain_emit,
        )
        # jerv's multi-image compare (VIDEO_IMAGE_TOOLS_PLAN.md): compare N chat images with
        # the vision model and show the owner a side-by-side. Router-gated (a vision read
        # needs no ComfyUI); always wired here since the router always exists.
        compare_handlers = build_compare_handlers(
            app.state.llm_router,
            app.state.blob_store,
            app.state.agent_image_repo,
            app.state.turn_attachments,
            maker,
        )
        # jerv's deterministic OCR read (docs/plans/RAPIDOCR_PLAN.md) — the verbatim
        # counterpart to analyze_image, over the on-box RapidOCR sidecar.
        ocr_handlers = build_ocr_handlers(
            app.state.rapidocr, app.state.blob_store, app.state.turn_attachments
        )
        # The `run_python` sandbox tool. Wired only when the sidecar is configured, so a box
        # without one drops the sidecar from the registry and no persona is offered a tool
        # that would only ever report itself unavailable.
        python_handlers = (
            build_python_handlers(
                app.state.pysandbox,
                maker,
                # `audio`: the box's rendered tracks as WAVs, for analysis jerv can't hear.
                tracks=music_audio(app.state.generated_music_repo, app.state.blob_store, maker),
                # `artifacts`: the chat's pictures, tracks, videos and uploads as stored.
                artifacts=artifact_inputs(
                    maker=maker,
                    blobs=app.state.blob_store,
                    images=app.state.agent_image_repo,
                    music=app.state.generated_music_repo,
                    videos=app.state.generated_video_repo,
                    assets=VideoAssetsRepo(),
                    attachments=app.state.turn_attachments,
                ),
            )
            if app.state.pysandbox.configured
            else None
        )
        # jerv's `widget` (docs/plans/WIDGETS_PLAN.md): its sources fetched here through the
        # SSRF-guarded direct path, its code run in the same sandbox, its card drawn by
        # htmlrender. Dropped with the sandbox.
        # The same runner serves the card's refresh and controls (`api/widgets.py`), so a tap
        # and Dave's `widget run` share the one-run-per-widget lock.
        app.state.widget_runner = (
            WidgetRunner(
                app.state.widgets,
                web_fetcher,
                app.state.pysandbox,
                app.state.htmlrender,
                maker,
                app.state.blob_store,
                app.state.agent_image_repo,
                attachments=app.state.turn_attachments,
            )
            if app.state.pysandbox.configured
            else None
        )
        # The box-wide widget library (WIDGETS_PLAN.md "Widget library"): its own copies of a
        # saved widget's files and picture, through the same blob store.
        app.state.widget_library = WidgetLibrary(
            LibraryRepo(maker),
            app.state.widgets,
            maker,
            app.state.blob_store,
            app.state.agent_image_repo,
            app.state.turn_attachments,
        )
        widget_handlers = (
            build_widget_handlers(
                app.state.widgets,
                app.state.widget_runner,
                watches=app.state.watches,
                library=app.state.widget_library,
            )
            if app.state.widget_runner is not None
            else None
        )
        # jerv's `browse` sub-agent (docs/plans/BROWSER_AGENT_PLAN.md): our own loop, through
        # the LLM adapter, over the fenced playwright-mcp `browser` sidecar. On app.state so
        # the debug console's `/browse` drives the SAME agent jerv does. An empty URL drops the
        # tool from the registry and the debug route reports it unconfigured.
        app.state.browse_agent = BrowseAgent(
            app.state.llm_router,
            McpHttpClient(settings.browser_mcp_url),
            max_steps=settings.browse_max_steps,
            wall_seconds=settings.browse_wall_seconds,
            max_pages=settings.browse_max_pages,
        )
        browse_handlers = (
            build_browse_handlers(app.state.browse_agent, emit=brain_emit)
            if app.state.browse_agent.configured
            else None
        )
        # jerv's `jstream` tool (agent/jstreamtools.py): the owner's JStream studio over its
        # MCP server, found by the host-networked cast sidecar's mDNS query and paired by an
        # Allow in JStream. No setting: the pairing is stored when the owner allows it.
        jstream_sidecar = Sidecar(app.state.internal_secrets, settings.cast_url)
        app.state.jstream_link = JStreamLink(
            settings_store,
            sidecar_discover(lambda: jstream_sidecar.call("GET", "/mdns/jstream")),
        )
        jstream_handlers = build_jstream_handlers(
            app.state.jstream_link,
            maker=maker,
            blobs=app.state.blob_store,
            images=app.state.agent_image_repo,
        )
        # jerv's `jcontrol` tool (agent/jcontroltools.py): a look at the owner's PCs through
        # JControl's network agent, which the host-networked jcontrol sidecar runs. Paired by
        # an Approve on the PC; Settings can turn Jerv's access off while keeping pairings.
        # Dropped when no sidecar URL is configured.
        jcontrol_sidecar = JControlSidecar(app.state.jcontrol_secrets, settings.jcontrol_url)
        jcontrol_handlers = (
            build_jcontrol_handlers(
                jcontrol_sidecar,
                maker=maker,
                blobs=app.state.blob_store,
                images=app.state.agent_image_repo,
                enabled=app.state.settings_store.jcontrol_enabled,
                write=app.state.settings_store.jcontrol_write,
                text_free=app.state.settings_store.jcontrol_text_free,
                proposals=app.state.agent_proposals,
            )
            if jcontrol_sidecar.configured
            else None
        )
        # jerv's `desktop` tool (agent/desktoptools.py): its own Chromium on the Coder desktop
        # session the owner names in Settings. The Coder deps are read per call, since the
        # Coder background work sets them after this registry is built.
        app.state.jerv_desktop = JervDesktop(
            lambda: getattr(app.state, "coder_deps", None),
            app.state.settings_store.jerv_desktop_sid,
            lambda ctx, sid: app.state.settings_store.upsert(ctx, JERV_DESKTOP_SID_KEY, sid),
        )
        desktop_handlers = build_desktop_handlers(
            app.state.jerv_desktop,
            maker=maker,
            blobs=app.state.blob_store,
            images=app.state.agent_image_repo,
        )
        # jerv's one figure tool (docs/plans/FIGURE_TOOL_PLAN.md): a page rendered by the
        # egress-free htmlrender sidecar, or marks over the owner's photo composited here,
        # through a retained scene the model edits by id. With no sidecar configured a
        # page is refused and photo markup still works.
        canvas_handlers = build_canvas_handlers(
            maker,
            app.state.blob_store,
            app.state.tool_artifacts,
            app.state.agent_image_repo,
            app.state.turn_attachments,
            app.state.llm_router,
            app.state.htmlrender,
            app.state.widgets,
        )
        # `make_pdf` (agent/pdftools.py) prints through the same sidecar: a report, a document
        # or a laid-out page, kept in the chat as a PDF attachment the app's viewer opens.
        canvas_handlers |= build_pdf_handlers(
            maker,
            app.state.blob_store,
            app.state.agent_image_repo,
            app.state.turn_attachments,
            app.state.htmlrender,
        )
        # jerv's crop lane (AGENT_CANVAS_PLAN W4): cut N regions out of one image and
        # return them as one image_set card. Model-gated in the tool list — it
        # grounds regions with the vision model, so an unqualified coordinate base
        # would cut confidently wrong crops.
        crop_handlers = build_crop_handlers(
            maker,
            app.state.blob_store,
            app.state.agent_image_repo,
            app.state.turn_attachments,
            app.state.llm_router,
            app.state.rapidocr,
        )

        # Notices on the owner's desk panel (JPANEL_C6_PLAN.md §2): one service behind the
        # owner's route, the debug console, Jerv's `panel_notify`, and any Ops or workflow
        # sender. Speech is the PWA's read-aloud voice, resolved per send.
        async def _notice_voice() -> object:
            owner_id = await owner_principal_id(maker)
            if owner_id is None:
                return None
            return await panel_agent.owner_voice(
                settings_store, SessionContext(principal_id=owner_id, principal_kind="owner")
            )

        app.state.panel_notices = NoticeService(
            maker, app.state.blob_store, tts_url=settings.brain_tts_url, voice=_notice_voice
        )
        app.state.cast_notices = CastService(
            maker,
            app.state.blob_store,
            Sidecar(app.state.internal_secrets, settings.cast_url),
            activity=app.state.camera_activity,
        )
        # A report read aloud on a TV, in the same voice as `say` (cast/briefing.py).
        app.state.briefing_casts = BriefingCasts(
            app.state.cast_notices, app.state.panel_notices.voice_wav
        )
        # The same way onto the TVs as every notice, with no record kept (pairing_tv.py).
        app.state.pairing_tv = PairingTv(app.state.cast_notices.screens)
        panel_handlers = build_panel_handlers(
            app.state.panel_notices,
            maker=maker,
            blobs=app.state.blob_store,
            images=app.state.agent_image_repo,
            attachments=app.state.turn_attachments,
        )
        cast_handlers = build_cast_handlers(
            app.state.cast_notices,
            maker=maker,
            blobs=app.state.blob_store,
            images=app.state.agent_image_repo,
            attachments=app.state.turn_attachments,
            granted=settings_store.cast_granted,
            meta=lambda: meta_line(settings_store, "jerv"),
            proposals=app.state.agent_proposals,
            # A track or video to play, read as `run_python`'s artifacts are; `say` in the
            # read-aloud voice (JPANEL_CAST_PLAN.md K3).
            fetch=cast_artifacts(app.state),
            speak=app.state.panel_notices.voice_wav,
            # A YouTube link's card: its title and thumbnail, from the chat cards' fetcher.
            youtube=app.state.youtube_card_fetcher,
            # A camera's live picture: the owner's cameras, by name (LAN_CAMERAS_PLAN.md W3d).
            cameras=lambda ctx: load_cameras(settings_store, ctx),
            briefings=app.state.briefing_casts,
        )
        # Ringing a Tile (TILE_TRACKERS_PLAN.md T4), from Jerv and the Settings screen: the
        # supervisor client is made later in startup, so it is looked up at each ring.
        app.state.tile_ringer = TileRinger(
            settings_store,
            lambda: getattr(app.state, "supervisor_client", None),
            settings.supervisor_token,
        )
        # A debug scan's claim on the radio, which the always-on listener stands aside for.
        app.state.tile_radio_hold = RadioHold()
        app.state.agent_registry = build_registry(
            app.state.search_service,
            app.state.notes_repo,
            app.state.analysis_repo,
            app.state.agent_memory,
            app.state.agent_proposals,
            connector_registry,
            app.state.lists_repo,
            app.state.appointments_repo,
            app.state.wiki_read_store,
            build_wiki_write_handlers(app.state.notes_repo, app.state.job_queue, maker),
            app.state.location_repo,
            app.state.device_repo,
            web_handlers,
            app.state.city_geocoder,
            maker,
            external_reverse,
            OverpassClient(settings.overpass_url),
            NominatimSearchClient(settings.forward_geocoder_url),
            router=app.state.llm_router,
            settings=settings_store,
            # SearXNG, the URL fetcher and the feeds back the news briefing's deterministic gather
            # (DAILY_NEWS_V2_PLAN.md): the same instances the web tools use, so they share a cache.
            feeds=news_feeds,
            searxng=searxng,
            fetcher=web_fetcher,
            image_handlers=image_handlers,
            transcribe_handlers=transcribe_handlers,
            sdr_handlers=sdr_handlers,
            video_handlers=video_handlers,
            stream_handlers=stream_handlers,
            grab_handlers=grab_handlers,
            camera_handlers=camera_handlers,
            fetch_image_handlers=fetch_image_handlers,
            compare_handlers=compare_handlers,
            ocr_handlers=ocr_handlers,
            pdf_read_handlers=build_pdf_read_handlers(
                app.state.blob_store, app.state.turn_attachments
            ),
            python_handlers=python_handlers,
            widget_handlers=widget_handlers,
            browse_handlers=browse_handlers,
            jstream_handlers=jstream_handlers,
            jcontrol_handlers=jcontrol_handlers,
            desktop_handlers=desktop_handlers,
            chat_search_handlers=build_chat_search_handlers(maker),
            chat_message_handlers=build_chat_message_handlers(maker),
            # Read per call: the runner below is built once the registry exists.
            handoff_handlers=build_handoff_handlers(
                lambda: getattr(app.state, "handoff_runner", None)
            ),
            canvas_handlers=canvas_handlers,
            crop_handlers=crop_handlers,
            panel_handlers=panel_handlers,
            cast_handlers=cast_handlers,
            tile_ring_handlers=build_tile_ring_handlers(
                app.state.tile_ringer, chat_location_switch(maker)
            ),
            # Read per call: the watch starts after the registry is built.
            lan_watch_status=lambda: getattr(app.state, "lan_watch_status", None),
            gmail_handlers=gmail_handlers,
            minecraft_handlers={
                **build_minecraft_handlers(maker, settings, settings_store),
                **build_minecraft_map_handlers(maker, settings, settings_store),
                **build_minecraft_transport_handlers(maker, settings),
                **build_minecraft_replicator_handlers(settings),
                **build_minecraft_wormhole_handlers(maker, settings, settings_store),
                **build_minecraft_markers_handlers(maker, settings, settings_store),
                **build_minecraft_admin_handlers(settings, app.state.agent_proposals),
                **build_bot_handlers(
                    settings, maker, app.state.blob_store.namespace(mc_textures.NAMESPACE)
                ),
            },
            moltbook_handlers=moltbook_handlers,
            moltbook_write_handlers=moltbook_write_handlers,
            food_log_handlers=build_food_log_handlers(
                maker=maker,
                notes=app.state.notes_repo,
                jobs=app.state.job_queue,
                attachments=app.state.turn_attachments,
            ),
            card_handlers=build_card_handlers(
                maker=maker,
                jobs=app.state.job_queue,
                attachments=app.state.turn_attachments,
                blobs=app.state.blob_store,
                public_base=lambda: _card_public_base(app, settings),
            ),
            # A render the chat started ends its `wait`, so jerv hears the track, video or
            # narration landed then rather than when the pause runs out.
            wait_watches=[
                video_watch(app.state.video_render),
                *(
                    [narrating.pending_for]
                    if (narrating := getattr(app.state, "narration_jobs", None)) is not None
                    else []
                ),
                *(
                    [music.pending_for]
                    if (music := getattr(app.state, "music_renders", None)) is not None
                    else []
                ),
            ],
            external_handlers=build_external_handlers(
                maker,
                TeiEmbedClient(settings.embed_url),
                blobs=app.state.blob_store,
                proposals=app.state.agent_proposals,
            ),
            research_report_handlers=build_research_report_handlers(
                maker,
                TeiEmbedClient(settings.embed_url),
                proposals=app.state.agent_proposals,
            ),
        )
        app.state.agent_runlog = AgentRunLog(maker)
        # Close any agent/subagent run rows a prior process left 'running' — a crash/OOM/
        # SIGKILL, or a shutdown drain that overran its bound, never runs the finally that
        # settles the row. This fresh process owns none yet, so every such row is a
        # pre-restart orphan that would otherwise read 'active' forever on the Runs surface
        # (and let a rejoining PWA mistake a dead run for a live one). Awaited before serving
        # so no request sees the backlog; best-effort — a reap hiccup must never block boot.
        with suppress(Exception):
            boot_reaped = await app.state.agent_runlog.reap_stranded(SYSTEM_CTX)
            if boot_reaped:
                structlog.get_logger().info("agent.runlog.boot_reaped", reaped=boot_reaped)
        # Bound accumulation while the process stays up (a child stranded by a rare
        # double-cancel): an age-based sweep on `runlog.STRANDED_AFTER_SECONDS`, which was
        # sized above the hard turn wall-clock and no longer is — that constant says what
        # a sweep under the cap costs.
        stranded_reaper_task = asyncio.create_task(
            reap_stranded_loop(app.state.agent_runlog, SYSTEM_CTX)
        )
        # The vitals graph's past: GPU load sampled once a second into memory, so the
        # detail screen opens with a history instead of an empty plot after a reload.
        # Runs whether or not anyone is watching — that is what makes it a history.
        app.state.vitals_ring = VitalsRing()
        # The other half of "what is the box doing this second": the in-flight model load,
        # answered once per second for the whole box rather than once per client per
        # surface. Created here rather than on first use so two frames landing together at
        # startup cannot each build one (jbrain.api.ops._LoadProbe).
        app.state.load_probe = ops._LoadProbe()
        # Off under test. The sampler writes a reading a second for the life of the
        # process, so a test that seeds the ring and then asserts on it races a tick that
        # overwrites the seed with whatever a CI container's absent gauge reads (None).
        # That is a genuine flake, not a hypothetical: it surfaced the moment the suite was
        # run under enough parallelism to make the window likely.
        vitals_sampler_task = (
            asyncio.create_task(
                sample_loop(
                    app.state.vitals_ring,
                    prefill=getattr(getattr(app.state, "prefill_meter", None), "reading", None),
                    decode=getattr(
                        getattr(app.state, "prefill_meter", None), "decode_reading", None
                    ),
                    output=getattr(
                        getattr(app.state, "prefill_meter", None), "output_reading", None
                    ),
                )
            )
            if settings.vitals_sampler_enabled
            else None
        )
        app.state.run_reader = RunLogReader(maker)
        # The owner-facing Research Library reader: browse/search/delete over jerv's
        # persisted deep-research reports + analyzed videos (the external corpus).
        app.state.research_library = ResearchLibrary(
            maker, app.state.embed_client, app.state.blob_store
        )
        # Per-IP bound on the unauthenticated report-share reads (api/research_share.py).
        # Generous enough to browse a folder's reports back-to-back; a scanner backs off.
        app.state.research_share_rate_limiter = TokenBucket(capacity=30, refill_per_sec=1.0)
        # Per-IP bound on the unauthenticated jlaunch results-share reads (api/jlaunch_share.py).
        app.state.jlaunch_share_rate_limiter = TokenBucket(capacity=30, refill_per_sec=1.0)
        # Per-IP bounds on the unauthenticated chat-share reads (api/chat_share.py): the page
        # load, and the favicons one load asks for (a dozen citations at once).
        app.state.chat_share_rate_limiter = TokenBucket(capacity=30, refill_per_sec=1.0)
        app.state.chat_share_favicon_rate_limiter = TokenBucket(capacity=120, refill_per_sec=4.0)
        # Per-IP bounds on the unauthenticated map-share reads (api/minecraft_share.py):
        # the viewer polls players and the live log, and a pan pulls a screenful of tiles.
        app.state.mc_share_rate_limiter = TokenBucket(capacity=60, refill_per_sec=2.0)
        app.state.mc_share_tile_rate_limiter = TokenBucket(capacity=400, refill_per_sec=20.0)
        # Per-IP bounds on the unauthenticated widget-share routes (api/widget_share.py): the
        # page and its picture, and the redraw an open asks for (the item's own two-minute
        # floor is the real bound on runs; this one stops a client hammering the lookup).
        app.state.widget_share_rate_limiter = TokenBucket(capacity=30, refill_per_sec=1.0)
        app.state.widget_share_redraw_rate_limiter = TokenBucket(capacity=6, refill_per_sec=0.1)
        # The Automations operator surface: projects the live trigger/schedule/
        # pipeline config + the run log into the "when -> do" cards, and the action
        # registry into the Catalog. `seeded_names` is the subset mirrored into
        # app.actions (the shipped six, migration 0035); the rest are in-code only.
        app.state.automations_reader = AutomationsReader(
            maker,
            action_registry,
            frozenset(spec.name for spec in ACTION_SPECS),
        )
        app.state.agent_transcript = AgentTranscript(maker, app.state.turn_attachments)
        # The Kept shelf: a kept artifact is copied out before its chat is deleted.
        app.state.kept_artifacts = KeptArtifactRepo(
            maker,
            app.state.agent_sessions,
            app.state.artifact_labels,
            app.state.agent_transcript,
            app.state.turn_attachments,
        )

        # A deleted chat's pictures, tracks and videos go with it unless something keeps them.
        async def _stop_render(video_id: uuid.UUID) -> None:
            service = getattr(app.state, "video_render", None)
            if service is not None:
                await service.cancel(video_id)

        app.state.chat_media = ChatMediaReaper(maker, app.state.blob_store, _stop_render)
        # Tasks: saved prompts that spawn an agent session on a schedule or on demand.
        # The runner reuses the same session/run/transcript stack /chat does, headless;
        # the scheduler loop (below) is the web-process driver (that's where the agent
        # stack lives and where "Run now" already executes).
        app.state.task_repo = TaskRepo(maker)
        app.state.task_groups = TaskGroupRepo(maker)
        app.state.task_runs = TaskRunRepo(maker)
        # The files a task hands every run (docs/plans/TASK_ATTACHMENTS_PLAN.md).
        app.state.task_attachments = TaskAttachmentRepo(maker, app.state.blob_store)
        app.state.artifact_copier = ArtifactCopier(
            maker=maker,
            blobs=app.state.blob_store,
            sessions=app.state.agent_sessions,
            transcript=app.state.agent_transcript,
            attachments=app.state.turn_attachments,
            images=app.state.agent_image_repo,
            music=app.state.generated_music_repo,
            videos=app.state.generated_video_repo,
        )
        app.state.task_runner = TaskRunner(
            sessions=app.state.agent_sessions,
            runlog=app.state.agent_runlog,
            transcript=app.state.agent_transcript,
            runs=app.state.task_runs,
            executor=LoopTurnExecutor(
                app.state.llm_router, app.state.agent_registry, position=turn_position
            ),
            notify=app.state.notify_bus,
            grants=app.state.settings_store,
            chat_search=ChatSearchAsks(maker),
            files=RunFiles(
                app.state.task_attachments, app.state.turn_attachments, app.state.blob_store
            ),
            pads=TaskPads(maker),
            cameras=RunCameraOpener(
                lambda: app.state.settings_store, app.state.camera_chat_switches
            ),
        )
        # Crisis drills (docs/plans/CRISIS_DRILL_PLAN.md): jerv through a scripted scenario on
        # decoy tools, one at a time, kept apart from chat sessions. A run a restart cut short
        # is closed here, before any drill of this process can start.
        app.state.drill_runs = SqlDrillRuns(maker)
        # The RPG (docs/plans/SCIFI_RPG_PLAN.md): one store for the roster, campaigns and games,
        # and the portraits' own blob namespace.
        app.state.rpg = SqlRpg(maker)
        # Voices made for whoever speaks at a voiced table with none of their own.
        app.state.rpg_voice_maker = RpgVoiceMaker(
            llm=app.state.llm_router,
            clones=VoiceCloneRepo(maker),
            rpg=app.state.rpg,
            tts_base=settings.brain_tts_url,
            ready=lambda: (
                qwen_installed(settings, "qwen3-tts-1.7b-design")
                and qwen_installed(settings, "qwen3-tts-1.7b-base")
            ),
        )
        app.state.rpg_intakes = SqlIntakes(maker)
        # Seat share links (SCIFI_RPG_PLAN §3b): a guest plays one seat with no login, so its
        # routes are bounded per address (a scanner) and per link (one eager guest).
        app.state.rpg_seat_links = SqlSeatLinks(maker)
        app.state.rpg_seat_rate_limiter = TokenBucket(capacity=60, refill_per_sec=1.0)
        app.state.rpg_seat_link_rate_limiter = TokenBucket(capacity=40, refill_per_sec=0.5)
        app.state.rpg_portraits = FsBlobStore(settings.blob_dir).namespace(PORTRAIT_NAMESPACE)
        # Scene pictures (rpg/pictures.py): painted on the shared render core while a game
        # plays, kept in a namespace of their own like the portraits.
        app.state.rpg_pictures = ScenePainter(
            app.state.rpg,
            FsBlobStore(settings.blob_dir).namespace(PICTURE_NAMESPACE),
            render=lambda: getattr(app.state, "image_render", None),
            portraits=app.state.rpg_portraits,
            # A pack's own art (RPG_PACK_ART_PLAN.md A2): GM-only, served by no route.
            art=FsBlobStore(settings.blob_dir).namespace(ART_NAMESPACE),
        )
        try:
            await app.state.drill_runs.abandon_running(SYSTEM_CTX)
        except Exception:  # noqa: BLE001 — a stale "running" row must not block boot
            structlog.get_logger().warning("drill.abandon_running_failed", exc_info=True)
        # RPG campaigns (docs/plans/SCIFI_RPG_PLAN.md §6): stages, threads, downtime. The
        # owner's private setting packs live in the blob store, indexed in app.settings.
        app.state.rpg_campaigns = Campaigns(
            SqlRpg(maker),
            SettingLibrary(
                app.state.blob_store.namespace("rpg-settings"), app.state.settings_store
            ),
        )
        # Traveller's private data (docs/plans/TRAVELLER_PLAN.md §2): the owner's rules packs,
        # stored like his private settings, and the book corpus (migration 0286).
        app.state.rpg_rules = RulesLibrary(
            app.state.blob_store.namespace("rpg-rules"), app.state.settings_store
        )
        app.state.rpg_books = SqlBooks(maker)
        # One rulebook block for the rules persona's chats and the keeper's prime of it.
        app.state.rpg_rules_prompt = RulesPrompt(app.state.rpg_books)
        app.state.drill_runner = DrillRunner(
            router=app.state.llm_router,
            store=app.state.drill_runs,
            search=web_searcher(app.state.searxng),
        )
        # The sci-fi RPG (docs/plans/SCIFI_RPG_PLAN.md): Jerv as GM, AI and owner seats. A game
        # waits on a drill (one long run at a time), and one a restart cut off while playing
        # starts again here.
        app.state.rpg_runner = RpgRunner(
            router=app.state.llm_router,
            store=app.state.rpg,
            campaigns=lambda: getattr(app.state, "rpg_campaigns", None),
            seat_links=lambda: getattr(app.state, "rpg_seat_links", None),
            busy=lambda: app.state.drill_runner.running is not None,
            rules=lambda: getattr(app.state, "rpg_rules", None),
            books=lambda: getattr(app.state, "rpg_books", None),
            pictures=lambda: app.state.rpg_pictures,
        )
        try:
            # A picture a restart cut off mid-render never lands; it says so instead of
            # showing "painting" forever.
            await app.state.rpg.fail_painting(
                SYSTEM_CTX, "The box restarted while this picture was painted."
            )
        except Exception:  # noqa: BLE001 — a stale picture must not block boot
            structlog.get_logger().warning("rpg.picture_sweep_failed", exc_info=True)
        try:
            # A render cut off by a restart re-attaches if the sidecar still has its job, or
            # says the box restarted, instead of showing "rendering" forever.
            await app.state.video_render.boot_sweep(SYSTEM_CTX)
        except Exception:  # noqa: BLE001 — a stale render must not block boot
            structlog.get_logger().warning("video.boot_sweep_failed", exc_info=True)
        try:
            await app.state.rpg_runner.resume_playing(SYSTEM_CTX)
        except Exception:  # noqa: BLE001 — a game that cannot resume must not block boot
            structlog.get_logger().warning("rpg.resume_failed", exc_info=True)
        # Set by the LAN watch when a watched device changes, so its device tasks run now
        # rather than at the next minute's tick.
        tasks_wake = asyncio.Event()
        tasks_loop_task = asyncio.create_task(
            run_tasks_loop(
                maker,
                app.state.task_repo,
                app.state.task_runner,
                # Yield the box to jmolt's night: defer owner tasks while the night hold is set.
                settings_store=app.state.settings_store,
                # The owner's own devices, whose arrivals and departures fire place tasks.
                subjects=app.state.device_repo.owner_device_subjects,
                wake=tasks_wake,
            )
        )
        # The devices the owner watches on the home Wi-Fi (docs/plans/LAN_DEVICES_PLAN.md).
        app.state.lan_devices = SqlLanDevices(maker)

        async def _lan_owner() -> SessionContext | None:
            pid = await owner_principal_id(maker)
            return (
                None
                if pid is None
                else SessionContext(principal_id=str(pid), principal_kind="owner")
            )

        def _lan_sidecar() -> LanwatchSidecar | None:
            car = lanwatch_sidecar.for_app(app.state, settings)
            return car if settings.lanwatch_url.strip() else None

        async def _lan_allowed(ctx: SessionContext, now: dt.datetime) -> bool:
            # The owner's location sharing switch, as the Tile listener's (and discover's).
            return await lan_watch.sharing_allows(app.state.location_app_source, ctx, now)

        # The 30 s round and the fast look at offline devices take turns on the sidecar; the
        # listener's sightings are applied under the same lock. The open Home network
        # screens hear each change and status change from `lan_events` (L5).
        lan_lock = asyncio.Lock()
        app.state.lan_events = LanEvents()
        lan_hearing = lan_watch.Hearing()

        def _lan_status(st: lan_watch.WatchStatus) -> None:
            app.state.lan_watch_status = st
            app.state.lan_events.status(st.state)

        lan_seen_task = asyncio.create_task(
            lan_watch.run_seen_loop(
                app.state.lan_devices,
                _lan_sidecar,
                _lan_owner,
                bus=app.state.notify_bus,
                timezone=app.state.settings_store.owner_timezone,
                lock=lan_lock,
                hearing=lan_hearing,
                allowed=_lan_allowed,
                on_changes=tasks_waker(tasks_wake),
                events=app.state.lan_events,
            )
        )
        lan_fast_task = asyncio.create_task(
            lan_watch.run_fast_loop(
                app.state.lan_devices,
                _lan_sidecar,
                _lan_owner,
                bus=app.state.notify_bus,
                timezone=app.state.settings_store.owner_timezone,
                lock=lan_lock,
                allowed=_lan_allowed,
                on_changes=tasks_waker(tasks_wake),
                pace=lan_hearing.fast_interval,
                events=app.state.lan_events,
            )
        )
        lan_watch_task = asyncio.create_task(
            lan_watch.run_loop(
                app.state.lan_devices,
                _lan_sidecar,
                _lan_owner,
                bus=app.state.notify_bus,
                timezone=app.state.settings_store.owner_timezone,
                allowed=_lan_allowed,
                on_changes=tasks_waker(tasks_wake),
                # Read by GET /api/lan-devices, so the screen can say the watch is failing.
                on_status=_lan_status,
                lock=lan_lock,
                events=app.state.lan_events,
            )
        )
        # The box updating itself at five when its Ops → Updates switch is on (box_updates).
        box_updates_task = asyncio.create_task(
            box_updates.run_loop(
                app.state.settings_store,
                lambda: getattr(app.state, "supervisor_client", None),
                sha=settings.git_sha,
                token=settings.supervisor_token,
            )
        )
        # jmolt's nightly autonomous run (docs/plans/JMOLT_PLAN.md): a dedicated loop that,
        # in the owner-local small-hours window, launches one jmolt turn onto a single-flight
        # DETACHED lane with a 1-hour watchdog — never awaited inline, so a long run can't
        # stall this loop. Skips when the global kill is on or jmolt is unregistered.
        app.state.jmolt_night_lane = SingleFlightLane()
        app.state.jmolt_night_runner = JmoltNightRunner(
            sessions=app.state.agent_sessions,
            runlog=app.state.agent_runlog,
            transcript=app.state.agent_transcript,
            executor=LoopTurnExecutor(app.state.llm_router, app.state.agent_registry),
            settings_store=app.state.settings_store,
            maker=maker,
            notify=app.state.notify_bus,
            # Reserve the box for the night: pin whatever local model jmolt is served from so
            # competing loads pause and gpt-oss is never evicted mid-hour (night hold).
            served_model_loader=app.state.llm_router.primary_local_served_model,
        )
        # jmolt's sanitized morning digest (W4): enumerates every logged action (M14) and
        # last night's staged writes, HTML-escaped/defanged/invisible-stripped before it
        # reaches the owner (M15). Runs on the nightly loop's clock, once per owner morning.
        app.state.jmolt_digest = JmoltDigest(
            maker=maker,
            settings_store=app.state.settings_store,
            notify=app.state.notify_bus,
        )
        jmolt_night_loop_task = asyncio.create_task(
            run_jmolt_night_loop(
                maker,
                app.state.jmolt_night_runner,
                app.state.settings_store,
                app.state.jmolt_night_lane,
                digest=app.state.jmolt_digest,
            )
        )
        # jmolt's daytime drip sweep: releases (when the switch is on) and publishes staged
        # writes through the day, solving verification challenges tool-free (M5), reconciling
        # before retry (M23), and stopping on the global kill (M6) or the verify-failure
        # streak (M11). Runs as a system loop; jmolt itself never publishes.
        app.state.jmolt_sweep = JmoltSweep(
            maker=maker,
            client=moltbook_client,
            router=app.state.llm_router,
            settings_store=app.state.settings_store,
            notify=app.state.notify_bus,
        )
        jmolt_sweep_loop_task = asyncio.create_task(run_jmolt_sweep_loop(app.state.jmolt_sweep))
        # The APRS heard log (APRS_CONTROL_PLAN.md P1). Idle and nearly free unless a
        # session is holding the tuner to LOG rather than listen; it exists as a loop
        # rather than a route because a log that only records while someone is looking
        # at it is not a log — the owner enables logging and drives away.
        # The command gate (P4) rides on the same drain: a frame is stored, then offered
        # to the owner's command tasks. Nothing heard reaches a model — the packet
        # contributes a word matched against the owner's own list and a code matched
        # against an HMAC, and the prompt that runs is the one the owner wrote.
        app.state.command_gate = CommandGate(
            maker,
            repo=app.state.task_repo,
            runner=app.state.task_runner,
            notify=app.state.notify_bus,
        )

        async def _offer_to_commands(row: dict[str, Any]) -> None:
            await app.state.command_gate.offer(heard_from_row(row))

        aprs_logger = AprsLog(
            maker=maker,
            base_url=settings.sdr_url,
            on_packet=_offer_to_commands,
        )
        # Held on app.state so the APRS tab can read `store_failures`: a heard log that
        # has silently stopped recording must be visible from the PWA, not only in a log
        # file on a box the owner cannot open a terminal on.
        app.state.aprs_logger = aprs_logger
        aprs_log_loop_task = asyncio.create_task(run_aprs_log_loop(aprs_logger))
        # The classifier sweep, on its own loop because the drain above stays attached for
        # as long as the owner is logging. It fills the derived columns on rows written
        # before they existed — and on any row a later classifier reads better.
        aprs_backfill_task = asyncio.create_task(run_aprs_backfill_loop(aprs_logger))
        # Minecraft play sessions (MINECRAFT_BEDROCK_PLAN §M1): drain the sidecar's
        # join/leave events into app.mc_player_sessions, so play time is recorded
        # whether or not the screen is open. A stopped server is a quiet no-op.
        minecraft_drain_task = asyncio.create_task(run_session_drain(SessionDrain(maker, settings)))
        # The travel log (§T1): position samples into trails and per-player fog of war,
        # recorded from now so the maps (M8) and timeline (M8a) have history to draw.
        minecraft_track_task = asyncio.create_task(run_track_drain(TrackDrain(maker, settings)))
        # The Minecraft bot's brain (MINECRAFT_BOT_PLAN.md §B2): a goal from the debug API is one
        # headless minecraft_bot turn on its own lane, one at a time, canceled at shutdown.
        app.state.bot_brain = BotBrain(
            maker,
            settings,
            sessions=app.state.agent_sessions,
            runlog=app.state.agent_runlog,
            transcript=app.state.agent_transcript,
            executor=bot_executor(app.state.llm_router, app.state.agent_registry),
            owner_principal_id=lambda: _owner_principal_id(maker),
            media=Media(maker, app.state.blob_store.namespace(TIMELAPSE_NAMESPACE)),
            atlas_blobs=app.state.blob_store.namespace(mc_textures.NAMESPACE),
        )
        # The in-game door (§M5/§P2): each `/jb:dave` question is a headless Minecraft_Dave
        # turn in the asker's own session, at player tier, answered by a private tellraw.
        minecraft_door_task = asyncio.create_task(
            run_dave_door(
                DaveDoor(
                    maker,
                    settings,
                    sessions=app.state.agent_sessions,
                    runlog=app.state.agent_runlog,
                    transcript=app.state.agent_transcript,
                    # A player is waiting in game, like a guided-intake visitor: the workshop
                    # slot, so a question neither evicts jerv's chat prefix nor queues
                    # behind scheduled tasks.
                    executor=LoopTurnExecutor(
                        app.state.llm_router,
                        app.state.agent_registry,
                        slot_role=SlotRole.WORKSHOP,
                    ),
                    owner_principal_id=lambda: _owner_principal_id(maker),
                    # The fast path (§M18) runs the same handlers a player's turn holds.
                    tools={
                        name: app.state.agent_registry.get(name).handler
                        for name in MINECRAFT_DAVE_INGAME_TOOLS
                        if name in app.state.agent_registry
                    },
                )
            )
        )
        # jmolt's integrity watch (W4): the tamper watch diffing the public profile against
        # the outbox ledger (M21) and account-state surfacing with auto-pause on suspension
        # (M22). A slow loop under a non-jmolt owner context; engages the kill (M6) + reverts
        # the switch (M7) on tamper/suspension, and never auto-answers a moderation event.
        app.state.jmolt_integrity = JmoltIntegrity(
            maker=maker,
            client=moltbook_client,
            settings_store=app.state.settings_store,
            notify=app.state.notify_bus,
        )
        jmolt_integrity_loop_task = asyncio.create_task(
            run_jmolt_integrity_loop(app.state.jmolt_integrity)
        )
        # Plan auto-continuation (JERV_PLANNING_TOOL_PLAN.md): the web-process sweep that
        # fires due plan continuations as headless answer-only jerv turns. Reuses the same
        # engine /chat and tasks use, and the live-turns registry (so it never stacks on a
        # live turn). Its own LoopTurnExecutor over the shared router + agent registry.
        in_chat_steps = InChatSteps(
            maker=maker,
            router=app.state.llm_router,
            sessions=app.state.agent_sessions,
            transcript=app.state.agent_transcript,
            blobs=app.state.blob_store,
            settings_store=app.state.settings_store,
            inline_videos=getattr(app.state, "inline_videos", None),
        )
        app.state.plan_continuation_runner = PlanContinuationRunner(
            maker=maker,
            executor=LoopTurnExecutor(
                app.state.llm_router, app.state.agent_registry, position=turn_position
            ),
            runlog=app.state.agent_runlog,
            transcript=app.state.agent_transcript,
            live_turns=app.state.live_turns,
            runs=app.state.run_bus,
            owner_principal_id=lambda: _owner_principal_id(maker),
            turn_starting=app.state.turn_starting,
            client_presence=app.state.plan_presence,
            max_concurrent=agent._MAX_CONCURRENT_TURNS,
            # Persists the continuation turn's context fill so the meter restores on reopen.
            sessions=app.state.agent_sessions,
            # Yield the box to jmolt's night: no background plan step while the night hold is set.
            settings_store=app.state.settings_store,
            # On Gufo a step runs inside its chat, so the owner's next message stays cached.
            in_chat=in_chat_steps,
        )
        plan_continuation_task = asyncio.create_task(
            run_plan_continuation_loop(app.state.plan_continuation_runner)
        )
        # jerv's timers and reminders: the phone notification when one comes due (the feed is
        # this process's bus), then a turn in its chat once no turn is running there.
        app.state.reminder_runner = ReminderRunner(
            repo=ReminderRepo(maker, app.state.agent_sessions),
            sessions=app.state.agent_sessions,
            executor=LoopTurnExecutor(
                app.state.llm_router, app.state.agent_registry, position=turn_position
            ),
            runlog=app.state.agent_runlog,
            transcript=app.state.agent_transcript,
            live_turns=app.state.live_turns,
            owner_principal_id=lambda: _owner_principal_id(maker),
            turn_starting=app.state.turn_starting,
            max_concurrent=agent._MAX_CONCURRENT_TURNS,
            notify=app.state.notify_bus,
            runs=app.state.run_bus,
            settings_store=app.state.settings_store,
            # Future tasks: one turn at a time box-wide, only with two places free.
            lane=FutureTaskLane(
                repo=FutureTaskLaneRepo(maker),
                sessions=app.state.agent_sessions,
                executor=LoopTurnExecutor(
                    app.state.llm_router, app.state.agent_registry, position=turn_position
                ),
                runlog=app.state.agent_runlog,
                transcript=app.state.agent_transcript,
                live_turns=app.state.live_turns,
                turn_starting=app.state.turn_starting,
                max_concurrent=agent._MAX_CONCURRENT_TURNS,
                task_holds_chat=app.state.task_runner.holds_chat,
                notify=app.state.notify_bus,
                runs=app.state.run_bus,
                settings_store=app.state.settings_store,
            ),
        )
        reminder_task = asyncio.create_task(run_reminder_loop(app.state.reminder_runner))
        # jerv light's hand-off (WATCH_APP_PLAN.md W1): a new jerv chat with the owner's words,
        # its turn run like a reminder's on the /chat engine and under the same live-turn cap.
        app.state.handoff_runner = HandoffRunner(
            sessions=app.state.agent_sessions,
            executor=LoopTurnExecutor(
                app.state.llm_router, app.state.agent_registry, position=turn_position
            ),
            runlog=app.state.agent_runlog,
            transcript=app.state.agent_transcript,
            live_turns=app.state.live_turns,
            max_concurrent=agent._MAX_CONCURRENT_TURNS,
            runs=app.state.run_bus,
            settings_store=app.state.settings_store,
        )
        # Camera motion (LAN_CAMERAS_PLAN.md W3b): a wake is a jerv turn in the Camera
        # alerts chat, run like a reminder's; the pipeline runs each camera trigger through
        # the zones and rules, and sends an aimed-away camera back to its watch view.
        app.state.camera_alert_runner = CameraAlertRunner(
            events=app.state.camera_motion_events,
            sessions=app.state.agent_sessions,
            executor=LoopTurnExecutor(
                app.state.llm_router, app.state.agent_registry, position=turn_position
            ),
            runlog=app.state.agent_runlog,
            transcript=app.state.agent_transcript,
            live_turns=app.state.live_turns,
            owner_principal_id=lambda: _owner_principal_id(maker),
            load_still=camera_still_loader(maker, app.state.blob_store),
            turn_starting=app.state.turn_starting,
            max_concurrent=agent._MAX_CONCURRENT_TURNS,
            notify=app.state.notify_bus,
            runs=app.state.run_bus,
            settings_store=app.state.settings_store,
            packages=app.state.camera_packages,
        )
        # Widget watches (WIDGETS_PLAN.md §6): due watches rerun their widgets with no turn, and
        # a wake gets Dave one narrowed turn the camera-alert way. Here, not in the worker:
        # the sandbox, the renderer, the notify bus and the live turns are this process's. Its
        # own runner shares the run lock with taps but fetches through the lane's per-host
        # throttle and short per-URL cache.
        watch_lane: WatchLane | None = None
        watch_task: asyncio.Task | None = None
        if app.state.widget_runner is not None:
            # Widget research helpers (WIDGET_HELPERS_PLAN.md §3): a sub-agent run in each
            # widget's helper chat, taking turns with future tasks, one at a time box-wide.
            future_lane = app.state.reminder_runner.lane
            research_runner = ResearchRunner(
                widgets=app.state.widgets,
                sessions=app.state.agent_sessions,
                executor=LoopTurnExecutor(
                    app.state.llm_router, app.state.agent_registry, position=turn_position
                ),
                runlog=app.state.agent_runlog,
                transcript=app.state.agent_transcript,
                router=app.state.llm_router,
                live_turns=app.state.live_turns,
                max_concurrent=agent._MAX_CONCURRENT_TURNS,
                settings_store=app.state.settings_store,
                tasks_running=lambda: future_lane is not None and future_lane.running,
                runs=app.state.run_bus,
                searcher=app.state.searxng,
                fetcher=app.state.web_fetcher,
            )
            if future_lane is not None:
                future_lane.also_busy = lambda: research_runner.running
            watch_lane = WatchLane(
                repo=app.state.watches,
                widgets=app.state.widgets,
                runner=WidgetRunner(
                    app.state.widgets,
                    SharedFetches(web_fetcher),
                    app.state.pysandbox,
                    app.state.htmlrender,
                    maker,
                    app.state.blob_store,
                    app.state.agent_image_repo,
                    attachments=app.state.turn_attachments,
                ),
                runlog=app.state.agent_runlog,
                owner_principal_id=lambda: _owner_principal_id(maker),
                notify=app.state.notify_bus,
                settings_store=app.state.settings_store,
                research=research_runner,
                wakes=WatchWakeRunner(
                    sessions=app.state.agent_sessions,
                    executor=LoopTurnExecutor(
                        app.state.llm_router, app.state.agent_registry, position=turn_position
                    ),
                    runlog=app.state.agent_runlog,
                    transcript=app.state.agent_transcript,
                    live_turns=app.state.live_turns,
                    owner_principal_id=lambda: _owner_principal_id(maker),
                    turn_starting=app.state.turn_starting,
                    max_concurrent=agent._MAX_CONCURRENT_TURNS,
                    runs=app.state.run_bus,
                    settings_store=app.state.settings_store,
                ),
            )
            watch_task = asyncio.create_task(run_widget_watch_loop(watch_lane))
        app.state.watch_lane = watch_lane
        # Package drop-offs (W3g): a person at a camera's door view opens a visit, and once
        # they have gone the before and after stills are compared and left for jerv's look.
        app.state.package_watch = PackageWatch(
            store=app.state.camera_packages,
            settings=app.state.camera_motion_settings,
            views=app.state.camera_views,
            zones=app.state.camera_zones,
            activity=app.state.camera_activity,
            cameras=lambda ctx: load_cameras(app.state.settings_store, ctx),
            camera_factory=lambda c: ThinginoCamera(c.host, c.user, c.password),
            keep_still=camera_still_keeper(maker, app.state.blob_store, app.state.agent_image_repo),
            load_still=camera_still_loader(maker, app.state.blob_store),
            detector=app.state.camera_detector,
            notify=app.state.notify_bus,
            on_check=app.state.camera_alert_runner.poke,
        )
        app.state.door_cast = DoorCast(app.state.cast_notices, app.state.camera_activity)

        # The door agent answering an alert (DOOR_TALK_PLAN.md A3b), once the conversation
        # service is up (it is made below, with camera audio).
        def _answer_door(
            ctx: SessionContext, camera: CameraConfig, event: MotionEvent, wait_s: float
        ) -> None:
            talks = getattr(app.state, "door_talks", None)
            if talks is not None:
                talks.answer_later(
                    ctx,
                    camera,
                    event_id=event.id,
                    started_by="sound" if event.source == "sound" else "motion",
                    wait_s=wait_s,
                )

        # A pan/tilt camera following what it sees from its watch view, and back (W3h).
        app.state.camera_follow = CameraFollow(
            settings=app.state.camera_motion_settings,
            views=app.state.camera_views,
            activity=app.state.camera_activity,
            camera_factory=lambda c: ThinginoCamera(c.host, c.user, c.password),
            detector=app.state.camera_detector,
            packages=app.state.package_watch,
        )
        app.state.motion_pipeline = MotionPipeline(
            settings=app.state.camera_motion_settings,
            zones=app.state.camera_zones,
            events=app.state.camera_motion_events,
            views=app.state.camera_views,
            activity=app.state.camera_activity,
            cameras=lambda ctx: load_cameras(app.state.settings_store, ctx),
            camera_factory=lambda c: ThinginoCamera(c.host, c.user, c.password),
            keep_still=camera_still_keeper(maker, app.state.blob_store, app.state.agent_image_repo),
            # YOLOX-nano in the rapidocr sidecar (W3f): the same pinned URL as OCR.
            detector=app.state.camera_detector,
            notify=app.state.notify_bus,
            timezone=app.state.settings_store.owner_timezone,
            on_wake=app.state.camera_alert_runner.poke,
            # A person at the door goes live on the TVs its Detection settings pick (W3e).
            on_hit=app.state.door_cast.on_hit,
            on_answer=_answer_door,
            packages=app.state.package_watch,
            follow=app.state.camera_follow,
        )
        # The box's own motion trigger (W3f): each armed camera's substream, read from the
        # camaudio relay and differenced. Only with the relay: the api never reads a camera's
        # video straight off it.
        camera_watch_task: asyncio.Task[None] | None = None
        camera_ear_task: asyncio.Task[None] | None = None
        if app.state.camera_audio is not None:
            camera_audio = app.state.camera_audio

            async def _video_url(camera: CameraConfig, again: bool) -> str:
                return await camera_audio.video_url(camera, again=again)

            app.state.motion_watcher = MotionWatcher(
                pipeline=app.state.motion_pipeline,
                settings=app.state.camera_motion_settings,
                zones=app.state.camera_zones,
                views=app.state.camera_views,
                cameras=lambda ctx: load_cameras(app.state.settings_store, ctx),
                video_url=_video_url,
                ctx=SYSTEM_CTX,
                packages=app.state.package_watch,
            )
            camera_watch_task = asyncio.create_task(run_watch_loop(app.state.motion_watcher))
            # The ear (DOOR_TALK_PLAN.md A2): a knock, a doorbell or speech at a camera whose
            # zones listen for one runs the same pipeline. Needs the box's sound tagger.
            if app.state.sound_tagger is not None:

                def _talking(camera_id: str) -> bool:
                    talks = getattr(app.state, "door_talks", None)
                    return talks is not None and talks.live_on(camera_id) is not None

                app.state.camera_ear = Ear(
                    pipeline=app.state.motion_pipeline,
                    microphone=camera_audio,
                    tagger=app.state.sound_tagger,
                    settings=app.state.camera_motion_settings,
                    zones=app.state.camera_zones,
                    views=app.state.camera_views,
                    cameras=lambda ctx: load_cameras(app.state.settings_store, ctx),
                    ctx=SYSTEM_CTX,
                    talking=_talking,
                )
                camera_ear_task = asyncio.create_task(run_ear_loop(app.state.camera_ear))
        camera_alert_task = asyncio.create_task(
            run_camera_alert_loop(app.state.camera_alert_runner)
        )
        camera_return_task = asyncio.create_task(
            run_return_loop(app.state.motion_pipeline, SYSTEM_CTX)
        )
        camera_package_task = asyncio.create_task(
            run_package_loop(app.state.package_watch, SYSTEM_CTX)
        )
        # Camera events, the stills of dropped motion, the camera log and camera stills,
        # each kept as long as its camera's detection settings say.
        camera_retention_task = asyncio.create_task(
            camera_retention_loop(
                maker, app.state.blob_store, SYSTEM_CTX, app.state.camera_motion_settings
            )
        )
        # Messages one chat sent another: a turn in the chat they went to, once it is free.
        app.state.relay_runner = RelayRunner(
            task_holds_chat=app.state.task_runner.holds_chat,
            relays=ChatRelays(maker),
            sessions=app.state.agent_sessions,
            executor=LoopTurnExecutor(
                app.state.llm_router, app.state.agent_registry, position=turn_position
            ),
            runlog=app.state.agent_runlog,
            transcript=app.state.agent_transcript,
            live_turns=app.state.live_turns,
            owner_principal_id=lambda: _owner_principal_id(maker),
            turn_starting=app.state.turn_starting,
            max_concurrent=agent._MAX_CONCURRENT_TURNS,
            runs=app.state.run_bus,
            settings_store=app.state.settings_store,
        )
        relay_task = asyncio.create_task(run_relay_loop(app.state.relay_runner))
        # The guided-intake reaper: abandons stale drafting intake sessions (§6), under the
        # full-owner system context so it can sweep every link's sessions.
        intake_reaper_task = asyncio.create_task(
            intake_reaper_loop(app.state.intake_repo, SYSTEM_CTX)
        )
        # Card uploads never made into a stack are freed a day on (CARD_VALUES_PLAN W4),
        # owner-wide so a blob another domain holds is never taken.
        card_upload_task = asyncio.create_task(
            card_upload_sweep_loop(maker, SYSTEM_CTX, app.state.blob_store)
        )
        # Voice-post retention: played messages age out after 30 days, unplayed ones never
        # (JPANEL_PLAN.md §5 — a message nobody has heard is the one thing that must not
        # evaporate). Needs the blob store as well as the database, because the audio is
        # content-addressed and only `blob_refs` can say whether the file is still somebody
        # else's too.
        # Every camera's go2rtc stream put again each minute (DOOR_TALK_PLAN.md A1), so a
        # restarted camaudio, or a camera just added, has its `cam_<id>` back for the cast
        # sidecar's live view as well as for jerv's audio tools.
        camera_audio_sync_task: asyncio.Task[None] | None = None
        # The conversation at the door (DOOR_TALK_PLAN.md §6): the door agent on the router,
        # the read-aloud voice, Parakeet, and the record of each one.
        app.state.door_talk_repo = DoorTalkRepo(maker)
        app.state.door_talks = None
        # A restart left nothing talking, with camera audio or without: any row still live
        # ends. A box whose database is not up yet keeps them until the next start.
        with suppress(Exception):
            door_owner = await owner_principal_id(maker)
            if door_owner is not None:
                await app.state.door_talk_repo.end_stale(
                    SessionContext(principal_id=door_owner, principal_kind="owner")
                )
        if app.state.camera_audio is not None:
            app.state.door_talks = DoorTalks(
                audio=app.state.camera_audio,
                repo=app.state.door_talk_repo,
                router=app.state.llm_router,
                speak=_owner_speak,
                stt=app.state.camera_stt,
                blobs=app.state.blob_store,
                notify=app.state.notify_bus,
            )

            async def _owner_cameras() -> list[CameraConfig]:
                owner_id = await owner_principal_id(maker)
                if owner_id is None:
                    return []
                ctx = SessionContext(principal_id=owner_id, principal_kind="owner")
                return await load_cameras(app.state.settings_store, ctx)

            camera_audio_sync_task = asyncio.create_task(
                camera_audio_sync_loop(app.state.camera_audio, _owner_cameras)
            )
        jpanel_retention_task = asyncio.create_task(
            jpanel_retention_loop(maker, app.state.blob_store, SYSTEM_CTX)
        )
        # A chat's own retention (the chat panel's Settings): archive or delete the chats whose
        # time ran out.
        chat_retention_task = asyncio.create_task(
            chat_retention_loop(
                app.state.agent_sessions,
                SYSTEM_CTX,
                getattr(app.state, "kept_artifacts", None),
                getattr(app.state, "chat_media", None),
            )
        )
        # The tool-use review (docs/reference/TOOL_USE_REVIEW.md) runs as workflow actions in
        # the worker; the web process keeps its repo for the debug reads and announces each
        # delivered weekly report, since only this process holds the notification feed.
        app.state.tool_review_repo = ToolReviewRepo(maker)
        tool_review_task = asyncio.create_task(
            run_announce_loop(maker, app.state.tool_review_repo, app.state.notify_bus)
        )
        # The outbox writer, its weekly prune, and a ping for each finished turn in a chat the
        # owner has written in (OWNER_NOTIFICATIONS_PLAN.md N1, N2).
        notify_tasks = [
            asyncio.create_task(app.state.notify_bus.run()),
            asyncio.create_task(prune_loop(app.state.notify_outbox)),
            asyncio.create_task(
                ReplyNotifier(
                    app.state.run_bus,
                    maker,
                    app.state.notify_bus,
                    lambda: owner_principal_id(maker),
                    enabled=app.state.settings_store.notify_replies,
                ).run()
            ),
        ]
        # JPet drives tick: advances the family wall-pet's needs on a clock, in the web
        # process (pure arithmetic, never the job queue → the pet takes second seat).
        # The broadcaster fans each tick/command state change out to the Wall + phone
        # Control screen over /api/pet/stream so both surfaces stay in sync.
        app.state.jpet_repo = SqlJpetRepo(maker)
        app.state.pet_broadcaster = PetBroadcaster()
        # Ephemeral JPet wall effects ("turn X <color>" / "make X bigger" / "be a dragon") —
        # in-memory only, never persisted, cleared when the wall reloads or on "reset everything"
        # (POST /internal/pet/effects/clear).
        app.state.pet_effects = {"colors": {}, "scales": {}, "pet_scale": 1.0, "pet_form": "robot"}
        # Bounds the on-box wall's voice listener (unauthenticated, LAN-only) so it can't flood
        # the local LLM: a burst of ~8 spoken commands, refilling ~1 every 2.5s.
        app.state.pet_say_rate_limiter = TokenBucket(capacity=8, refill_per_sec=0.4)
        # The official GrowBot repo's new body policies: one check every 12 hours through the
        # shared SSRF-guarded fetcher, one phone notification per new upstream version.
        app.state.growbot_upstream = UpstreamWatch(
            pin=lambda: read_pin(settings.growbot_patches_dir),
            fetch_feed=web_fetcher.fetch_feed,
            fetch_json=_growbot_compare_fetch(web_fetcher),
            site_pin=lambda: read_site_pin(settings.growbot_patches_dir),
            fetch_site=_growbot_site_fetch(web_fetcher),
            load=lambda: settings_store.get(SYSTEM_CTX, GROWBOT_UPSTREAM_KEY, None),
            save=lambda record: settings_store.upsert(SYSTEM_CTX, GROWBOT_UPSTREAM_KEY, record),
            notify=lambda title, body: _notify_heard(
                app.state.notify_bus,
                Notification(kind=GROWBOT_UPSTREAM_NOTIFY_KIND, title=title, body=body),
            ),
        )
        growbot_upstream_task = asyncio.create_task(run_upstream_loop(app.state.growbot_upstream))
        jpet_loop_task = asyncio.create_task(
            run_jpet_loop(
                maker,
                app.state.jpet_repo,
                domain=settings.jpet_domain,
                name=settings.jpet_name,
                interval=settings.jpet_tick_seconds,
                broadcaster=app.state.pet_broadcaster,
            )
        )
        # Re-stamp llama-swap.yaml with the operator's SAVED per-model context-window/slot
        # overrides BEFORE the warm keeper primes. A deploy's config re-stamp
        # (deploy/local-models-sync.sh → llama_swap_config._main) regenerates from the BASE
        # catalog and drops these overrides, so a model whose saved window exceeds its base
        # (Nemotron 3.5 Lightning: 500k over a 32k base) would otherwise reload at 32k and every
        # agent turn — whose own system+tools prefix is ~33k tokens — would overflow. Idempotent
        # and best-effort: a no-op when the config already matches, so a plain restart keeps its
        # warm model. Awaited (not detached) so the config is correct before the prime below.
        with suppress(Exception):
            await llm_settings_api.reconcile_gateway_windows_on_boot(
                settings, settings_store, app.state.local_gateway, SYSTEM_CTX
            )
        # Keep the interactive model (agent.turn, when it routes local) resident AND primed
        # so the first jerv message after a restart/update is instant, not a cold weight-load
        # + persona+tools prefill; jerv light's voice prefix (agent.voice_turn) rides along.
        # Nothing else does this on boot: schedule_restore only undoes same-process
        # displacements, and an on-demand load is bare. Detached + best-effort;
        # reconciles on boot and on an interval, so it also self-heals a gateway-only restart.
        # NB: WarmKeeper honors BOTH box reservations (code mode OR a jmolt night) via the
        # union, so during jmolt's hour it keeps gpt-oss primed and loads nothing else. The
        # residency coordinators below stay code-mode-only (option A) so an owner turn at 3am can
        # still load another local model — jmolt yields, WarmKeeper restores gpt-oss afterward.
        app.state.warm_keeper = WarmKeeper(
            gateway=app.state.local_gateway,
            registry=app.state.agent_registry,
            router=app.state.llm_router,
            hold_loader=lambda: settings_store.box_hold_names(SYSTEM_CTX),
            # The Traveller rules persona is primed with its rulebook, as its chats send it.
            persona_prompt=persona_prompts(
                router=app.state.llm_router,
                rules=getattr(app.state, "rpg_rules_prompt", None),
                owner_id=lambda: owner_principal_id(maker),
            ),
            # After an update the chats the owner replied in last are read again while it is idle.
            chats=ChatRereads(
                maker=maker,
                registry=app.state.agent_registry,
                steps=in_chat_steps,
                owner_id=lambda: owner_principal_id(maker),
            ),
        )
        warm_keeper_task = asyncio.create_task(app.state.warm_keeper.run())
        # Stopping a service is a synchronous `docker stop` on the supervisor — up to
        # the container's SIGTERM grace (ComfyUI's ~10 s) before it returns — so the
        # default 5 s httpx timeout would spuriously fail a stop that actually succeeds.
        app.state.supervisor_client = httpx.AsyncClient(
            base_url=settings.supervisor_url, timeout=30.0
        )
        # The engine switch runs in this process, so a restart ended any switch in flight:
        # reopen local admission, mark that switch interrupted, and release its supervisor
        # hold — otherwise every engine start and one-shot stays refused until it lapses.
        await engine_switch.reset_after_restart(
            settings_store,
            SYSTEM_CTX,
            engine_api.HttpSupervisor(app.state.supervisor_client, settings.supervisor_token),
        )

        # The box listening for the owner's Tiles (TILE_TRACKERS_PLAN.md T2): scan after
        # scan, standing aside while a ring holds the radio, idle until a Tile is linked or
        # while the location switch is off. Built here because it scans through the
        # supervisor client above.
        async def _tile_owner() -> SessionContext | None:
            pid = await owner_principal_id(maker)
            return None if pid is None else SessionContext(principal_id=pid, principal_kind="owner")

        async def _tile_allowed(ctx: SessionContext, now: dt.datetime) -> bool:
            return (await app.state.location_app_source.sharing(ctx, now)).allows(now)

        tile_listener_task = asyncio.create_task(
            run_tile_listener_loop(
                BoxListener(
                    store=settings_store,
                    sightings=app.state.tile_sightings,
                    supervisor=lambda: app.state.supervisor_client,
                    token=settings.supervisor_token,
                    owner_ctx=_tile_owner,
                    allowed=_tile_allowed,
                    spot=lambda ctx: home_spot(maker, ctx),
                    paused=lambda: app.state.tile_ringer.busy() or app.state.tile_radio_hold.held(),
                )
            )
        )
        coder_tasks = _start_coder_tasks(app, settings, api_reservations)
        yield
        await app.state.live_hub.close()
        await app.state.remote_turns.close()
        # Drained, so a tick inside `record` never opens a session on a disposed engine.
        tile_listener_task.cancel()
        with suppress(asyncio.TimeoutError):
            await asyncio.wait_for(
                asyncio.gather(tile_listener_task, return_exceptions=True), timeout=5.0
            )
        for coder_task in coder_tasks:
            coder_task.cancel()
        coder_web = getattr(app.state, "coder_web", None)
        if coder_web is not None:
            await coder_web.fetcher.aclose()
        # Finalize a recording that is still running, before anything else is torn down.
        # An Ops → Update while the tape deck is going would otherwise take the clip's
        # spool file with the container — and an interrupted recording is still a
        # recording (docs/plans/SDR_RECORDING_PLAN.md §2). Bounded, and here rather than
        # further down because writing its row needs the pool still alive.
        sdr_recorder = getattr(app.state, "sdr_recorder", None)
        if sdr_recorder is not None:
            with suppress(asyncio.TimeoutError):
                await asyncio.wait_for(sdr_recorder.stop(), timeout=SDR_FINALIZE_TIMEOUT_S)
        # Cancel AND drain, like every sibling below. The keeper can be inside a
        # `save_slot` POST — a multi-GB write with a ≥180 s client timeout — and llama-server
        # writes that file at its final, trusted name with no tmp+rename. A cancel landing
        # there leaves a truncated file the store will later trust into a failed restore, and
        # only a bounded wait gives the save a chance to finish or fail cleanly. It also keeps
        # a late `box_events.record` from opening a session on an engine already disposed.
        warm_keeper_task.cancel()
        with suppress(asyncio.TimeoutError):
            await asyncio.wait_for(
                asyncio.gather(warm_keeper_task, return_exceptions=True), timeout=10.0
            )
        client_ip_task.cancel()
        unroled_task.cancel()
        tasks_loop_task.cancel()
        box_updates_task.cancel()
        # Drained like the Tile listener: a check must not open a session on a disposed engine.
        lan_watch_task.cancel()
        lan_fast_task.cancel()
        lan_seen_task.cancel()
        with suppress(asyncio.TimeoutError):
            await asyncio.wait_for(
                asyncio.gather(
                    lan_watch_task, lan_fast_task, lan_seen_task, return_exceptions=True
                ),
                timeout=5.0,
            )
        await app.state.drill_runner.shutdown()
        await app.state.rpg_runner.shutdown()
        await app.state.video_render.close()
        await app.state.map_places_loader.stop()
        if (music_renders := getattr(app.state, "music_renders", None)) is not None:
            await music_renders.close()
        if (narration_jobs := getattr(app.state, "narration_jobs", None)) is not None:
            await narration_jobs.close()
        jmolt_night_loop_task.cancel()
        jmolt_sweep_loop_task.cancel()
        aprs_log_loop_task.cancel()
        aprs_backfill_task.cancel()
        minecraft_drain_task.cancel()
        minecraft_track_task.cancel()
        minecraft_door_task.cancel()
        app.state.bot_brain.cancel()
        jmolt_integrity_loop_task.cancel()
        await app.state.jmolt_night_lane.drain()
        plan_continuation_task.cancel()
        intake_reaper_task.cancel()
        card_upload_task.cancel()
        jpanel_retention_task.cancel()
        if camera_audio_sync_task is not None:
            camera_audio_sync_task.cancel()
        if app.state.door_talks is not None:
            await app.state.door_talks.close()
        chat_retention_task.cancel()
        tool_review_task.cancel()
        theme_painter_task.cancel()
        reminder_task.cancel()
        await app.state.reminder_runner.drain()
        if watch_task is not None and watch_lane is not None:
            watch_task.cancel()
            await watch_lane.drain()
        camera_alert_task.cancel()
        camera_return_task.cancel()
        camera_package_task.cancel()
        if camera_watch_task is not None:
            camera_watch_task.cancel()
            # Its finally stops every ffmpeg and in-flight pipeline run, and a run writes
            # through the pool, so it must finish before the engine is disposed below.
            with suppress(asyncio.TimeoutError):
                await asyncio.wait_for(
                    asyncio.gather(camera_watch_task, return_exceptions=True), timeout=5.0
                )
        if camera_ear_task is not None:
            camera_ear_task.cancel()
            with suppress(asyncio.TimeoutError):
                await asyncio.wait_for(
                    asyncio.gather(camera_ear_task, return_exceptions=True), timeout=5.0
                )
        camera_retention_task.cancel()
        # After the watcher: no new visit can start. The cast's own time takes it down.
        with suppress(asyncio.TimeoutError):
            await asyncio.wait_for(app.state.door_cast.aclose(), timeout=5.0)
        with suppress(asyncio.TimeoutError):
            await asyncio.wait_for(app.state.camera_follow.stop(), timeout=5.0)
        await app.state.camera_alert_runner.drain()
        await app.state.handoff_runner.drain()
        relay_task.cancel()
        await app.state.relay_runner.drain()
        # After the drains, which can still publish: a stopped writer sends straight out.
        for task in notify_tasks:
            task.cancel()
        # A second app in one process (the tests) must not ping this one's bus.
        stranded_reaper_task.cancel()
        if vitals_sampler_task is not None:
            vitals_sampler_task.cancel()
        meter = getattr(app.state, "prefill_meter", None)
        if meter is not None:
            await meter.aclose()
        jpet_loop_task.cancel()
        growbot_upstream_task.cancel()
        # Stop any chat turns still running detached from a (now-gone) SSE response, so
        # shutdown doesn't strand them; each closes via its own CancelledError path. AWAIT
        # their tasks (bounded) before disposing the engine: their cancel-cleanup runs the
        # run-log close inline, which opens a fresh pooled session — so the pool must
        # outlive it, or the close races a dead engine and strands the run in 'running'.
        # A Coder turn is DETACHED, never canceled: it goes on in its sandbox, and the next
        # api process reattaches to it (CODER_SESSIONS_PLAN §3 step 7).
        coder_runner = getattr(app.state, "coder_runner", None)
        tasks = coder_runner.detach_all() if coder_runner is not None else []
        live_turns = [lt for lt in app.state.live_turns.values() if not isinstance(lt, CoderTurn)]
        for lt in live_turns:
            lt.cancel()
        tasks += [lt.task for lt in live_turns if getattr(lt, "task", None) is not None]
        # A bot goal canceled above stops its verb and closes its run row in its own cleanup,
        # which needs the engine too (MINECRAFT_BOT_PLAN.md §B2).
        if app.state.bot_brain.task is not None:
            tasks.append(app.state.bot_brain.task)
        if tasks:
            with suppress(asyncio.TimeoutError):
                await asyncio.wait_for(asyncio.gather(*tasks, return_exceptions=True), timeout=10.0)
        await app.state.supervisor_client.aclose()
        if image_gen_client is not None:
            await image_gen_client.aclose()
        # Unwire the box-event writer BEFORE the engine goes: it is a module global, so a
        # late narration (a load canceled during shutdown) would otherwise open a session
        # on a disposed engine.
        box_events.reset()
        model_calls.reset()
        # The last lines before an update are the ones most likely to be asked about.
        phone_trail.configure(None)
        with suppress(Exception):
            await asyncio.wait_for(app.state.phone_trail.settled(), timeout=5.0)
        # The last couple of seconds of outside calls are still buffered; land them first.
        await external_calls.close()
        await engine.dispose()

    app = FastAPI(title="JBrain", lifespan=lifespan)
    app.state.settings = settings
    app.state.internal_secrets = FsInternalSecrets(settings.internal_secrets_dir)
    app.state.enroll_secrets = FsInternalSecrets(settings.enroll_secrets_dir)
    app.state.growbot_secrets = FsInternalSecrets(settings.growbot_secrets_dir)
    app.state.jcontrol_secrets = FsInternalSecrets(settings.jcontrol_secrets_dir)
    app.state.lanwatch_secrets = FsInternalSecrets(settings.lanwatch_secrets_dir)
    app.state.camaudio_secrets = FsInternalSecrets(settings.camaudio_secrets_dir)
    # In memory only: the enrollment code is never written anywhere (owner_tunnel/enrollment.py).
    app.state.owner_enrollment = EnrollmentWindow()
    # The enroll route is unauthenticated until the MAC checks: ~10 tries a burst per source.
    app.state.owner_enroll_rate_limiter = TokenBucket(capacity=10, refill_per_sec=0.1)
    # The owner app's pipes from away (api/owner_tunnel.py): one a connection, so a page load
    # opens a handful, and how many each phone holds now.
    app.state.owner_tunnel_rate_limiter = TokenBucket(capacity=120, refill_per_sec=2.0)
    app.state.owner_tunnels_open = {}
    app.state.owner_tunnel_nonces = owner_tunnel.Nonces()
    # Per-IP bound on the public JShare reads (api/jshare_public.py): one zipped site's page
    # load asks for every script, style and picture it has at once.
    app.state.jshare_rate_limiter = TokenBucket(capacity=400, refill_per_sec=40.0)
    # A live, process-local feed of debug-console activity so the web console can
    # show every /api/debug/* call as it lands — including ones run from outside
    # that browser tab. Only the verb/route/outcome are kept (no bodies).
    app.state.debug_activity = DebugActivity()
    # Mojang's release-notes listing, cached hourly (minecraft/changelog.py).
    app.state.minecraft_changelog = MinecraftChangelog()
    # In-memory async-completion jobs (slow models behind a short proxy timeout):
    # job_id -> {status, result, error}, plus the live task refs so they aren't GC'd.
    app.state.debug_jobs = {}
    # The one in-process GrowBot flash job (api/growbot_flash.py).
    app.state.growbot_flash = growbot_flash.FlashState()
    app.state.debug_job_tasks = set()
    # Live Coder model tokens (only the smoke's in C1), by digest; one uvicorn worker.
    app.state.coder_registry = CoderRegistry()

    if settings.debug_access_enabled:

        @app.middleware("http")
        async def _record_debug_activity(request: Request, call_next: Any) -> Any:
            response = await call_next(request)
            path = request.url.path
            # Skip the high-frequency poll endpoints so the feed doesn't record its
            # own reads (the activity feed and the job-status polling).
            if (
                path.startswith("/api/debug/")
                and not path.startswith("/api/debug/activity")
                and not path.startswith("/api/debug/jobs")
            ):
                # The handler stashes a short command summary (SQL/prompt/...) on
                # request.state; scope["state"] is shared, so it is readable here.
                app.state.debug_activity.record(
                    method=request.method,
                    path=path,
                    status=response.status_code,
                    client=request.headers.get("x-debug-client", ""),
                    detail=getattr(request.state, "debug_detail", ""),
                )
            # Set only once the bearer authenticated, so a failed-auth response never
            # gains these; an authenticated route's own 4xx still does.
            expiry = getattr(request.state, "debug_token_expiry", None)
            if expiry is not None:
                response.headers.update(debug_expiry.expiry_headers(expiry))
            return response

    # Every owner-site /api request and socket must come from an enrolled, unrevoked phone
    # (owner_tunnel/guard.py). Inside the same-site guard, outside every route.
    app.add_middleware(OwnerDeviceGuard)
    # Added last so it is outermost: a forged request is refused before any route,
    # middleware or WebSocket handler runs (api/same_site.py).
    app.add_middleware(SameSiteGuard)

    app.include_router(health.router, prefix="/api")
    app.include_router(agent.router, prefix="/api")
    app.include_router(analysis.router, prefix="/api")
    app.include_router(appointments_api.router, prefix="/api")
    app.include_router(auth.router, prefix="/api")
    app.include_router(brain.router, prefix="/api")
    app.include_router(chat_attachments.sessions_router, prefix="/api")
    app.include_router(chat_attachments.router, prefix="/api")
    app.include_router(chat_attachments.capabilities_router, prefix="/api")
    # Owner mint/list/revoke is always available (owner-gated; mint itself refuses
    # when the flag is off). The debug SURFACE mounts only when enabled, so a stock
    # deploy exposes no /api/debug/* routes at all.
    app.include_router(debug_tokens.router, prefix="/api")
    if settings.debug_access_enabled:
        app.include_router(debug.router, prefix="/api")
        app.include_router(debug_minecraft.router, prefix="/api")
        app.include_router(debug_image.router, prefix="/api")
        app.include_router(debug_tts.router, prefix="/api")
        app.include_router(debug_video.router, prefix="/api")
        app.include_router(debug_puppets.router, prefix="/api")
        app.include_router(debug_jlaunch.router, prefix="/api")
        app.include_router(debug_toolreview.router, prefix="/api")
        app.include_router(debug_cast.router, prefix="/api")
        app.include_router(debug_lanwatch.router, prefix="/api")
        app.include_router(debug_chat_relays.router, prefix="/api")
        app.include_router(debug_tracker.router, prefix="/api")
        app.include_router(debug_widgets.router, prefix="/api")
        app.include_router(home_network.debug_router, prefix="/api")
        app.include_router(jcontrol_api.debug_router, prefix="/api")
        app.include_router(camera_audio_api.debug_router, prefix="/api")
        app.include_router(door_talk_api.debug_router, prefix="/api")
        app.include_router(cast_notices.debug_router, prefix="/api")
        app.include_router(debug_panel.router, prefix="/api")
        app.include_router(panel_agent.debug_router, prefix="/api")
        app.include_router(panel_notice.debug_router, prefix="/api")
        app.include_router(growbot.debug_router, prefix="/api")
        app.include_router(growbot_body.debug_router, prefix="/api")
        app.include_router(growbot_policies.debug_router, prefix="/api")
        app.include_router(growbot_personas.debug_router, prefix="/api")
        app.include_router(growbot_upstream.debug_router, prefix="/api")
        app.include_router(growbot_flash.debug_router, prefix="/api")
        app.include_router(growbot_calls.debug_router, prefix="/api")
        app.include_router(growbot_brainlog.debug_router, prefix="/api")
        app.include_router(growbot_bodytests.debug_router, prefix="/api")
        app.include_router(growbot_voices.debug_router, prefix="/api")
        app.include_router(growbot_dream_art.debug_router, prefix="/api")
        app.include_router(drills_api.debug_router, prefix="/api")
        app.include_router(rpg_games_api.debug_router, prefix="/api")
        app.include_router(rpg_pictures_api.debug_router, prefix="/api")
        app.include_router(rpg_voice_api.debug_router, prefix="/api")
        app.include_router(rpg_campaigns_api.debug_router, prefix="/api")
        app.include_router(rpg_traveller_api.debug_router, prefix="/api")
        app.include_router(rpg_traveller_creation_api.debug_router, prefix="/api")
        app.include_router(rpg_characters_api.debug_router, prefix="/api")
        app.include_router(rpg_snapshots_api.debug_router, prefix="/api")
    app.include_router(devices.router, prefix="/api")
    app.include_router(owner_devices.router, prefix="/api")
    app.include_router(owner_tunnel.router, prefix="/api")
    app.include_router(endpoint_api.router, prefix="/api")
    # The desk panel's reach into the real agents: the owner's switch and the siblings list.
    app.include_router(panel_agent.router, prefix="/api")
    app.include_router(watch_talk.router, prefix="/api")
    # Its conversation switcher (0.0.15): Recent, switch, and a switched thread's last words.
    app.include_router(panel_convo.router, prefix="/api")
    # Its voice post with the twins' panels (0.0.16): a thread, play, played, send.
    app.include_router(panel_messages.router, prefix="/api")
    # The desk panel's alarms: the PWA's editor and the panel's own sync and switch.
    app.include_router(panel_alarms.router, prefix="/api")
    # Its settings from the PWA (0.0.21): asked for here, taken by the panel, reported back.
    app.include_router(panel_settings.router, prefix="/api")
    # The panel's half of the debug relay. Mounted with or without debug access: with it
    # off only the owner's looks below can queue a request, and those only read the panel.
    app.include_router(panel_debug.router, prefix="/api")
    # Ops → Panels' Snapshot and Screenshot: the owner's cookie, whatever the debug flag says.
    app.include_router(debug_panel.owner_router, prefix="/api")
    # Notices on the desk panel: the owner's send/read and the panel's collect/answer.
    app.include_router(panel_notice.router, prefix="/api")
    app.include_router(panel_notice.panel_router, prefix="/api")
    # Notices on the house's Chromecast TVs (JPANEL_CAST_PLAN K1): the owner's TVs, send, Sent.
    app.include_router(cast_notices.router, prefix="/api")
    # The house's DNS (HOME_DNS_PLAN): what AdGuard blocked, and which device asked.
    app.include_router(home_network.router, prefix="/api")
    app.include_router(lan_devices_api.router, prefix="/api")
    app.include_router(jcontrol_api.router, prefix="/api")
    # The owner's Minecraft screen (MINECRAFT_BEDROCK_PLAN §M1). Owner-gated; a box
    # whose sidecar is stopped or unconfigured answers with that state, not a 500.
    app.include_router(minecraft_api.router, prefix="/api")
    app.include_router(engine_api.router, prefix="/api")
    app.include_router(jpanel_api.router, prefix="/api")
    app.include_router(dictate_api.router, prefix="/api")
    app.include_router(keyboard_api.router, prefix="/api")
    app.include_router(client_frames_api.router, prefix="/api")
    app.include_router(panel_ws_api.router, prefix="/api")
    app.include_router(feed.router, prefix="/api")
    app.include_router(growbot.router, prefix="/api")
    app.include_router(growbot_body.router, prefix="/api")
    app.include_router(growbot_policies.router, prefix="/api")
    app.include_router(growbot_personas.router, prefix="/api")
    app.include_router(growbot_upstream.router, prefix="/api")
    # Flashing a robot from the PWA, its status card and revoke (GROWBOT_PLAN §3, G2).
    app.include_router(growbot_flash.router, prefix="/api")
    app.include_router(growbot_brainlog.router, prefix="/api")
    app.include_router(growbot_bodytests.router, prefix="/api")
    app.include_router(growbot_voices.router, prefix="/api")
    app.include_router(drills_api.router, prefix="/api")
    app.include_router(rpg_games_api.router, prefix="/api")
    app.include_router(rpg_pictures_api.router, prefix="/api")
    app.include_router(rpg_voice_api.router, prefix="/api")
    app.include_router(rpg_campaigns_api.router, prefix="/api")
    app.include_router(rpg_traveller_api.router, prefix="/api")
    app.include_router(rpg_traveller_creation_api.router, prefix="/api")
    app.include_router(rpg_characters_api.router, prefix="/api")
    app.include_router(rpg_snapshots_api.router, prefix="/api")
    app.include_router(rpg_seat_links_api.router, prefix="/api")
    # A seat link's guest: public, no owner dependency; the token is the credential.
    app.include_router(rpg_seat_links_api.public_router, prefix="/api")
    # The box's LAN root as a download, so a phone can trust jbrain.local with no terminal.
    app.include_router(lan_ca.router, prefix="/api")
    app.include_router(images.generated_router, prefix="/api")
    # The gallery list reads existing rows, so it is always available. The direct
    # generate/edit render endpoints mount only when image hosting is configured —
    # an unconfigured box 404s them (graceful degrade, mirroring the tool omission).
    app.include_router(images_render.list_router, prefix="/api")
    # The prompt help needs only a model, so it mounts with or without ComfyUI.
    app.include_router(image_assist.router, prefix="/api")
    if settings.comfyui_url:
        app.include_router(images_render.router, prefix="/api")
    # The Music launcher: the library always, the render only where ComfyUI is configured.
    app.include_router(music_render.list_router, prefix="/api")
    app.include_router(videos.router, prefix="/api")
    app.include_router(music_assist.router, prefix="/api")
    if settings.comfyui_url:
        app.include_router(music_render.router, prefix="/api")
    app.include_router(image_settings_api.router, prefix="/api")
    # Public, unauthenticated setup-script delivery (irm .../install/grok.ps1 | iex).
    # Carries no secrets; the script prompts for the access token at runtime.
    app.include_router(install.router, prefix="/api")
    # Guided-intake share links (docs/archive/GUIDED_INTAKE_PLAN.md). Owner management is
    # owner-gated; /intake/redeem is public (the secret is the credential).
    app.include_router(intake.router, prefix="/api")
    # A Coder sandbox's model and MCP calls, through its gateway only (peer-checked to
    # `coder_core`, token-authed, and 404'd by Caddy from outside).
    app.include_router(coder_llm_route.router, prefix="/api")
    app.include_router(coder_mcp_route.router, prefix="/api")
    # The owner's Coder sessions (cookie-authed, owner-only) and their terminal socket.
    app.include_router(coder_routes.router, prefix="/api")
    app.include_router(coder_pty.router, prefix="/api")
    app.include_router(coder_vnc.router, prefix="/api")
    app.include_router(coder_preview.router, prefix="/api")
    app.include_router(coder_preview.host_router)
    # The job launcher: owner REST proxy + run mirror + share mint, the owner terminal WS,
    # and the public results/download surface (no owner dep). All owner-gated except the
    # public jlaunch_share reads, which are token-in-path + rate-limited + noindex.
    app.include_router(jlaunch.router, prefix="/api")
    app.include_router(jlaunch_terminal.router, prefix="/api")
    app.include_router(jlaunch_share.router, prefix="/api")
    # JShare: the owner publishes files (owner-only) and anyone with a link reads one at
    # /s/<slug>/ — at the root, not under /api, so a zipped site's relative links stay in its
    # folder. Public reads are slug-in-path, RLS-pinned, rate-limited and sandboxed.
    app.include_router(jshare.router, prefix="/api")
    app.include_router(jshare_public.router)
    # The public map-share reads (token-in-path, rate-limited, noindex, read-only).
    app.include_router(minecraft_share.router, prefix="/api")
    app.include_router(external_llm.router, prefix="/api")
    app.include_router(lists_api.router, prefix="/api")
    app.include_router(pet_api.router, prefix="/api")
    app.include_router(llm_settings_api.router, prefix="/api")
    app.include_router(locations.router, prefix="/api")
    # The phone's own location routes answer only to the owner site's guard; the owner's
    # sharing switch takes an owner session (api/location_app.py).
    app.include_router(location_app.phone_router, prefix="/api")
    app.include_router(location_app.owner_router, prefix="/api")
    # The phone's own trail, as its location routes: only past the owner site's guard.
    app.include_router(phone_logs.router, prefix="/api")
    # The phone's home-screen widgets, likewise.
    app.include_router(phone_widgets.router, prefix="/api")
    # The MQTT broker's go-auth HTTP backend calls these on the internal network
    # only — NOT under /api (Caddy never routes /internal off-box) — with its own token.
    app.include_router(mqtt.router, prefix="/internal")
    # The on-box wall display drives the pet here (internal network only, wall-token-gated;
    # safe 'general' domain) — never off-box via Caddy.
    app.include_router(pet_api.internal_router, prefix="/internal")
    app.include_router(camera_audio_api.internal_router, prefix="/internal")
    app.include_router(owner_devices.internal_router, prefix="/internal")
    # The GrowBot sidecar's ticket and key checks and its model lane, on its own token.
    app.include_router(growbot.internal_router, prefix="/internal")
    app.include_router(growbot_body.internal_router, prefix="/internal")
    app.include_router(growbot_policies.internal_router, prefix="/internal")
    app.include_router(growbot_personas.internal_router, prefix="/internal")
    app.include_router(growbot_dream_art.internal_router, prefix="/internal")
    app.include_router(growbot_brain.internal_router, prefix="/internal")
    app.include_router(growbot_llm.router, prefix="/internal")
    app.include_router(growbot_calls.internal_router, prefix="/internal")
    app.include_router(growbot_brainlog.internal_router, prefix="/internal")
    app.include_router(growbot_bodytests.internal_router, prefix="/internal")
    app.include_router(growbot_voices.internal_router, prefix="/internal")
    # The worker's pre-load gateway-config re-stamp (internal network only, bearer-gated;
    # jbrain.llm.gateway_regen says why the worker cannot write the config itself).
    app.include_router(llm_internal.router, prefix="/internal")
    app.include_router(notes.router, prefix="/api")
    app.include_router(food.router, prefix="/api")
    app.include_router(medical_refs_api.router, prefix="/api")
    app.include_router(cards_api.router, prefix="/api")
    app.include_router(puppets_api.router, prefix="/api")
    app.include_router(notifications.router, prefix="/api")
    app.include_router(ops.router, prefix="/api")
    # Before nothing: /ops/updates is its own prefix, no ops route shadows it.
    app.include_router(updates.router, prefix="/api")
    app.include_router(owntracks.router, prefix="/api")
    app.include_router(pairing.router, prefix="/api")
    app.include_router(plans.router, prefix="/api")
    app.include_router(proposals.router, prefix="/api")
    app.include_router(research_library.router, prefix="/api")
    app.include_router(research_share.router, prefix="/api")
    # The public chat-share reads (token-in-path, rate-limited, noindex, read-only).
    app.include_router(chat_share.router, prefix="/api")
    app.include_router(runs.router, prefix="/api")
    app.include_router(sdr.router, prefix="/api")
    app.include_router(search.router, prefix="/api")
    app.include_router(sessions.router, prefix="/api")
    app.include_router(future_tasks_api.router, prefix="/api")
    app.include_router(widgets_api.router, prefix="/api")
    app.include_router(widgets_api.cards, prefix="/api")
    app.include_router(widgets_api.watches, prefix="/api")
    app.include_router(widgets_api.standing, prefix="/api")
    app.include_router(widget_library_api.router, prefix="/api")
    # The public widget-share reads and redraw (token-in-path, rate-limited, noindex).
    app.include_router(widget_share_api.router, prefix="/api")
    app.include_router(shared_pads_api.router, prefix="/api")
    app.include_router(chat_search_api.sessions_router, prefix="/api")
    app.include_router(chat_search_api.router, prefix="/api")
    app.include_router(kept_api.router, prefix="/api")
    app.include_router(chat_relays_api.router, prefix="/api")
    app.include_router(settings_api.router, prefix="/api")
    app.include_router(themes_api.router, prefix="/api")
    app.include_router(gmail_settings_api.router, prefix="/api")
    app.include_router(gmail_settings_api.callback_router, prefix="/api")
    app.include_router(tavily_settings_api.router, prefix="/api")
    app.include_router(brave_settings_api.router, prefix="/api")
    app.include_router(reddit_settings_api.router, prefix="/api")
    app.include_router(card_prices_settings_api.router, prefix="/api")
    app.include_router(tile_settings_api.router, prefix="/api")
    app.include_router(camera_settings_api.router, prefix="/api")
    app.include_router(camera_audio_api.router, prefix="/api")
    app.include_router(door_talk_api.router, prefix="/api")
    # A camera's live picture on a TV (LAN_CAMERAS_PLAN.md W3d), over the cast service.
    app.include_router(camera_cast_api.router, prefix="/api")
    app.include_router(cameras_api.router, prefix="/api")
    app.include_router(camera_motion_api.router, prefix="/api")
    app.include_router(camera_motion_api.hook_router, prefix="/api")
    app.include_router(moltbook_settings_api.router, prefix="/api")
    app.include_router(tasks_api.router, prefix="/api")
    app.include_router(task_attachments_api.router, prefix="/api")
    app.include_router(tiles.router, prefix="/api")
    app.include_router(map_places_api.router, prefix="/api")
    app.include_router(wiki.router, prefix="/api")
    return app


app = create_app()
