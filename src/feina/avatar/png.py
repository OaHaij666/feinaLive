"""Lossless PNG output for the 512x512 BGRA frames returned by THA3."""

import struct
import zlib


def _chunk(kind, data):
    crc = zlib.crc32(data, zlib.crc32(kind))
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", crc)


# 8-bit RGBA, standard compression and filtering, non-interlaced.
_HEADER = b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", struct.pack(">IIBBBBB", 512, 512, 8, 6, 0, 0, 0))
_END = _chunk(b"IEND", b"")


def encode_frame(bgra):
    import numpy as np

    if bgra.shape != (512, 512, 4) or bgra.dtype != np.uint8:
        raise ValueError("THA3 输出图像格式不匹配")
    # Use the PNG Up filter for every row. Vertical deltas favor the large flat
    # areas of a portrait and avoid an adaptive filter search on each frame.
    rows = np.empty((512, 1 + 512 * 4), dtype=np.uint8)
    rows[:, 0] = 2
    pixels = rows[:, 1:].reshape(bgra.shape)
    pixels[0] = bgra[0]
    np.subtract(bgra[1:], bgra[:-1], out=pixels[1:])
    pixels[:, :, [0, 2]] = pixels[:, :, [2, 0]]
    encoder = zlib.compressobj(level=1, strategy=zlib.Z_RLE)
    data = encoder.compress(rows) + encoder.flush()
    return _HEADER + _chunk(b"IDAT", data) + _END
