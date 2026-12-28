"""Audio download via yt-dlp + local transcription via faster-whisper (CUDA -> CPU)."""
from __future__ import annotations

import asyncio
import os
import sys
import sysconfig
import weakref
from pathlib import Path
from typing import Any, Callable

import yt_dlp
from faster_whisper import WhisperModel

from app.config import MAX_AUDIO_DURATION_SEC, MAX_AUDIO_SIZE_MB, TMP_DIR, USER_AGENT, WHISPER_DEVICE, WHISPER_LANGUAGE, WHISPER_MODEL
from app.services.bili_service import get_cookie_netscape_path


class AudioDownloadCancelledError(Exception):
    """Raised from yt-dlp progress hook when the owning task is cancelled."""


# Single global ASR lock per event loop (WeakKeyDictionary avoids leaking closed test loops).
_asr_locks: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock] = weakref.WeakKeyDictionary()
_model_cache: dict[tuple[str, str, str], WhisperModel] = {}
_cuda_unusable = False  # remembered across tasks once CUDA runtime libs fail


def _register_cuda_dlls() -> None:
    """Make pip-installed nvidia-cublas-cu12 / nvidia-cudnn-cu12 visible on Windows."""
    candidates: list[Path] = []
    purelib = sysconfig.get_paths().get("purelib")
    if purelib:
        candidates.append(Path(purelib))
    for attr in ("site-packages",):
        for p in sys.path:
            if attr in p:
                candidates.append(Path(p))
    if os.name == "nt":
        for sp in candidates:
            for sub in ("nvidia/cublas/bin", "nvidia/cudnn/bin", "nvidia/cuda_nvrtc/bin"):
                p = sp / sub
                if p.is_dir():
                    try:
                        os.add_dll_directory(str(p))
                    except Exception:
                        pass
                    os.environ["PATH"] = str(p) + os.pathsep + os.environ.get("PATH", "")
    else:
        for sp in candidates:
            for sub in ("nvidia/cublas/lib", "nvidia/cudnn/lib"):
                p = sp / sub
                if p.is_dir() and hasattr(os, "add_dll_directory"):
                    try:
                        os.add_dll_directory(str(p))
                    except Exception:
                        pass


def cuda_available() -> bool:
    _register_cuda_dlls()
    try:
        import ctranslate2
        return ctranslate2.get_cuda_device_count() > 0
    except Exception:
        return False


def _load_model(model_size: str, device: str, compute_type: str) -> WhisperModel:
    key = (model_size, device, compute_type)
    if key not in _model_cache:
        _model_cache[key] = WhisperModel(model_size, device=device, compute_type=compute_type)
    return _model_cache[key]


def get_model_status() -> dict[str, Any]:
    return {
        "model": WHISPER_MODEL,
        "configured_device": WHISPER_DEVICE,
        "cuda_available": cuda_available(),
        "loaded_models": [f"{m[0]}:{m[1]}" for m in _model_cache],
    }


def _resolve_device_order() -> list[tuple[str, str]]:
    if WHISPER_DEVICE == "cpu":
        return [("cpu", "int8")]
    global _cuda_unusable
    if WHISPER_DEVICE == "cuda" and not _cuda_unusable:
        return [("cuda", "float16"), ("cpu", "int8")]
    if WHISPER_DEVICE == "auto" and not _cuda_unusable and cuda_available():
        return [("cuda", "float16"), ("cpu", "int8")]
    return [("cpu", "int8")]


