"""Provider-independent information about synthesized audio."""

import io
import wave
from dataclasses import dataclass


@dataclass(frozen=True)
class Description:
    mime: str
    size: int
    duration: float | None = None
    sample_rate: int | None = None
    channels: int | None = None


def media_type(data):
    if data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        return "audio/wav"
    if data.startswith(b"ID3") or (len(data) > 2 and data[0] == 255 and data[1] & 224 == 224):
        return "audio/mpeg"
    raise ValueError("无法识别音频，请使用 WAV 或 MP3")


def describe(data):
    mime = media_type(data)
    if mime == "audio/wav":
        try:
            with wave.open(io.BytesIO(data), "rb") as stream:
                rate = stream.getframerate()
                return Description(
                    mime, len(data), stream.getnframes() / rate, rate, stream.getnchannels()
                )
        except (wave.Error, EOFError, ZeroDivisionError):
            pass
    return Description(mime, len(data))
