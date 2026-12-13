"""Authenticated loopback HTTP API for the Familiar launcher."""

import asyncio
import json
import logging
import os
import re
import secrets
import time
import tomllib
from collections.abc import AsyncIterator
from contextlib import aclosing, suppress
from dataclasses import asdict, replace
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

from aiohttp import web

from familiar.audio.player import Player
from familiar.backends.local.client import DEFAULTS, make_client, validate
from familiar.config import (
    USER_CONFIG,
    AppConfig,
    BackendConfig,
    find_config_path,
    load_config,
    ptt_bindings,
)
from familiar.config_writer import save_ptt
from familiar.fallback import close_backend
from familiar.interfaces import (
    AudioChunk,
    ConfigError,
    GuiPanel,
    Message,
    PanelError,
    PluginError,
    read_user_data,
    save_user_data,
)
from familiar.persona import (
    BUILTIN_PERSONAS_DIR,
    TRUTHFULNESS_RULES,
    Persona,
    languages,
    list_personas,
    load_persona,
    persona_directories,
    validate_id,
    validate_language,
    validate_persona,
)
from familiar.plugins import available, gui_panels, load, load_class
from familiar.ptt.key import key_label, validate_key_settings
from familiar.ptt.setup import detect, detectable_kinds
from familiar.session_settings import (
    VERSION as SESSION_VERSION,
)
from familiar.session_settings import (
    SessionError,
    SessionSettings,
    default_seats,
)
from familiar.session_settings import default_path as default_session_path
from familiar.session_settings import load as load_session
from familiar.session_settings import save as save_session
from familiar.session_settings import validate as validate_session
from familiar.speech import patient_speech, prepare_speech, speakable

from .personas import save_persona
from .session import SessionConflictError, SessionManager


def sanitize_draft_voices(persona: dict) -> dict:
    """An LLM cannot know the user's voice library: keep only real Gemini voice names and leave
    ElevenLabs empty for the user to pick (drafts once invented ElevenLabs ids)."""
    languages = persona.get("languages")
    if not isinstance(languages, dict) or not languages:
        languages = {"en": {}}
    cleaned = {}
    for language, settings in languages.items():
        voices = settings.get("voices", {}) if isinstance(settings, dict) else {}
        gemini = voices.get("gemini") if isinstance(voices, dict) else None
        cleaned[language] = {
            "voices": {
                "gemini": gemini if gemini in GEMINI_VOICES else "Kore",
                "elevenlabs": None,
            }
        }
    return {**persona, "languages": cleaned}


GEMINI_VOICES = sorted(
    [
        "Zephyr",
        "Puck",
        "Charon",
        "Kore",
        "Fenrir",
        "Leda",
        "Orus",
        "Aoede",
        "Callirrhoe",
        "Autonoe",
        "Enceladus",
        "Iapetus",
        "Umbriel",
        "Algieba",
        "Despina",
        "Erinome",
        "Algenib",
        "Rasalgethi",
        "Laomedeia",
        "Achernar",
        "Alnilam",
        "Schedar",
        "Gacrux",
        "Pulcherrima",
        "Achird",
        "Zubenelgenubi",
        "Vindemiatrix",
        "Sadachbia",
        "Sadaltager",
        "Sulafat",
    ]
)
STATIC = Path(__file__).resolve().parent / "static"
LOGO = STATIC / "familiar.svg"
API = web.AppKey("api", object)
PANEL_TIMEOUT = 120
VOICE_SAMPLE_LIMIT = 200
logger = logging.getLogger(__name__)


def voice_sample_dir() -> Path:
    root = os.getenv("XDG_CACHE_HOME") or Path.home() / ".cache"
    return Path(root) / "familiar" / "voice-samples"


def sample_key(*parts: object) -> str:
    return sha256(json.dumps(parts, ensure_ascii=True).encode("utf-8")).hexdigest()


