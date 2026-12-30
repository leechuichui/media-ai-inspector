# Media AI Inspector

A read-only Python 3.9+ command-line tool for local PNG, JPEG, WebP, MP4 and MOV files. It uses the standard library, runs offline and skips encoded video frames.

## Why this tool exists

Before sharing a folder of exports, you may want to know which images carry prompts, whether a camera timestamp survived conversion, or which clips contain possible Content Credentials. An inspection can help you decide what to review before publishing.

A date printed on a photo is part of the pixels. An EXIF capture date is a metadata field. This tool can find the latter even if you cannot see a date in the picture. It never edits either one.

## Quick Start

From a checkout, run the script directly. No installation is required.

```sh
python3 media_inspector.py --help
python3 media_inspector.py photo.jpg
```

To install the command in an isolated environment, run these commands from the project root on macOS or Linux.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
media-ai-inspector ./exports
```

Building the package uses setuptools. The installed command has no third-party runtime dependencies.

## CLI Examples

```sh
# List PNG text keys without displaying prompt values.
media-ai-inspector artwork.png

# Opt in to previews of up to 240 characters per PNG text field.
media-ai-inspector --show-text artwork.png

# Recursively inspect a folder and save the results.
media-ai-inspector --json ./exports > report.json

# Inspect a single movie.
media-ai-inspector --json clip.mov
```

Directory scans include case-insensitive `.png`, `.jpg`, `.jpeg`, `.webp`, `.mp4` and `.mov` extensions and skip symlinks inside the directory. A single file is identified by its header. Keep reports private if paths, text keys, dates or prompts could identify people or projects.

## Sample Output

```text
FORMAT  PIXELS         SECONDS  EXIF ORIGINAL        PATH
MOV     8x8              1.000  -                    clip.mov
MP4     8x8              1.000  -                    clip.mp4
JPEG    8x8                  -  2024:03:05 09:08:07  date.jpg
PNG     3x2                  -  -                    scene.png
  tEXt parameters
  AI hints: Stable Diffusion-style parameters
```

JSON output is always an array, including for one file. Each successful record includes `path`, `format`, `bytes`, `width`, `height`, `duration_seconds`, `exif_dates`, `png_text`, `ai_signals`, `c2pa_markers` and `warnings`. Missing duration is `null`. A failed file produces a record with `path` and `error`. Check the exit status even if the array contains valid records.

| Exit code | Meaning |
| --- | --- |
| 0 | Inspection succeeded. Review any metadata warnings. |
| 1 | A path or file failed, or a directory had no supported files. Other readable files can still appear in the report. |
| 2 | Invalid command-line arguments. |

## Supported Signals

| Source | What the inspector reads |
| --- | --- |
| PNG | IHDR dimensions, eXIf and text in tEXt, iTXt and zTXt chunks, including compressed text. |
| JPEG | Frame dimensions and pre-scan metadata, including APP1 EXIF and APP11 marker hints. |
| WebP | VP8, VP8L or VP8X dimensions, EXIF and selected metadata chunks. |
| MP4 / MOV | First video track's declared dimensions and movie header duration when available. Rotation and edit lists are not applied. |
| EXIF | DateTimeOriginal, DateTimeDigitized and DateTime as stored. Only DateTimeOriginal appears in the capture column. No time zone is inferred. |
| Generator hints | PNG parameters, prompt and workflow keys, Stable Diffusion-style sampler settings, ComfyUI and Midjourney strings. Software is listed even when the value names an ordinary editor. |
| Content Credentials | Case-insensitive jumb, c2pa and urn:c2pa strings in selected metadata, plus the C2PA UUID in supported video boxes. |

**Interpretation limits.** A tool name or prompt can be copied. An export can drop metadata. Marker matches can occur in ordinary text. This is a header inspector, not an AI classifier, pixel watermark detector or signature verifier. Use a dedicated [C2PA verifier](https://github.com/contentauth/c2pa-rs) to check a manifest and its trust chain.

The parser skips image data and movie payloads. It does not validate every checksum or decode frames. Metadata reads are capped at 1 MiB per block and 16 MiB total per file. PNG text is limited to 256 entries and 1 MiB of decompressed data per entry. Check warnings for skipped fields. A missing signal is inconclusive.

## Tests

```sh
python3 -m unittest discover -s tests -v
```

Tests build small media samples locally and exercise the CLI through subprocesses. See the [MIT License](LICENSE).

## Browser-Based Visual Cleanup

For media you own or have permission to edit, [MochaEraser](https://mochaeraser.com/) offers browser tools for backgrounds, [visible Gemini corner marks](https://mochaeraser.com/gemini-watermark-remover/) and [dates printed on photos](https://mochaeraser.com/remove-date-stamp-from-photo/). Keep the original and preserve required attribution and AI disclosures. Review the service's upload terms before sharing a file.

**Disclosure:** The maintainer also maintains MochaEraser. The CLI works independently and never sends files to the service.
