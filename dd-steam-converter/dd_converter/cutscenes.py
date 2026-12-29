"""Audio contract for the NX movie player, shared by conversion, repair and verification."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import subprocess
import tempfile
from typing import BinaryIO


@dataclass(frozen=True)
class AudioTrack:
    sample_rate: int
    channels: int

    @property
    def compatible(self) -> bool:
        # VideoPlayback::Initialize rejects anything else before creating the
        # audio decoder. Steam's intro and old road have 44.1 kHz Vorbis audio.
        return self.sample_rate == 48000 and self.channels == 2


def inspect_movie(source: BinaryIO) -> AudioTrack:
    """Probe the actual tracks, including AAC config (MP4 header channels can be misleading)."""
    try:
        import av
    except ImportError as exc:
        raise ValueError("Missing PyAV. Run python -m pip install -r dd-steam-converter/requirements.txt") from exc
    try:
        with av.open(source, format="mov") as movie:
            if len(movie.streams.video) != 1 or len(movie.streams.audio) != 1:
                raise ValueError("Expected one video and one audio track")
            video = movie.streams.video[0].codec_context
            audio = movie.streams.audio[0].codec_context
            if not video or video.name != "h264" or not video.width or not video.height:
                raise ValueError("Missing or invalid H.264 video")
            if not audio or audio.name != "aac" or not audio.sample_rate or not audio.channels:
                raise ValueError("Missing or invalid AAC audio")
            return AudioTrack(audio.sample_rate, audio.channels)
    except av.FFmpegError as exc:
        raise ValueError("Unreadable MP4, rebuild from Steam") from exc


def encode_movie(source: Path, ffmpeg: str, *, copy_video: bool = False) -> bytes:
    """Keep the original H.264 bitstream when fixing an already converted MP4."""
    video_options = ["-c:v", "copy"] if copy_video else ["-c:v", "libx264", "-pix_fmt", "yuv420p"]
    with tempfile.TemporaryDirectory(prefix="dd-vid-") as td:
        output = Path(td) / "movie.mp4"
        result = subprocess.run(
            [ffmpeg, "-nostdin", "-v", "error", "-xerror", "-f", "mov" if copy_video else "ogg",
             "-i", str(source), "-map", "0:v:0", "-map", "0:a:0", *video_options,
             "-c:a", "aac", "-profile:a", "aac_low", "-ar", "48000", "-ac", "2", "-b:a", "160k",
             "-movflags", "+faststart", str(output)],
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
        )
        if result.returncode:
            detail = result.stderr.decode("utf-8", errors="replace").strip()[-600:]
            raise ValueError(f"FFmpeg failed for {source.name}: {detail}")
        return output.read_bytes()
