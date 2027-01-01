"""Clean-room binary parser for CLO3D / Marvelous Designer .pac containers inside .zprj / .zpac."""

from __future__ import annotations

import io
import struct
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class RawValue:
    """Preserves unmapped CLO binary value types without losing data."""

    type_code: int
    data: bytes


def _parse_map(data: bytes, pos: int, end: int) -> dict[str, Any]:
    if pos >= end:
        raise ValueError(f"Truncated CLO map at offset {pos}")
    count = data[pos]
    pos += 1
    header_end = pos + count + count + 4 * count
    if header_end > end:
        raise ValueError(
            f"Truncated CLO map header: need {header_end}, have {end} (count={count})"
        )
    key_lens = data[pos : pos + count]
    pos += count
    val_types = data[pos : pos + count]
    pos += count
    val_sizes = struct.unpack_from(f"<{count}I", data, pos)
    pos += 4 * count

    out: dict[str, Any] = {}
    for klen, vtype, vsize in zip(key_lens, val_types, val_sizes):
        if pos + klen + vsize > end:
            raise ValueError(
                f"CLO map field overflows bounds: pos={pos}, klen={klen}, vsize={vsize}, end={end}"
            )
        key = data[pos : pos + klen].decode("utf-8", errors="replace")
        pos += klen
        val_bytes = data[pos : pos + vsize]
        pos += vsize
        out[key] = _decode_value(vtype, val_bytes)

    if pos != end:
        raise ValueError(f"CLO map trailing bytes: parsed {pos} != end {end}")
    return out


def _parse_list(data: bytes) -> list[Any]:
    end = len(data)
    if end == 0:
        return []
    if end < 4:
        raise ValueError(f"Truncated CLO list header ({end} bytes)")
    (count,) = struct.unpack_from("<I", data, 0)
    if count == 0:
        return []
    if end < 5:
        raise ValueError(f"Truncated CLO list element type ({end} bytes)")
    pos = 4
    elem_type = data[pos]
    pos += 1

    # Variable-size element lists prefix a uint32 size table whose sum matches the remaining bytes.
    if pos + 4 * count <= end:
        sizes = struct.unpack_from(f"<{count}I", data, pos)
        if pos + 4 * count + sum(sizes) == end:
            pos += 4 * count
            items: list[Any] = []
            for sz in sizes:
                items.append(_decode_value(elem_type, data[pos : pos + sz]))
                pos += sz
            return items

    # Fixed-size element arrays omit the size table.
    rem = end - pos
    if rem % count != 0:
        raise ValueError(
            f"CLO list payload size {rem} is not divisible by count {count} (type={elem_type:#x})"
        )
    stride = rem // count
    return [
        _decode_value(elem_type, data[pos + i * stride : pos + (i + 1) * stride])
        for i in range(count)
    ]


def _decode_value(vtype: int, b: bytes) -> Any:
    n = len(b)
    if vtype == 0x01 and n == 1:
        return bool(b[0])
    if vtype == 0x02 and n == 1:
        return struct.unpack("<b", b)[0]
    if vtype == 0x03 and n == 2:
        return struct.unpack("<h", b)[0]
    if vtype == 0x04 and n == 4:
        return struct.unpack("<i", b)[0]
    if vtype == 0x05 and n == 4:
        return struct.unpack("<I", b)[0]
    if vtype == 0x06 and n == 4:
        return struct.unpack("<f", b)[0]
    if vtype == 0x07 and n == 8:
        return struct.unpack("<d", b)[0]
    if vtype == 0x08 and n == 8:
        return struct.unpack("<q", b)[0]
    if vtype == 0x09 and n == 8:
        return struct.unpack("<Q", b)[0]
    if vtype == 0x0A and n == 8:
        return struct.unpack("<2f", b)
    if vtype == 0x0B and n == 12:
        return struct.unpack("<3f", b)
    if vtype == 0x0C and n == 16:
        return struct.unpack("<4f", b)
    if vtype == 0x0D and n == 36:
        return struct.unpack("<9f", b)
    if vtype == 0x0E and n == 64:
        return struct.unpack("<16f", b)
    if vtype == 0x0F:
        return b
    if vtype == 0x14:
        return _parse_list(b)
    if vtype == 0x16:
        return _parse_map(b, 0, n)
    return RawValue(vtype, b)


def parse_pac(data: bytes) -> dict[str, Any]:
    """Parse a raw .pac binary blob into a nested Python dictionary."""
    return _parse_map(data, 0, len(data))


@dataclass
class GarmentArchive:
    """Extracted .pac payload and embedded sibling files from a .zprj or .zpac archive."""

    source_name: str
    pac_name: str
    pac_root: dict[str, Any]
    embedded_files: dict[str, bytes]


def open_garment_archive(data: bytes, source_name: str = "<memory>") -> GarmentArchive:
    """Unpack a .zprj, .zpac, or raw .pac byte buffer into a GarmentArchive."""
    if not zipfile.is_zipfile(io.BytesIO(data)):
        # Allow direct raw .pac input as well.
        return GarmentArchive(
            source_name=source_name,
            pac_name=source_name,
            pac_root=parse_pac(data),
            embedded_files={},
        )

    with zipfile.ZipFile(io.BytesIO(data)) as outer:
        outer_names = outer.namelist()
        zpac_names = [n for n in outer_names if n.lower().endswith(".zpac")]
        if zpac_names:
            # .zprj wraps a .zpac garment archive.
            zpac_bytes = outer.read(zpac_names[0])
            inner_source = zpac_names[0]
        else:
            zpac_bytes = data
            inner_source = source_name

    with zipfile.ZipFile(io.BytesIO(zpac_bytes)) as zpac:
        zpac_names = zpac.namelist()
        pac_names = [n for n in zpac_names if n.lower().endswith(".pac")]
        if not pac_names:
            raise ValueError(f"No .pac file found inside {inner_source} (entries: {zpac_names})")
        pac_name = pac_names[0]
        pac_bytes = zpac.read(pac_name)
        embedded = {n: zpac.read(n) for n in zpac_names if n != pac_name}

    return GarmentArchive(
        source_name=source_name,
        pac_name=pac_name,
        pac_root=parse_pac(pac_bytes),
        embedded_files=embedded,
    )


def open_garment_file(path: str | Path) -> GarmentArchive:
    """Read a .zprj, .zpac, or .pac file from disk."""
    p = Path(path)
    return open_garment_archive(p.read_bytes(), source_name=p.name)