async def download_audio(
    bvid: str,
    cid: int,
    page_url: str,
    progress_cb: Callable[[int], None] | None = None,
    cancel_check: Callable[[], bool] | None = None,
) -> Path:
    """Download lowest-bitrate audio-only stream to data/tmp/{bvid}_{cid}.*.

    Supports cancellation via cancel_check() (raises AudioDownloadCancelledError), enforces
    duration and max file size limits, and reports integer 0..100 progress via progress_cb.
    """
    TMP_DIR.mkdir(parents=True, exist_ok=True)
    # Remove stale files with same prefix first.
    for old in TMP_DIR.glob(f"{bvid}_{cid}.*"):
        try:
            old.unlink()
        except Exception:
            pass

    max_bytes = MAX_AUDIO_SIZE_MB * 1024 * 1024 if MAX_AUDIO_SIZE_MB > 0 else 0
    outtmpl = str(TMP_DIR / f"{bvid}_{cid}.%(ext)s")

    def _match_filter(info: dict[str, Any], *, incomplete: bool = False) -> str | None:
        if not incomplete and MAX_AUDIO_DURATION_SEC > 0:
            dur = info.get("duration")
            if dur and float(dur) > MAX_AUDIO_DURATION_SEC:
                return f"音频时长 {int(float(dur))}s 超过上限 {MAX_AUDIO_DURATION_SEC}s"
        return None

    def _progress_hook(d: dict[str, Any]) -> None:
        if cancel_check and cancel_check():
            raise AudioDownloadCancelledError()
        total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
        downloaded = d.get("downloaded_bytes") or 0
        if max_bytes and total and total > max_bytes:
            raise RuntimeError(f"音频大小 {total / 1048576:.1f}MB 超过上限 {MAX_AUDIO_SIZE_MB}MB")
        if max_bytes and downloaded and downloaded > max_bytes:
            raise RuntimeError(f"音频下载量超过上限 {MAX_AUDIO_SIZE_MB}MB")
        if progress_cb:
            if d.get("status") == "finished":
                progress_cb(100)
            elif total:
                progress_cb(min(99, int(downloaded / total * 100)))

    opts: dict[str, Any] = {
        "format": "worstaudio[ext=m4a]/worstaudio[abr<=64]/worstaudio/bestaudio[ext=m4a]/bestaudio",
        "outtmpl": outtmpl,
        "noplaylist": True,
        "overwrites": True,
        "quiet": True,
        "no_warnings": True,
        "cookiefile": str(get_cookie_netscape_path()),
        "http_headers": {"User-Agent": USER_AGENT, "Referer": "https://www.bilibili.com/"},
        "socket_timeout": 30,
        "retries": 3,
        "match_filter": _match_filter,
        "progress_hooks": [_progress_hook],
    }
    if max_bytes:
        opts["max_filesize"] = max_bytes

    def _run() -> None:
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                ydl.download([page_url])
        except AudioDownloadCancelledError:
            raise
        except Exception as e:
            # yt-dlp wraps hook exceptions in DownloadError; preserve cancellation semantics.
            cur: BaseException | None = e
            while cur is not None:
                if isinstance(cur, AudioDownloadCancelledError) or (cancel_check and cancel_check()):
                    raise AudioDownloadCancelledError() from e
                cur = cur.__cause__ or cur.__context__
            raise

    try:
        await asyncio.to_thread(_run)
    except Exception:
        for partial in TMP_DIR.glob(f"{bvid}_{cid}.*"):
            try:
                partial.unlink()
            except Exception:
                pass
        raise

    files = sorted(
        [p for p in TMP_DIR.glob(f"{bvid}_{cid}.*") if p.suffix not in (".part", ".ytdl")],
        key=lambda p: p.stat().st_size,
        reverse=True,
    )
    if not files:
        raise RuntimeError(f"yt-dlp 未产出音频文件: {bvid} cid={cid}")
    if max_bytes and files[0].stat().st_size > max_bytes:
        size_mb = files[0].stat().st_size / 1048576
        for p in files:
            try:
                p.unlink()
            except Exception:
                pass
        raise RuntimeError(f"音频文件大小 {size_mb:.1f}MB 超过上限 {MAX_AUDIO_SIZE_MB}MB")
    return files[0]


async def transcribe_audio(
    audio_path: Path,
    progress_cb: Callable[[int], None] | None = None,
) -> tuple[list[dict[str, Any]], str]:
    """Transcribe audio under the global ASR lock. Returns (segments, detected_language)."""
    loop = asyncio.get_running_loop()
    asr_lock = _asr_locks.setdefault(loop, asyncio.Lock())
    async with asr_lock:
        last_err: Exception | None = None
        for device, compute_type in _resolve_device_order():
            try:
                return await asyncio.to_thread(
                    _transcribe_sync, model_size=WHISPER_MODEL, device=device, compute_type=compute_type,
                    audio_path=audio_path, progress_cb=progress_cb, loop=loop,
                )
            except Exception as e:
                last_err = e
                msg = str(e).lower()
                if device == "cuda" and any(k in msg for k in ("cudnn", "cublas", "cuda", "dll", "library")):
                    global _cuda_unusable
                    _cuda_unusable = True
                    continue
                raise
        raise last_err or RuntimeError("Whisper 转写失败")


def _transcribe_sync(
    *,
    model_size: str,
    device: str,
    compute_type: str,
    audio_path: Path,
    progress_cb: Callable[[int], None] | None,
    loop: asyncio.AbstractEventLoop,
) -> tuple[list[dict[str, Any]], str]:
    model = _load_model(model_size, device, compute_type)
    segments_gen, info = model.transcribe(
        str(audio_path),
        language=WHISPER_LANGUAGE or None,
        vad_filter=True,
        beam_size=5,
    )
    detected_lang = getattr(info, "language", None) or WHISPER_LANGUAGE or "zh"
    duration = max(1.0, float(getattr(info, "duration", 0) or 1.0))
    out: list[dict[str, Any]] = []
    for seg in segments_gen:
        text = seg.text.strip()
        if text:
            out.append({"from": float(seg.start), "to": float(seg.end), "content": text})
        if progress_cb:
            pct = min(98, max(1, int(seg.end / duration * 100)))
            progress_cb(pct)
    if progress_cb:
        progress_cb(100)
    return out, detected_lang
