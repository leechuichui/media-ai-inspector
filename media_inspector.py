"""Inspect local media headers and metadata without decoding pixels or frames."""

import argparse
import json
import os
from pathlib import Path
import re
import sys
import zlib

EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".mov", ".mp4"}
PNG = b"\x89PNG\r\n\x1a\n"
C2PA_UUID = bytes.fromhex("d8fec3d61b0e483c92975828877ec481")
LIMIT = 1024 * 1024
DATE = re.compile(rb"\d{4}:\d\d:\d\d \d\d:\d\d:\d\d")
SIGNALS = {
    "Stable Diffusion": ("stable diffusion", "stable_diffusion", "automatic1111"),
    "ComfyUI": ("comfyui", "ksampler"),
    "Midjourney": ("midjourney",),
}


def number(data, order="big"):
    return int.from_bytes(data, order)


def read(stream, size):
    data = stream.read(size)
    if len(data) != size:
        raise ValueError("Unexpected end of file")
    return data


def exif_dates(data):
    """Read TIFF IFD0 and the Exif sub-IFD, without following arbitrary chains."""
    data = data.removeprefix(b"Exif\0\0")
    order = {b"II": "little", b"MM": "big"}.get(data[:2])
    if not order or number(data[2:4], order) != 42:
        return {}

    def integer(offset, size=4):
        return number(data[offset:offset + size], order)

    dates = {}
    offset = integer(4)
    for _ in range(2):
        if offset < 8:
            break
        start = offset + 2
        end = min(start + integer(offset, 2) * 12, len(data))
        offset = 0
        for pos in range(start, end - 11, 12):
            tag = integer(pos, 2)
            kind = integer(pos + 2, 2)
            count = integer(pos + 4)
            pointer = integer(pos + 8)
            if tag == 0x8769 and kind == 4 and count == 1:
                offset = pointer
            name = {0x9003: "DateTimeOriginal", 0x9004: "DateTimeDigitized",
                    0x0132: "DateTime"}.get(tag)
            if name and kind == 2 and count >= 19:
                value = data[pointer:pointer + 19]
                if DATE.fullmatch(value):
                    dates[name] = value.decode("ascii")
    return dates


def png_text(kind, data):
    key, value = data.split(b"\0", 1)
    if not 1 <= len(key) <= 79:
        raise ValueError("Invalid PNG keyword")
    encoding = "latin-1"
    if kind == b"iTXt":
        encoding = "utf-8"
        if value[:2] not in (b"\0\0", b"\1\0"):
            raise ValueError("Invalid iTXt header")
        compressed = value[0]
        _, _, value = value[2:].split(b"\0", 2)
    elif kind == b"zTXt":
        if not value.startswith(b"\0"):
            raise ValueError("Invalid zTXt method")
        compressed = True
        value = value[1:]
    else:
        compressed = False
    if compressed:
        decoder = zlib.decompressobj()
        value = decoder.decompress(value, LIMIT + 1)
        if len(value) > LIMIT or not decoder.eof:
            raise ValueError("Oversized or truncated text")
    return key.decode("latin-1"), value.decode(encoding)


class Metadata:
    def __init__(self, show_text):
        self.show_text = show_text
        self.signals = set()
        self.markers = set()
        self.warnings = set()
        self.dates = {}
        self.text = []
        self.budget = 16 * LIMIT

    def scan(self, data):
        lower = data.lower()
        for marker in (b"jumb", b"c2pa", b"urn:c2pa"):
            if marker in lower:
                self.markers.add(marker.decode("ascii"))

    def collect(self, stream, kind, size):
        if size > LIMIT or size > self.budget or len(self.text) >= 256:
            self.warnings.add("Metadata skipped at safety limit")
            return
        self.budget -= size
        data = read(stream, size)
        if kind in (b"tEXt", b"zTXt", b"iTXt"):
            try:
                key, value = png_text(kind, data)
            except (ValueError, zlib.error):
                self.warnings.add("Invalid or oversized PNG text")
                return
            self.scan(key.encode())
            self.scan(value.encode())
            entry = {"chunk": kind.decode(), "key": key}
            if self.show_text:
                entry["preview"] = value[:240]
            self.text.append(entry)
            context = (key + " " + value).casefold()
            for name, patterns in SIGNALS.items():
                if any(s in context for s in patterns):
                    self.signals.add(name)
            if key.casefold() in {"parameters", "workflow", "prompt", "negative prompt"}:
                self.signals.add(key.casefold())
            if key.casefold() == "parameters" and "steps:" in context and "sampler:" in context:
                self.signals.add("Stable Diffusion-style parameters")
        else:
            self.scan(data)
            if kind in (b"eXIf", b"EXIF") or data.startswith(b"Exif\0\0"):
                self.dates.update(exif_dates(data))


