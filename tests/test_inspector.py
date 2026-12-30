"""Generate tiny local fixtures. No downloads or media libraries required."""

import json
from pathlib import Path
from struct import pack
import subprocess
import sys
import tempfile
import unittest
import zlib

from media_inspector import inspect_file

SCRIPT = Path(__file__).resolve().parents[1] / "media_inspector.py"


def chunk(name, data):
    return pack(">I", len(data)) + name + data + pack(">I", zlib.crc32(name + data))


def png(*chunks):
    header = pack(">IIBBBBB", 3, 2, 8, 0, 0, 0, 0)
    scanlines = b"\0\x10\x20\x30" * 2
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + b"".join(chunks)
            + chunk(b"IDAT", zlib.compress(scanlines)) + chunk(b"IEND", b""))


def tiff(order="<"):
    # IFD0 references the Exif subdirectory, which references a 20-byte date.
    def directory(tag, kind, count, pointer):
        return pack(order + "HHHIII", 1, tag, kind, count, pointer, 0)

    return ((b"II" if order == "<" else b"MM") + pack(order + "HI", 42, 8)
            + directory(0x8769, 4, 1, 26) + directory(0x9003, 2, 20, 44)
            + b"2024:03:05 09:08:07\0")


def jpeg(*segments):
    def segment(tag, payload):
        return pack(">BBH", 255, tag, len(payload) + 2) + payload

    # A single gray 8x8 block with zero DC difference and an end-of-block code.
    codes = b"\1" + bytes(16)
    return (b"\xff\xd8" + segment(0xE0, b"JFIF\0\1\1\0\0\1\0\1\0\0")
            + b"".join(segment(tag, value) for tag, value in segments)
            + segment(0xDB, b"\0" + b"\1" * 64)
            + segment(0xC0, pack(">BHHBBBB", 8, 8, 8, 1, 1, 17, 0))
            + segment(0xC4, b"\0" + codes + b"\x10" + codes)
            + segment(0xDA, b"\1\1\0\0\x3f\0") + b"\x3f\xff\xd9")


def box(name, data):
    return pack(">I", 8 + len(data)) + name + data


def video(brand=b"isom", extra=b"", version=0):
    """Mux a one-second, single-sample Motion JPEG track."""
    frame = jpeg()
    ftyp = box(b"ftyp", brand + bytes(4) + brand)
    offset = len(ftyp) + 8
    matrix = pack(">9I", 65536, 0, 0, 0, 65536, 0, 0, 0, 1 << 30)
    prefix = bytes([version]) + bytes(3)
    times = bytes(16 if version else 8)
    duration = (1000).to_bytes(8 if version else 4, "big")
    clock = prefix + times + pack(">I", 1000) + duration
    mvhd = box(b"mvhd", clock + pack(">IH", 65536, 256) + bytes(10)
               + matrix + bytes(24) + pack(">I", 2))
    tkhd = box(b"tkhd", bytes([version, 0, 0, 3]) + times + pack(">II", 1, 0)
               + duration + bytes(16) + matrix + pack(">II", 8 << 16, 8 << 16))
    mdhd = box(b"mdhd", clock + b"\x55\xc4\0\0")
    hdlr = box(b"hdlr", bytes(8) + b"vide" + bytes(12) + b"Video\0")
    vmhd = box(b"vmhd", pack(">I", 1) + bytes(8))
    one = pack(">II", 0, 1)
    dinf = box(b"dinf", box(b"dref", one + box(b"url ", pack(">I", 1))))
    sample = box(b"jpeg", one + bytes(16) + pack(">HHIIIH", 8, 8, 72 << 16, 72 << 16, 0, 1)
                 + bytes(32) + pack(">HH", 24, 65535))
    table = (box(b"stsd", one + sample) + box(b"stts", one + pack(">II", 1, 1000))
             + box(b"stsc", one + pack(">III", 1, 1, 1))
             + box(b"stsz", pack(">III", 0, len(frame), 1))
             + box(b"stco", one + pack(">I", offset)))
    minf = box(b"minf", vmhd + dinf + box(b"stbl", table))
    track = box(b"trak", tkhd + box(b"mdia", mdhd + hdlr + minf))
    return ftyp + box(b"mdat", frame) + box(b"moov", mvhd + track) + extra


class InspectorTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def save(self, name, data):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def cli(self, *args, status=0):
        result = subprocess.run([sys.executable, str(SCRIPT), *args],
                                text=True, capture_output=True)
        self.assertEqual(result.returncode, status, result.stdout + result.stderr)
        return result.stdout

    def test_png_parameters_and_privacy(self):
        data = png(chunk(b"tEXt", b"parameters\0Moon, Steps: 20, Sampler: Euler"))
        path = self.save("scene.png", data)
        row = inspect_file(path)
        self.assertEqual((row["width"], row["height"]), (3, 2))
        self.assertIn("Stable Diffusion-style parameters", row["ai_signals"])
        self.assertIn("parameters", row["ai_signals"])
        self.assertNotIn("Moon", self.cli("--json", path))
        self.assertIn("Moon", self.cli("--show-text", path))

    def test_international_and_compressed_text(self):
        data = png(chunk(b"iTXt", b"workflow\0\1\0en\0\0" + zlib.compress(b"ComfyUI")),
                   chunk(b"zTXt", b"Software\0\0" + zlib.compress(b"Midjourney")),
                   chunk(b"iTXt", b"Title\0\0\0\0\0Stable Diffusion"))
        row = inspect_file(self.save("workflow.png", data), show_text=True)
        self.assertEqual(row["ai_signals"], ["ComfyUI", "Midjourney", "Stable Diffusion", "workflow"])
        self.assertEqual(row["png_text"][1]["preview"], "Midjourney")

    def test_software_alone_is_not_ai_evidence(self):
        row = inspect_file(self.save("simple.png", png(chunk(b"tEXt", b"Software\0Editor"))))
        self.assertEqual(row["ai_signals"], [])
        self.assertEqual(row["png_text"][0]["key"], "Software")

    def test_text_limits(self):
        value = zlib.compress(b"x" * (1024 * 1024 + 1))
        for payload in (value, b"bad"):
            path = self.save("large.png", png(chunk(b"zTXt", b"prompt\0\0" + payload)))
            self.assertTrue(inspect_file(path)["warnings"])

    def test_jpeg_exif_both_byte_orders(self):
        for order in ("<", ">"):
            image = jpeg((0xE1, b"Exif\0\0" + tiff(order)))
            row = inspect_file(self.save("date.jpg", image))
            self.assertEqual(row["exif_dates"]["DateTimeOriginal"], "2024:03:05 09:08:07")
            self.assertEqual((row["width"], row["height"]), (8, 8))

    def test_jpeg_app11_markers(self):
        app = b"JP\0\1\0\0\0\1" + box(b"jumb", b"urn:c2pa:test")
        row = inspect_file(self.save("signed.jpg", jpeg((0xEB, app))))
        self.assertEqual(row["c2pa_markers"], ["c2pa", "jumb", "urn:c2pa"])

    def test_webp(self):
        # Two encodings of a solid black 5x3 image.
        for data in ("524946461a000000574542505650384c0e0000002f04800000071011fd0f4444ff03",
                     "52494646240000005745425056503820180000003001009d012a0500030001402625a400037000fefd366800"):
            row = inspect_file(self.save("test.webp", bytes.fromhex(data)))
            self.assertEqual((row["width"], row["height"]), (5, 3))

    def test_video_headers(self):
        for brand, fmt in ((b"isom", "MP4"), (b"qt  ", "MOV")):
            for version in (0, 1):
                row = inspect_file(self.save("clip", video(brand, version=version)))
                self.assertEqual(row["format"], fmt)
                self.assertEqual((row["width"], row["height"]), (8, 8))
                self.assertEqual(row["duration_seconds"], 1.0)

    def test_video_uuid_and_payload_isolation(self):
        uuid = bytes.fromhex("d8fec3d61b0e483c92975828877ec481")
        data = video(extra=box(b"mdat", b"jumb") + box(b"uuid", uuid + b"urn:c2pa:test"))
        row = inspect_file(self.save("clip.mp4", data))
        self.assertEqual(row["c2pa_markers"], ["c2pa", "c2pa-uuid", "urn:c2pa"])

    def test_recursive_json(self):
        self.save("b/c.PNG", png())
        self.save("a.mp4", video())
        self.save("note.txt", b"ignored")
        rows = json.loads(self.cli(self.root, "--json"))
        self.assertEqual([row["format"] for row in rows], ["MP4", "PNG"])

    def test_partial_failure(self):
        self.save("a.png", png()[:-3])
        self.save("b.jpg", jpeg())
        rows = json.loads(self.cli("--json", self.root, status=1))
        self.assertIn("error", rows[0])
        self.assertEqual(rows[1]["format"], "JPEG")

    def test_missing_empty_and_usage(self):
        self.cli(self.root, status=1)
        self.cli(self.root / "missing", status=1)
        self.cli(status=2)

    def test_invalid_lengths(self):
        for data in (b"\xff\xd8\xff\xe1\0\1", video() + b"\0\0\0\4free",
                     b"RIFF\xff\xff\xff\xffWEBP"):
            with self.assertRaises(ValueError):
                inspect_file(self.save("broken", data))


if __name__ == "__main__":
    unittest.main()