def write_sample_cache(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with NamedTemporaryFile(dir=path.parent, suffix=".tmp", delete=False) as handle:
            temporary = Path(handle.name)
            handle.write(data)
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def read_sample_lines(path: Path) -> dict:
    try:
        lines = json.loads(path.read_bytes())
    except (OSError, ValueError):
        return {}
    return lines if isinstance(lines, dict) else {}


def read_sample_audio(directory: Path, key: str) -> AudioChunk | None:
    try:
        path = next(directory.glob(f"{key}-*.pcm"), None)
        if path is None:
            return None
        rate = int(path.stem.removeprefix(f"{key}-"))
        pcm = path.read_bytes()
    except (OSError, ValueError):
        return None
    if rate > 0 and pcm and len(pcm) % 2 == 0:
        return AudioChunk(pcm, rate)
    return None


def save_sample_audio(directory: Path, key: str, chunks: list[AudioChunk]) -> None:
    rates = {chunk.sample_rate for chunk in chunks}
    if len(rates) != 1:
        return
    rate = rates.pop()
    pcm = b"".join(chunk.pcm for chunk in chunks)
    if not pcm:
        return
    try:
        write_sample_cache(directory / f"{key}-{rate}.pcm", pcm)
        files = sorted(directory.glob("*.pcm"), key=lambda path: path.stat().st_mtime_ns)
        for path in files[:-VOICE_SAMPLE_LIMIT]:
            path.unlink(missing_ok=True)
    except OSError:
        logger.warning("Could not save or trim the voice sample audio cache", exc_info=True)


async def sample_audio_chunk(chunk: AudioChunk) -> AsyncIterator[AudioChunk]:
    yield chunk


def summary(persona: dict, builtin: bool, overrides_builtin: bool = False) -> dict:
    return {
        **{
            key: persona[key]
            for key in ("id", "display_name", "source", "truthfulness", "chattiness")
        },
        "languages": list(persona["languages"]),
        "roles": persona.get("roles", {}),
        "aliases": persona.get("aliases", {}),
        "builtin": builtin,
        "overrides_builtin": overrides_builtin,
    }


async def body(request: web.Request) -> dict:
    try:
        data = await request.json()
    except (ValueError, UnicodeError) as exc:
        raise ConfigError("Request body must be valid JSON") from exc
    if not isinstance(data, dict):
        raise ConfigError("Request body must be an object")
    return data


async def optional_body(request: web.Request) -> dict:
    """A POST body that may be absent; an absent/empty body reads as {}."""
    try:
        data = await request.json()
    except (ValueError, UnicodeError):
        return {}
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise ConfigError("Request body must be an object")
    return data


def problem_list(exc: SessionError) -> list[str]:
    """Unpack the all-problems-at-once SessionError message into its items."""
    message = str(exc)
    prefix = "Invalid session:\n- "
    if not message.startswith(prefix):
        return [message]
    return message.removeprefix(prefix).split("\n- ")


def invalid_session(exc: SessionError) -> web.Response:
    problems = problem_list(exc)
    return web.json_response(
        {"error": "Invalid session settings", "problems": problems}, status=400
    )


class APIService:
    def __init__(
        self,
        config: AppConfig,
        config_path: Path | None,
        token: str,
        session_path: Path | None = None,
    ) -> None:
        self.config = config
        self.token = token
        self.session_path = (
            Path(session_path).expanduser() if session_path else default_session_path()
        )
        self.sessions = SessionManager(config, config_path, self.session_path)
        self.shutdown = asyncio.Event()
        self.clients = 0
        self.last_client = time.monotonic()
        self._quota: dict | None = None
        self._quota_at = float("-inf")
        self._quota_lock = asyncio.Lock()
        self._local_voice: dict | None = None
        self._local_voice_at = float("-inf")
        self._local_voice_lock = asyncio.Lock()
        self._audio_lock = asyncio.Lock()
        self._ptt_lock = asyncio.Lock()
        self.config_path = config_path or find_config_path(None) or USER_CONFIG.expanduser()

    def personas(self) -> list[tuple[Any, bool]]:
        return list_personas(
            persona_directories(self.config.user_personas_dir, self.config.personas_dir)
        )

    def overrides_builtin(self, persona_id: str) -> bool:
        """A user persona with the same id as a shipped one (deleting it restores the original)."""
        user_copy = Path(self.config.user_personas_dir).expanduser() / f"{persona_id}.yaml"
        shipped = any(
            (directory / f"{persona_id}.yaml").is_file()
            for directory in persona_directories(
                self.config.user_personas_dir, self.config.personas_dir
            )[1:]
        )
        return user_copy.is_file() and shipped

    def persona(self, persona_id: str) -> tuple[dict, bool]:
        validate_id(persona_id)
        for persona, builtin in self.personas():
            if persona.id == persona_id:
                return asdict(persona), builtin
        raise web.HTTPNotFound(reason="Persona not found")

    def spec(self, backend: str) -> BackendConfig:
        spec = self.config.tts
        while spec is not None:
            if spec.backend == backend:
                return spec
            spec = spec.fallback
        return BackendConfig(backend, {"api_key_env": f"{backend.upper()}_API_KEY"})

    async def quota(self) -> dict | None:
        spec = self.config.tts
        while spec is not None and spec.backend != "elevenlabs":
            spec = spec.fallback
        if spec is None:
            return None
        async with self._quota_lock:
            if time.monotonic() - self._quota_at < 60:
                return self._quota
            backend = None
            try:
                backend = load("tts", spec.backend, spec.settings)
                used, limit = await backend.quota()
                self._quota = {"used": used, "limit": limit}
            except Exception:
                self._quota = None
            finally:
                self._quota_at = time.monotonic()
                if backend is not None:
                    await close_backend(backend)
            return self._quota

    async def local_voice(self) -> dict | None:
        spec = self.config.tts
        while spec is not None and spec.backend != "local":
            spec = spec.fallback
        if spec is None:
            return None
        async with self._local_voice_lock:
            if time.monotonic() - self._local_voice_at < 10:
                return self._local_voice
            try:
                self._local_voice = await self._fetch_local_voice(spec)
            except Exception as exc:
                self._local_voice = {
                    "state": "unreachable",
                    "error": (str(exc) or type(exc).__name__)[:300],
                }
            self._local_voice_at = time.monotonic()
            return self._local_voice

    async def _fetch_local_voice(self, spec: BackendConfig) -> dict:
        token_env = spec.settings.get("token_env", DEFAULTS["token_env"])
        if not os.environ.get(token_env):
            return {"state": "unconfigured", "error": f"{token_env} is not set"}
        settings = validate({**spec.settings, "timeout_seconds": 2})
        async with asyncio.timeout(2), make_client(settings) as client:
            response = await client.get("/v1/status")
            if response.status_code == 401:
                return {"state": "unauthorized"}
            response.raise_for_status()
            data = response.json()
            return {
                "state": data["state"],
                "leases": data["leases"],
                "voices": data.get("voices", []),
            }

    async def get_local_voice(self, request: web.Request) -> web.Response:
        return web.json_response(await self.local_voice())

    async def state(self, request: web.Request) -> web.Response:
        return web.json_response(
            {
                "games": [game_metadata(game) for game in available("games")],
                "personas": [
                    summary(asdict(p), builtin, self.overrides_builtin(p.id))
                    for p, builtin in self.personas()
                ],
                "languages": [{"id": code, **entry} for code, entry in languages().items()],
                "defaults": {
                    "game": self.config.game,
                    "persona": self.config.persona,
                    "language": self.config.language,
                },
                "session": self.sessions.state,
                "quota": await self.quota(),
                "local_voice": await self.local_voice(),
            }
        )

    async def get_languages(self, request: web.Request) -> web.Response:
        return web.json_response([{"id": code, **entry} for code, entry in languages().items()])

    async def add_language(self, request: web.Request) -> web.Response:
        data = await body(request)
        code = data.get("code")
        entry = {"name": data.get("name"), "native": data.get("native", data.get("name"))}
        validate_language(code, entry)
        # Validate existing overrides before preserving just the user's changes.
        languages()
        overrides = read_user_data("familiar", "languages") or {}
        overrides[code] = {**(overrides.get(code) or {}), **entry}
        save_user_data("familiar", "languages", overrides)
        return web.json_response({"id": code, **entry})

    async def get_persona(self, request: web.Request) -> web.Response:
        persona, builtin = self.persona(request.match_info["id"])
        overrides = self.overrides_builtin(persona["id"])
        return web.json_response({**persona, "builtin": builtin, "overrides_builtin": overrides})

    async def put_persona(self, request: web.Request) -> web.Response:
        persona_id = request.match_info["id"]
        validate_id(persona_id)
        data = {**await body(request), "id": persona_id}
        data.pop("builtin", None)
        data.pop("overrides_builtin", None)
        data = save_persona(self.config.user_personas_dir, data)
        return web.json_response(summary(data, False, self.overrides_builtin(data["id"])))

    async def delete_persona(self, request: web.Request) -> web.Response:
        persona_id = request.match_info["id"]
        _, builtin = self.persona(persona_id)
        if builtin:
            raise ConfigError("Builtin personas cannot be deleted")
        (self.config.user_personas_dir / f"{persona_id}.yaml").unlink()
        return web.json_response({"ok": True})

    async def draft(self, request: web.Request) -> web.Response:
        data = await body(request)
        if not isinstance(data.get("character"), str) or not data["character"].strip():
            raise ConfigError("character must be a non-empty string")
        backend = None
        try:
            example = asdict(
                load_persona(
                    BUILTIN_PERSONAS_DIR,
                    "mira",
                    Path("/nonexistent"),
                )
            )
            schema = {
                "type": "object",
                "required": ["id", "display_name", "source", "prompt", "chattiness", "languages"],
                "properties": {
                    "id": {"type": "string", "pattern": "^[a-z0-9][a-z0-9_-]{0,39}$"},
                    **{key: {"type": "string"} for key in ("display_name", "source", "prompt")},
                    "chattiness": {"type": "number", "minimum": 0, "maximum": 1},
                    "truthfulness": {"enum": list(TRUTHFULNESS_RULES)},
                    "style_rules": {"type": "array", "items": {"type": "string"}},
                    "topics": {"type": "array", "items": {"type": "string"}},
                    "tastes": {
                        "type": "object",
                        "additionalProperties": {"type": "array", "items": {"type": "string"}},
                    },
                    "game_hooks": {"type": "object", "additionalProperties": {"type": "string"}},
                    "languages": {
                        "type": "object",
                        "minProperties": 1,
                        "additionalProperties": {
                            "type": "object",
                            "properties": {
                                "voices": {
                                    "type": "object",
                                    "additionalProperties": {"type": ["string", "null"]},
                                }
                            },
                        },
                    },
                },
            }
            prompt = (
                "Draft a Familiar persona. Return only JSON matching this schema: "
                + json.dumps(schema)
                + "\nTruthfulness meanings: "
                + json.dumps(TRUTHFULNESS_RULES)
                + "\nComplete example: "
                + json.dumps(example, ensure_ascii=False)
            )
            spec = self.config.llm
            backend = load("llm", spec.backend, {**spec.settings, "temperature": 0.7})
            chunks = [
                chunk.text
                async for chunk in backend.stream(
                    [Message("user", json.dumps(data, ensure_ascii=False))], prompt, []
                )
            ]
            reply = "".join(chunks).strip()
            if reply.startswith("```"):
                reply = reply.split("\n", 1)[1].rsplit("```", 1)[0].strip()
            persona = json.loads(reply)
            if not isinstance(persona, dict):
                raise ValueError("Expected a persona object")
            persona = validate_persona(sanitize_draft_voices(persona))
            return web.json_response(persona)
        except Exception as exc:
            raise web.HTTPBadGateway(reason=f"Cannot draft persona: {exc}") from exc
        finally:
            if backend is not None:
                await close_backend(backend)

    async def voices(self, request: web.Request) -> web.Response:
        backend = None
        voices = []
        error = None
        try:
            backend = load("tts", "elevenlabs", self.spec("elevenlabs").settings)
            voices = [
                {"id": item["voice_id"], "name": item["name"], "labels": item.get("labels", {})}
                for item in await backend.voices()
            ]
        except Exception as exc:
            error = str(exc)
        finally:
            if backend is not None:
                await close_backend(backend)
        local, local_error = await self.local_voices()
        return web.json_response(
            {
                "gemini": GEMINI_VOICES,
                "elevenlabs": voices,
                "elevenlabs_error": error,
                "local": local,
                "local_error": local_error,
            }
        )

    async def local_voices(self) -> tuple[list[str] | None, str | None]:
        """The voice server's voice ids; None when no local backend is configured."""
        status = await self.local_voice()
        if status is None:
            return None, None
        if "voices" not in status:
            reason = status.get("error") or status["state"]
            return [], f"Local voice server {status['state']}: {reason}"
        return sorted(status["voices"]), None

    async def generate_sample_line(self, prompt: str) -> str:
        spec = self.config.llm
        message = Message(
            "user",
            "Greet the player at the start of a journey in one or two short spoken "
            "sentences. Stay in character. Use no stage directions or name prefix.",
        )
        backend = load("llm", spec.backend, {**spec.settings, "temperature": 0.9})
        try:
            chunks = [chunk.text async for chunk in backend.stream([message], prompt, [])]
            line = "".join(chunks).strip()
            # Never store a line with nothing to say (empty, or only a stage direction).
            if not speakable(line):
                raise ValueError("The LLM returned no speakable voice sample")
            return line
        finally:
            await close_backend(backend)

    async def sample_line(
        self, directory: Path, persona: Persona, language: str, text: str, new_line: bool
    ) -> tuple[str, bool]:
        path = directory / "lines.json"
        key = sample_key(
            persona.display_name,
            persona.prompt,
            persona.style_rules,
            persona.truthfulness,
            language,
        )
        try:
            prompt = persona.system_prompt(language)
            cached_line = read_sample_lines(path).get(key)
            if not new_line and isinstance(cached_line, str) and cached_line.strip():
                return cached_line, False
            line = await self.generate_sample_line(prompt)
        except Exception:
            logger.warning("Could not generate a persona voice sample", exc_info=True)
            return text, True
        try:
            lines = read_sample_lines(path)
            lines[key] = line
            write_sample_cache(path, json.dumps(lines, ensure_ascii=False).encode("utf-8"))
        except OSError:
            logger.warning("Could not save the persona voice sample line", exc_info=True)
        return line, False

    async def play_sample(
        self, directory: Path, name: str, voice: str, language: str, spoken: str
    ) -> bool:
        key = sample_key(name, voice, language, spoken)
        hit = read_sample_audio(directory, key)

        async def synthesize() -> AsyncIterator[AudioChunk]:
            backend = load("tts", name, self.spec(name).settings)
            chunks = []
            try:
                async for chunk in backend.synthesize(spoken, voice, language):
                    chunks.append(chunk)
                    yield chunk
            finally:
                await close_backend(backend)
            save_sample_audio(directory, key, chunks)

        player = Player()
        try:
            # Patient: a sample may wait for the voice server's model to load.
            with patient_speech():
                source = synthesize() if hit is None else sample_audio_chunk(hit)
                async with aclosing(source) as audio:
                    await player.play(audio)
                await player.wait_idle()
        finally:
            await player.aclose()
        return hit is not None

    async def test_voice(self, request: web.Request) -> web.Response:
        data = await body(request)
        name = data.get("backend")
        if name not in ("gemini", "elevenlabs", "local"):
            raise ConfigError("backend must be gemini, elevenlabs or local")
        for key in ("voice", "language"):
            if not isinstance(data.get(key), str) or not data[key]:
                raise ConfigError(f"{key} must be a non-empty string")
        text = data.get("text", "Hello! I'm your Familiar companion.")
        if not isinstance(text, str) or not text.strip():
            raise ConfigError("text must be a non-empty string")
        persona = None
        if "persona" in data:
            fields = validate_persona(data["persona"])
            persona = Persona(**{key: fields[key] for key in Persona.__dataclass_fields__})
        voice, language, sample = data["voice"], data["language"], text
        directory = voice_sample_dir()
        async with self._audio_lock:
            spoken, fallback = text, False
            if persona is not None:
                text, fallback = await self.sample_line(
                    directory, persona, language, text, data.get("new_line") is True
                )
                # The registered classes declare capabilities without opening a TTS client.
                spoken = prepare_speech(
                    text, persona.respellings(language), load_class("tts", name)
                )
            if not spoken:
                # Only a stage direction: speak the fixed sample instead of nothing.
                text, spoken, fallback = sample, sample, True
            cached = await self.play_sample(directory, name, voice, language, spoken)
        return web.json_response({"ok": True, "text": text, "fallback": fallback, "cached": cached})

    def settings_defaults(self) -> dict:
        return {
            "version": SESSION_VERSION,
            "game": self.config.game,
            "crew": [self.config.persona],
            "language": self.config.language,
            "carrier": self.config.persona,
            "dj": self.config.persona,
            "banter": 2,
            "stereo": False,
            "seats": default_seats([self.config.persona], self.config.persona),
        }

    def session_options(self) -> dict:
        return {
            "personas_dir": self.config.personas_dir,
            "user_personas_dir": self.config.user_personas_dir,
        }

    async def get_settings(self, request: web.Request) -> web.Response:
        """Read-only: saved selections, raw values plus problems, or derived defaults."""
        path = self.session_path
        if not path.exists():
            return web.json_response({**self.settings_defaults(), "problems": []})
        try:
            with path.open("rb") as handle:
                raw = tomllib.load(handle)
        except (OSError, tomllib.TOMLDecodeError) as exc:
            problem = f"Cannot read session {path}: {exc}"
            return web.json_response({**self.settings_defaults(), "problems": [problem]})
        try:
            settings = load_session(path, **self.session_options())
        except SessionError as exc:
            values = {
                key: raw.get(key)
                for key in (
                    "version",
                    "game",
                    "crew",
                    "language",
                    "carrier",
                    "dj",
                    "banter",
                    "stereo",
                    "seats",
                )
            }
            return web.json_response({**values, "problems": problem_list(exc)})
        return web.json_response({**asdict(settings), "problems": []})

    async def put_settings(self, request: web.Request) -> web.Response:
        data = await body(request)
        settings = SessionSettings(
            crew=data.get("crew"),
            language=data.get("language"),
            carrier=data.get("carrier"),
            dj=data.get("dj"),
            game=data.get("game"),
            banter=data.get("banter"),
            stereo=data.get("stereo"),
            seats=data.get("seats"),
            version=data.get("version"),
        )
        try:
            validate_session(settings, **self.session_options())
        except SessionError as exc:
            return invalid_session(exc)
        save_session(self.session_path, settings)
        return web.json_response(asdict(settings))

    def ptt_info(self, backend: str, settings: dict) -> dict:
        label = {"terminal": "Terminal (Enter)", "mouse": f"Mouse button {settings.get('button')}"}
        if backend == "evdev":
            label[backend] = f"{settings.get('button')} on {settings.get('device')}"
        if backend == "key":
            label[backend] = f"Key {key_label(settings)}"
        kinds = detectable_kinds()
        kind = kinds[0] if kinds else None
        return dict(
            backend=backend,
            settings=settings,
            label=label.get(backend, backend),
            detectable=kind is not None,
            kind=kind,
            kinds=list(kinds),
        )

    def check_ptt_idle(self) -> None:
        if self.sessions.state["running"] or self._ptt_lock.locked():
            raise SessionConflictError("Stop the session or finish button assignment first")

    async def get_ptt(self, request: web.Request) -> web.Response:
        kinds = detectable_kinds()
        bindings = [self.ptt_info(spec.backend, spec.settings) for spec in self.config.ptt]
        return web.json_response(
            {
                "bindings": [
                    {key: item[key] for key in ("backend", "settings", "label")}
                    for item in bindings
                ],
                "detectable": bool(kinds),
                "kind": next(iter(kinds), None),
                "kinds": list(kinds),
            }
        )

    async def detect_ptt(self, request: web.Request) -> web.Response:
        self.check_ptt_idle()
        data = await optional_body(request)
        kind = data.get("kind")
        if "kind" in data and kind not in detectable_kinds():
            raise ConfigError("Unsupported PTT detection kind")
        timeout = data.get("timeout", 30)
        if type(timeout) not in (int, float) or not 0 < timeout <= 60:
            raise ConfigError("timeout must be a number greater than 0 and at most 60 seconds")
        self.check_ptt_idle()
        async with self._ptt_lock:
            try:
                async with asyncio.timeout(timeout):
                    proposal = await detect(kind=kind, timeout=timeout)
            except TimeoutError:
                raise web.HTTPRequestTimeout(
                    reason="No push-to-talk button pressed in time"
                ) from None
            except PluginError as exc:
                raise ConfigError(str(exc)) from exc
        settings = {key: value for key, value in proposal.items() if key != "backend"}
        return web.json_response(self.ptt_info(proposal["backend"], settings))

    @staticmethod
    def validate_ptt(backend: str, settings: dict) -> None:
        if backend == "key":
            try:
                validate_key_settings(settings)
            except PluginError as exc:
                raise ConfigError(str(exc)) from exc
            return
        if backend == "mouse":
            button = settings.get("button")
            if type(button) is not int or button < 2:
                raise ConfigError("mouse button must be an integer >= 2")
            if not isinstance(settings.get("consume", True), bool):
                raise ConfigError("consume must be a boolean")
            if settings.keys() - {"button", "consume"}:
                raise ConfigError("Unknown mouse setting")
            return
        if backend == "evdev":
            if any(
                not isinstance(settings.get(key), str) or not settings[key].strip()
                for key in ("device", "button")
            ):
                raise ConfigError("evdev requires device and button strings")
            if settings.keys() - {"device", "button"}:
                raise ConfigError("Unknown evdev setting")
            return
        if backend == "terminal":
            if settings:
                raise ConfigError("terminal settings must be empty")
            return
        raise ConfigError("Unknown push-to-talk backend")

    async def put_ptt(self, request: web.Request) -> web.Response:
        self.check_ptt_idle()
        data = await body(request)
        bindings = ptt_bindings(data.get("bindings"))
        for binding in bindings:
            self.validate_ptt(binding.backend, binding.settings)
        self.check_ptt_idle()
        async with self._ptt_lock:
            save_ptt(
                self.config_path,
                [{"backend": item.backend, "settings": item.settings} for item in bindings],
            )
            self.config = replace(self.config, ptt=load_config(self.config_path).ptt)
            self.sessions.config = self.config
        return await self.get_ptt(request)

    async def start(self, request: web.Request) -> web.Response:
        self.check_ptt_idle()
        async with self._ptt_lock:
            return await self._start(request)

    async def _start(self, request: web.Request) -> web.Response:
        if self.sessions.state["running"]:
            raise SessionConflictError("A session is already running")
        data = await optional_body(request)
        if data:
            return await self.start_legacy(data)
        try:
            settings = load_session(self.session_path, **self.session_options())
        except SessionError as exc:
            return invalid_session(exc)
        return web.json_response(await self.sessions.start_session(settings))

    async def start_legacy(self, data: dict) -> web.Response:
        """The old {game, persona, language} body: a crew of one, written nowhere."""
        persona, _ = self.persona(data.get("persona", ""))
        language = data.get("language")
        if not isinstance(language, str) or language not in persona["languages"]:
            raise ConfigError("Persona does not support this language")
        game = data.get("game")
        if game is not None and (not isinstance(game, str) or game not in available("games")):
            raise ConfigError("Unknown game")
        return web.json_response(await self.sessions.start(persona["id"], language, game))

    async def stop(self, request: web.Request) -> web.Response:
        return web.json_response(await self.sessions.stop())

    async def exit(self, request: web.Request) -> web.Response:
        await self.sessions.stop()
        asyncio.get_running_loop().call_later(0.1, self.shutdown.set)
        return web.json_response({"ok": True})

    async def events(self, request: web.Request) -> web.StreamResponse:
        response = web.StreamResponse(
            headers={"Content-Type": "text/event-stream", "Cache-Control": "no-cache"}
        )
        await response.prepare(request)
        queue = self.sessions.subscribe()
        self.clients += 1

        async def send(event: str, data: dict) -> None:
            await response.write(f"event: {event}\ndata: {json.dumps(data)}\n\n".encode())

        try:
            for line in list(self.sessions.lines):
                await send("line", line)
            await send("session", self.sessions.state)
            while not self.shutdown.is_set():
                try:
                    event, data = await asyncio.wait_for(queue.get(), 15)
                except TimeoutError:
                    event, data = "ping", {}
                await send(event, data)
        except (ConnectionError, asyncio.CancelledError):
            pass
        finally:
            self.sessions.subscribers.discard(queue)
            self.clients -= 1
            self.last_client = time.monotonic()
        return response

    async def idle(self) -> None:
        while not self.shutdown.is_set():
            await asyncio.sleep(1)
            if (
                not self.clients
                and not self.sessions.state["running"]
                and time.monotonic() - self.last_client >= 600
            ):
                self.shutdown.set()


class PanelRoutes:
    def __init__(self, app: web.Application, config: AppConfig) -> None:
        self.loaded = gui_panels(config)
        self.panels: dict[str, GuiPanel] = {}
        self.locks: dict[str, asyncio.Lock] = {}
        self.directories: dict[web.StaticResource, Path] = {}
        for panel in self.loaded:
            self.register(app, panel)
        app.router.add_get("/api/panels", self.list)
        app.router.add_post("/api/panels/{name}/{action}", self.dispatch)
        app.on_cleanup.append(self.close)

    def register(self, app: web.Application, panel: GuiPanel) -> None:
        name = panel.name
        try:
            directory = panel.static_dir().resolve(strict=True)
            resource = app.router.add_static(f"/panels/{name}/", directory, follow_symlinks=False)
        except Exception as exc:
            logger.warning("Skipping GUI panel %s (%s)", name, type(exc).__name__)
            return
        self.panels[name] = panel
        self.locks[name] = asyncio.Lock()
        self.directories[resource] = directory

    @web.middleware
    async def static_middleware(self, request: web.Request, handler: Any) -> web.StreamResponse:
        directory = self.directories.get(request.match_info.route.resource)
        if directory is None:
            return await handler(request)
        path = Path(request.match_info["filename"])
        if path.is_absolute() or ".." in path.parts:
            raise web.HTTPNotFound()
        for part in path.parts:
            directory /= part
            if directory.is_symlink():
                raise web.HTTPNotFound()
        return await handler(request)

    async def list(self, request: web.Request) -> web.Response:
        return web.json_response(
            {
                "panels": [
                    {"name": panel.name, "title": panel.title} for panel in self.panels.values()
                ]
            }
        )

    async def dispatch(self, request: web.Request) -> web.Response:
        name = request.match_info["name"]
        action = request.match_info["action"]
        panel = self.panels.get(name)
        if panel is None:
            raise web.HTTPNotFound(reason="Unknown panel")
        if not re.fullmatch(r"[a-z][a-z0-9_]{0,31}", action):
            raise web.HTTPNotFound(reason="Unknown panel action")
        try:
            try:
                payload = await body(request)
            except ConfigError as exc:
                return web.json_response({"error": str(exc)}, status=400)
            async with asyncio.timeout(PANEL_TIMEOUT), self.locks[name]:
                result = await panel.handle(action, payload)
            if not isinstance(result, dict):
                raise TypeError("A panel action must return an object")
            return web.json_response(result)
        except PanelError as exc:
            return web.json_response({"error": exc.message}, status=exc.status)
        except Exception as exc:
            logger.error("GUI panel %s action %s failed (%s)", name, action, type(exc).__name__)
            return web.json_response({"error": "Panel action failed"}, status=500)

    async def close(self, app: web.Application) -> None:
        for panel in self.loaded:
            try:
                close = getattr(panel, "close", None)
                if close is not None:
                    await close()
            except Exception as exc:
                logger.warning("Closing GUI panel %s failed (%s)", panel.name, type(exc).__name__)


@web.middleware
async def middleware(request: web.Request, handler: Any) -> web.StreamResponse:
    try:
        if request.path.startswith("/api/"):
            api = request.app[API]
            token = request.headers.get("X-Familiar-Token")
            if request.path == "/api/events":
                token = token or request.query.get("token")
            if not token or not secrets.compare_digest(token.encode(), api.token.encode()):
                raise web.HTTPForbidden(reason="Invalid or missing token")
            origin = request.headers.get("Origin")
            address = request.transport.get_extra_info("sockname")
            expected = f"http://127.0.0.1:{address[1]}"
            if origin is not None and origin != expected:
                raise web.HTTPForbidden(reason="Origin is not allowed")
        return await handler(request)
    except ConfigError as exc:
        return web.json_response({"error": str(exc)}, status=400)
    except SessionConflictError as exc:
        return web.json_response({"error": str(exc)}, status=409)
    except web.HTTPException as exc:
        return web.json_response({"error": exc.reason}, status=exc.status)
    except Exception as exc:
        return web.json_response({"error": str(exc)}, status=500)


def create_app(
    config: AppConfig | None = None,
    config_path: Path | None = None,
    token: str | None = None,
    session_path: Path | None = None,
) -> web.Application:
    """Construct the app without opening a socket or contacting backends."""
    api = APIService(
        config or load_config(config_path),
        config_path,
        token or secrets.token_urlsafe(32),
        session_path,
    )
    app = web.Application(middlewares=[middleware])
    app[API] = api
    app.add_routes(
        [
            web.get("/api/local-voice", api.get_local_voice),
            web.get("/api/state", api.state),
            web.get("/api/ptt", api.get_ptt),
            web.post("/api/ptt/detect", api.detect_ptt),
            web.put("/api/ptt", api.put_ptt),
            web.get("/api/languages", api.get_languages),
            web.post("/api/languages", api.add_language),
            web.post("/api/personas/draft", api.draft),
            web.get("/api/personas/{id}", api.get_persona),
            web.put("/api/personas/{id}", api.put_persona),
            web.delete("/api/personas/{id}", api.delete_persona),
            web.get("/api/voices", api.voices),
            web.post("/api/voices/test", api.test_voice),
            web.get("/api/session/settings", api.get_settings),
            web.put("/api/session/settings", api.put_settings),
            web.post("/api/session/start", api.start),
            web.post("/api/session/stop", api.stop),
            web.post("/api/shutdown", api.exit),
            web.get("/api/events", api.events),
        ]
    )

    async def index(request: web.Request) -> web.FileResponse:
        if not (STATIC / "index.html").is_file():
            raise web.HTTPNotFound(reason="Launcher index.html not found")
        return web.FileResponse(STATIC / "index.html")

    async def logo(request: web.Request) -> web.FileResponse:
        if not LOGO.is_file():
            raise web.HTTPNotFound(reason="Launcher logo not found")
        return web.FileResponse(LOGO)

    async def revalidate(request: web.Request, response: web.StreamResponse) -> None:
        # Launcher files change with every update; a cached app.js would hide new features.
        if not request.path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-cache")

    app.on_response_prepare.append(revalidate)
    app.router.add_get("/", index)
    app.router.add_get("/familiar.svg", logo)
    panels = PanelRoutes(app, api.config)
    app.middlewares.append(panels.static_middleware)
    STATIC.mkdir(exist_ok=True)
    app.router.add_static("/", STATIC)

    async def lifecycle(app: web.Application):
        task = asyncio.create_task(api.idle())
        yield
        api.shutdown.set()
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
        await api.sessions.stop()

    app.cleanup_ctx.append(lifecycle)
    return app


async def serve(
    port: int, no_browser: bool, config_path: str | None, session_path: str | None = None
) -> None:
    from . import runtime
    from .launcher import open_window

    existing = runtime.running_url()
    if existing is not None:
        print(f"Familiar is already running: {existing}", flush=True)
        if not no_browser:
            open_window(existing)
        return
    path = find_config_path(config_path)
    app = create_app(load_config(path), path, session_path=session_path)
    runner = web.AppRunner(app, shutdown_timeout=1)
    await runner.setup()
    try:
        site = web.TCPSite(runner, "127.0.0.1", port)
        await site.start()
        actual_port = runner.addresses[0][1]
        url = f"http://127.0.0.1:{actual_port}/?token={app[API].token}"
        print(url, flush=True)
        runtime.write(url, app[API].token)
        if not no_browser:
            open_window(url)
        await app[API].shutdown.wait()
    finally:
        runtime.remove()
        await runner.cleanup()


def game_metadata(game: str) -> dict:
    """Read display metadata without constructing or connecting an adapter."""
    plugin = load_class("games", game)
    return {
        "id": game,
        "name": getattr(plugin, "display_name", game.title()),
        "icon": getattr(plugin, "icon", "🎮"),
    }