def parse_png(stream, end, meta):
    stream.seek(8)
    dimensions = None
    while stream.tell() < end:
        size = number(read(stream, 4))
        kind = read(stream, 4)
        stop = stream.tell() + size + 4
        if stop > end:
            raise ValueError("Truncated PNG chunk")
        if dimensions is None:
            if kind != b"IHDR" or size != 13:
                raise ValueError("Missing PNG header")
            dimensions = number(read(stream, 4)), number(read(stream, 4))
        elif kind == b"IEND" and size == 0:
            return dimensions
        elif kind in (b"tEXt", b"iTXt", b"zTXt", b"eXIf", b"caBX", b"jumb", b"c2pa"):
            meta.scan(kind)
            meta.collect(stream, kind, size)
        stream.seek(stop)
    raise ValueError("Missing PNG end chunk")


def parse_jpeg(stream, end, meta):
    stream.seek(2)
    dimensions = None
    while stream.tell() < end:
        if read(stream, 1) != b"\xff":
            raise ValueError("Invalid JPEG marker")
        marker = 255
        while marker == 255:
            marker = read(stream, 1)[0]
        if marker in (0xDA, 0xD9):
            if dimensions:
                return dimensions
            break
        if marker == 1 or 0xD0 <= marker <= 0xD7:
            continue
        size = number(read(stream, 2)) - 2
        stop = stream.tell() + size
        if size < 0 or stop > end:
            raise ValueError("Invalid JPEG segment length")
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
            if size < 6:
                raise ValueError("Short JPEG frame header")
            frame = read(stream, 5)
            dimensions = number(frame[3:5]), number(frame[1:3])
        elif 0xE0 <= marker <= 0xEF or marker == 0xFE:
            meta.collect(stream, b"JPEG", size)
        stream.seek(stop)
    raise ValueError("Missing JPEG frame or scan")


def parse_webp(stream, end, meta):
    stream.seek(4)
    limit = number(read(stream, 4), "little") + 8
    if limit > end:
        raise ValueError("Truncated WebP container")
    stream.seek(12)
    dimensions = None
    while stream.tell() < limit:
        kind = read(stream, 4)
        size = number(read(stream, 4), "little")
        stop = stream.tell() + size + size % 2
        if stop > limit:
            raise ValueError("Truncated WebP chunk")
        if not dimensions and kind in (b"VP8 ", b"VP8L", b"VP8X"):
            data = read(stream, min(size, 10))
            if kind == b"VP8X" and len(data) == 10:
                dimensions = (number(data[4:7], "little") + 1,
                              number(data[7:10], "little") + 1)
            elif kind == b"VP8L" and len(data) >= 5 and data[0] == 47:
                bits = number(data[1:5], "little")
                dimensions = (bits & 16383) + 1, ((bits >> 14) & 16383) + 1
            elif kind == b"VP8 " and data[3:6] == b"\x9d\x01\x2a" and len(data) == 10:
                dimensions = (number(data[6:8], "little") & 16383,
                              number(data[8:10], "little") & 16383)
        elif kind in (b"EXIF", b"XMP ", b"C2PA", b"JUMB"):
            meta.scan(kind)
            meta.collect(stream, kind, size)
        stream.seek(stop)
    if not dimensions:
        raise ValueError("Missing WebP dimensions")
    return dimensions


def boxes(stream, end):
    """Walk siblings only. Callers explicitly select containers to descend into."""
    while stream.tell() < end:
        start = stream.tell()
        size = number(read(stream, 4))
        kind = read(stream, 4)
        if size == 1:
            size = number(read(stream, 8))
        stop = start + size if size else end
        if not stream.tell() <= stop <= end:
            raise ValueError("Invalid video box length")
        yield kind, stop
        stream.seek(stop)


def parse_video(stream, end, meta):
    stream.seek(0)
    dimensions = None
    duration = None
    brand = b""

    def walk(limit, parent):
        nonlocal dimensions, duration, brand
        track = None
        video = False
        for kind, stop in boxes(stream, limit):
            size = stop - stream.tell()
            if parent == b"root" and kind == b"ftyp" and size >= 8:
                brand = read(stream, 4)
            elif (parent, kind) in ((b"root", b"moov"), (b"moov", b"trak")):
                walk(stop, kind)
            elif parent == b"trak" and kind == b"mdia":
                for child, child_end in boxes(stream, stop):
                    if child == b"hdlr" and child_end - stream.tell() >= 12:
                        video = read(stream, 12)[8:12] == b"vide"
            elif parent == b"trak" and kind == b"tkhd" and size >= 84:
                data = read(stream, min(size, 96))
                offset = 88 if data[0] == 1 else 76
                if len(data) >= offset + 8:
                    track = (number(data[offset:offset + 2]),
                             number(data[offset + 4:offset + 6]))
            elif parent == b"moov" and kind == b"mvhd" and size >= 20:
                data = read(stream, min(size, 32))
                offset, width = (20, 8) if data[0] == 1 else (12, 4)
                scale = number(data[offset:offset + 4])
                ticks = number(data[offset + 4:offset + 4 + width])
                if scale and len(data) >= offset + 4 + width and ticks != 2**(8 * width) - 1:
                    duration = round(ticks / scale, 6)
            elif kind.lower() in (b"jumb", b"c2pa", b"uuid", b"meta", b"udta"):
                meta.scan(kind)
                if kind == b"uuid" and size >= 16:
                    if read(stream, 16) == C2PA_UUID:
                        meta.markers.add("c2pa-uuid")
                    size -= 16
                meta.collect(stream, kind, size)
        if video and track and all(track) and dimensions is None:
            dimensions = track

    walk(end, b"root")
    if not dimensions:
        raise ValueError("No video track with dimensions")
    return ("MOV" if brand == b"qt  " or not brand else "MP4"), dimensions, duration


