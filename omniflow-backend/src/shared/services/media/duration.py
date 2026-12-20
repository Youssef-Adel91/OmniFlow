"""Audio duration measured from the bytes themselves (no ffmpeg in the production image). Ogg/Opus (WhatsApp and Telegram voice notes) and WAV are measured;
anything else returns None and the caller falls back on the declared duration and the size limit."""
from __future__ import annotations

import struct


def ogg_opus_seconds(data: bytes) -> float | None:
    if data[:4] != b"OggS":
        return None
    # last page's granule position / 48000 (Opus always counts at 48 kHz); minus the pre-skip from the OpusHead packet
    idx = data.rfind(b"OggS")
    if idx < 0 or idx + 14 > len(data):
        return None
    granule = struct.unpack_from("<q", data, idx + 6)[0]
    if granule <= 0:
        return None
    pre_skip = 0
    head = data.find(b"OpusHead", 0, 512)
    if head >= 0 and head + 12 <= len(data):
        pre_skip = struct.unpack_from("<H", data, head + 10)[0]
        rate = 48000
    elif data.find(b"vorbis", 0, 512) >= 0 and data.find(b"vorbis", 0, 512) + 16 <= len(data):
        v = data.find(b"vorbis", 0, 512)
        rate = struct.unpack_from("<I", data, v + 5 + 4 + 1)[0] or 0
        if rate <= 0:
            return None
    else:
        return None
    return max(0.0, (granule - pre_skip) / rate)


def wav_seconds(data: bytes) -> float | None:
    if data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        return None
    byte_rate, i = 0, 12
    while i + 8 <= len(data):
        cid, size = data[i:i + 4], struct.unpack_from("<I", data, i + 4)[0]
        if cid == b"fmt " and i + 20 <= len(data):
            byte_rate = struct.unpack_from("<I", data, i + 16)[0]
        if cid == b"data":
            return size / byte_rate if byte_rate else None
        i += 8 + size + (size & 1)
    return None


def measure(data: bytes) -> float | None:
    for fn in (ogg_opus_seconds, wav_seconds):
        try:
            v = fn(data)
        except Exception:  # noqa: BLE001 - a malformed file just means "unknown"
            v = None
        if v is not None:
            return v
    return None
