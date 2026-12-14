"""Settings read from environment variables. Every value has a safe default."""
from __future__ import annotations

import os
import secrets
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path


def _bool(name: str, default: bool = False) -> bool:
    v = os.environ.get(name, "").strip().lower()
    if not v:
        return default
    return v in ("1", "true", "yes", "on")


def _num(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, "").strip() or default)
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    app_password: str
    api_token: str
    auth_disabled: bool
    secret_key: str
    gemini_api_key: str
    gemini_model: str
    gemini_fallback_model: str
    gemini_timeout: float
    glossary_prompt_chars: int
    whisper_prompt_chars: int
    gemini_min_interval: float
    dry_run: bool
    chunk_minutes: float
    min_similarity: float
    silence_db: float
    stale_minutes: float
    whisper_fallback: bool
    whisper_model: str
    whisper_model_dir: str
    whisper_threads: int
    whisper_multilingual: bool
    whisper_language: str
    whisper_beam: int
    whisper_correction: bool
    correction_providers: str
    correction_use_audio: bool
    local_llm_url: str
    local_llm_model: str
    local_llm_timeout: float
    max_upload_mb: int
    cors_origins: list[str]
    delete_audio_after_done: bool
    summary_language: str

    @property
    def gemini_ready(self) -> bool:
        return bool(self.gemini_api_key)

    @property
    def engine_mode(self) -> str:
        if self.dry_run:
            return "dry-run"
        return "gemini" if self.gemini_ready else "none"


def _secret(data_dir: Path) -> str:
    env = os.environ.get("SECRET_KEY", "").strip()
    if env:
        return env
    f = data_dir / "secret.key"
    if f.is_file():
        return f.read_text().strip()
    data_dir.mkdir(parents=True, exist_ok=True)
    key = secrets.token_hex(32)
    f.write_text(key)
    f.chmod(0o600)
    return key


@lru_cache
def cfg() -> Settings:
    data_dir = Path(os.environ.get("DATA_DIR", "./data")).resolve()
    origins = [o.strip() for o in os.environ.get("CORS_ORIGINS", "").split(",") if o.strip()]
    return Settings(
        data_dir=data_dir,
        app_password=os.environ.get("APP_PASSWORD", "").strip(),
        api_token=os.environ.get("API_TOKEN", "").strip(),
        auth_disabled=_bool("AUTH_DISABLED"),
        secret_key=_secret(data_dir),
        gemini_api_key=(os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or "").strip(),
        gemini_model=os.environ.get("GEMINI_MODEL", "gemini-3.5-flash").strip() or "gemini-3.5-flash",
        # leave GEMINI_FALLBACK_MODEL empty to disable the fallback
        gemini_fallback_model=os.environ.get("GEMINI_FALLBACK_MODEL", "gemini-3.1-flash-lite").strip(),
        gemini_timeout=_num("GEMINI_TIMEOUT", 240),
        glossary_prompt_chars=int(_num("GLOSSARY_PROMPT_CHARS", 6000)),
        whisper_prompt_chars=int(_num("WHISPER_PROMPT_CHARS", 500)),
        gemini_min_interval=_num("GEMINI_MIN_INTERVAL", 6.5),
        dry_run=_bool("DRY_RUN"),
        chunk_minutes=_num("CHUNK_MINUTES", 20),
        min_similarity=_num("MIN_SIMILARITY", 0.6),
        silence_db=_num("SILENCE_DB", -55),
        stale_minutes=_num("STALE_MINUTES", 30),
        whisper_fallback=_bool("WHISPER_FALLBACK", False),
        whisper_model=os.environ.get("WHISPER_MODEL", "large-v3-turbo").strip(),
        whisper_model_dir=os.environ.get("WHISPER_MODEL_DIR", "").strip() or str(data_dir / "whisper-models"),
        whisper_threads=int(_num("WHISPER_THREADS", 5)),
        whisper_multilingual=_bool("WHISPER_MULTILINGUAL", True),
        # ISO code such as "en"; empty = auto-detect
        whisper_language=os.environ.get("WHISPER_LANGUAGE", "").strip(),
        whisper_beam=int(_num("WHISPER_BEAM", 1)),
        whisper_correction=_bool("WHISPER_CORRECTION", True),
        correction_providers=os.environ.get("CORRECTION_PROVIDERS", "gemini,local").strip(),
        correction_use_audio=_bool("CORRECTION_USE_AUDIO", False),
        local_llm_url=os.environ.get("LOCAL_LLM_URL", "http://127.0.0.1:11434").strip(),
        local_llm_model=os.environ.get("LOCAL_LLM_MODEL", "").strip(),
        local_llm_timeout=_num("LOCAL_LLM_TIMEOUT", 300),
        max_upload_mb=int(_num("MAX_UPLOAD_MB", 2048)),
        cors_origins=origins,
        delete_audio_after_done=_bool("DELETE_AUDIO_AFTER_DONE", False),
        # empty = write the summary in the language of the transcript
        summary_language=os.environ.get("SUMMARY_LANGUAGE", "").strip(),
    )