def inspect_file(path, show_text=False):
    path = Path(path)
    meta = Metadata(show_text)
    duration = None
    with path.open("rb") as stream:
        size = os.fstat(stream.fileno()).st_size
        header = stream.read(12)
        if header.startswith(PNG):
            fmt, dims = "PNG", parse_png(stream, size, meta)
        elif header.startswith(b"\xff\xd8"):
            fmt, dims = "JPEG", parse_jpeg(stream, size, meta)
        elif header.startswith(b"RIFF") and header[8:12] == b"WEBP":
            fmt, dims = "WebP", parse_webp(stream, size, meta)
        elif header[4:8] in (b"ftyp", b"moov", b"mdat", b"free", b"wide", b"skip", b"uuid"):
            fmt, dims, duration = parse_video(stream, size, meta)
        else:
            raise ValueError("Unrecognized media header")
    if not all(dims):
        raise ValueError("Invalid dimensions")
    return {
        "path": str(path), "format": fmt, "bytes": size,
        "width": dims[0], "height": dims[1], "duration_seconds": duration,
        "exif_dates": meta.dates, "png_text": meta.text,
        "ai_signals": sorted(meta.signals), "c2pa_markers": sorted(meta.markers),
        "warnings": sorted(meta.warnings),
    }


def candidates(path):
    if path.is_dir():
        def fail(error):
            raise error

        for folder, dirs, files in os.walk(path, onerror=fail):
            dirs.sort()
            for name in sorted(files):
                child = Path(folder) / name
                if child.suffix.lower() in EXTENSIONS and not child.is_symlink() and child.is_file():
                    yield child
    elif path.is_file():
        yield path
    else:
        raise ValueError("Path does not exist or is not a regular file")


def safe(value):
    return "".join(c if c.isprintable() else ascii(c)[1:-1] for c in str(value))


def table(results):
    print(f"{'FORMAT':<7} {'PIXELS':<12} {'SECONDS':>9}  {'EXIF ORIGINAL':<19}  PATH")
    for row in results:
        if "error" in row:
            print(f"ERROR   {safe(row['path'])} - {safe(row['error'])}")
            continue
        dims = f"{row['width']}x{row['height']}"
        date = row["exif_dates"].get("DateTimeOriginal", "-")
        seconds = row["duration_seconds"]
        elapsed = "-" if seconds is None else f"{seconds:.3f}"
        print(f"{row['format']:<7} {dims:<12} {elapsed:>9}  {date:<19}  {safe(row['path'])}")
        for name, value in row["exif_dates"].items():
            if name != "DateTimeOriginal":
                print(f"  {name}: {value}")
        for item in row["png_text"]:
            preview = " = " + safe(item["preview"]) if "preview" in item else ""
            print(f"  {item['chunk']} {safe(item['key'])}{preview}")
        for field, label in (("ai_signals", "AI hints"), ("c2pa_markers", "Markers"),
                             ("warnings", "Warnings")):
            values = row[field]
            if field == "ai_signals" and "Stable Diffusion-style parameters" in values:
                values = [v for v in values if v != "parameters"]
            if values:
                print(f"  {label}: {', '.join(values)}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path, help="One file or a directory to scan recursively")
    parser.add_argument("--json", action="store_true", help="Print an array of records")
    parser.add_argument("--show-text", action="store_true", help="Include PNG text previews (240 characters)")
    args = parser.parse_args(argv)
    results = []
    try:
        for path in candidates(args.path):
            try:
                results.append(inspect_file(path, args.show_text))
            except (OSError, ValueError) as exc:
                results.append({"path": str(path), "error": str(exc)})
    except (OSError, ValueError) as exc:
        results.append({"path": str(args.path), "error": str(exc)})
    if not results:
        results.append({"path": str(args.path), "error": "No supported files found"})
    if args.json:
        print(json.dumps(results, indent=2))
    else:
        table(results)
    return int(any("error" in row for row in results))


if __name__ == "__main__":
    sys.exit(main())
