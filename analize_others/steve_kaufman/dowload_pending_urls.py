"""Download English transcripts, thumbnails, and optional videos from pending.txt."""

from __future__ import annotations

import argparse
import html
import re
from pathlib import Path

import yt_dlp
from yt_dlp.utils import DownloadError


SCRIPT_DIR = Path(__file__).resolve().parent
URL_FILE = SCRIPT_DIR / "pending.txt"
OUTPUT_DIR = SCRIPT_DIR / "video_data"
TOPICS = {
    1: "Language learning methods",
    2: "Reading and listening",
    3: "Vocabulary acquisition",
    4: "Motivation and learning habits",
    5: "Personal learning experiences",
    6: "LingQ promotion",
}
INVALID_WINDOWS_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
VTT_TAG = re.compile(r"<[^>]+>")


def safe_title(title: str, max_length: int = 70) -> str:
    title = INVALID_WINDOWS_CHARS.sub("", html.unescape(title))
    title = re.sub(r"\s+", " ", title).strip().rstrip(".")
    return title[:max_length].rstrip(" .") or "Untitled lesson"


def read_urls(url_file: Path = URL_FILE) -> list[str]:
    return [
        line.strip()
        for line in url_file.read_text(encoding="utf-8-sig").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]


def base_ydl_options() -> dict:
    return {
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "js_runtimes": {"node": {}},
    }


def vtt_to_text(vtt_path: Path) -> str:
    output_lines: list[str] = []
    in_note = False
    for raw_line in vtt_path.read_text(
        encoding="utf-8-sig", errors="replace"
    ).splitlines():
        line = raw_line.strip()
        if line.startswith("NOTE"):
            in_note = True
            continue
        if in_note:
            if not line:
                in_note = False
            continue
        if (
            not line
            or line == "WEBVTT"
            or line.startswith(("Kind:", "Language:", "STYLE", "REGION"))
            or "-->" in line
            or line.isdigit()
        ):
            continue
        line = html.unescape(VTT_TAG.sub("", line)).strip()
        if line and (not output_lines or line != output_lines[-1]):
            output_lines.append(line)
    return "\n".join(output_lines) + ("\n" if output_lines else "")


def english_subtitle_details(info: dict) -> tuple[str | None, str]:
    for key, subtitle_type in (
        ("subtitles", "professional"),
        ("automatic_captions", "auto_generated"),
    ):
        tracks = info.get(key) or {}
        for language in ("en", "en-orig", "en-US", "en-GB"):
            if any(track.get("ext") == "vtt" for track in tracks.get(language, [])):
                return language, subtitle_type
    return None, "not_available"


def has_thumbnail(video_dir: Path) -> bool:
    for extension in ("jpg", "webp", "png"):
        path = video_dir / f"image.{extension}"
        if path.is_file() and path.stat().st_size > 0:
            return True
    return False


def download_video(
    index: int, url: str, topic_dir: Path, include_video: bool, browser: str | None
) -> None:
    base_options = base_ydl_options()
    if browser:
        base_options["cookiesfrombrowser"] = (browser,)
    with yt_dlp.YoutubeDL(base_options) as ydl:
        info = ydl.extract_info(url, download=False)

    video_id = info["id"]
    title = safe_title(info.get("title") or video_id)
    video_dir = topic_dir / f"{title} [{video_id}]"
    video_dir.mkdir(parents=True, exist_ok=True)

    video_path = video_dir / "video.mp4"
    transcript_path = video_dir / "youtube_subtitle.txt"
    subtitle_path = None
    language, subtitle_type = english_subtitle_details(info)
    needs_transcript = not transcript_path.is_file() or not transcript_path.stat().st_size
    print(f"[{index}] {title}")

    options = {
        **base_options,
        "quiet": False,
        "no_warnings": False,
        "outtmpl": {
            "default": str(video_dir / "video.%(ext)s"),
            "thumbnail": str(video_dir / "image.%(ext)s"),
            "subtitle": str(video_dir / "youtube_subtitle.%(ext)s"),
        },
        "windowsfilenames": True,
        "continuedl": True,
        "overwrites": False,
        "skip_download": not include_video or video_path.is_file(),
        "writethumbnail": not has_thumbnail(video_dir),
    }
    if not options["skip_download"]:
        options["format"] = "bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]"
        options["merge_output_format"] = "mp4"
    if options["writethumbnail"]:
        options["postprocessors"] = [
            {"key": "FFmpegThumbnailsConvertor", "format": "jpg"},
        ]
    if needs_transcript and language:
        subtitle_path = video_dir / f"youtube_subtitle.{language}.vtt"
        options.update(
            {
                "writesubtitles": subtitle_type == "professional",
                "writeautomaticsub": subtitle_type == "auto_generated",
                "subtitleslangs": [re.escape(language)],
                "subtitlesformat": "vtt",
            }
        )

    if options["writethumbnail"] or not options["skip_download"] or subtitle_path:
        with yt_dlp.YoutubeDL(options) as ydl:
            ydl.download([url])

    if subtitle_path and subtitle_path.is_file():
        transcript = vtt_to_text(subtitle_path)
        if transcript:
            transcript_path.write_text(transcript, encoding="utf-8")
            subtitle_path.unlink()
    if include_video and not video_path.is_file():
        raise ValueError("The video is missing")
    if not has_thumbnail(video_dir):
        raise ValueError("The thumbnail is missing")
    if needs_transcript and (
        not transcript_path.is_file() or not transcript_path.stat().st_size
    ):
        raise ValueError("No usable English captions were downloaded")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--video", action="store_true", help="Also download the MP4 video")
    parser.add_argument("--cookies-from-browser", help="Use your signed-in browser session")
    parser.add_argument(
        "--topic", type=int, choices=TOPICS, help="Topic number for this batch"
    )
    args = parser.parse_args()

    urls = read_urls()
    if not urls:
        raise ValueError(f"No YouTube URLs found in {URL_FILE}")

    topic_number = args.topic
    if topic_number is None:
        for number, topic in TOPICS.items():
            print(f"{number}. {topic}")
        while topic_number not in TOPICS:
            try:
                topic_number = int(input("Choose a topic (1-6): ").strip())
            except ValueError:
                topic_number = None
            except EOFError:
                parser.error("Use --topic when input is unavailable")
            if topic_number not in TOPICS:
                print("Enter a number from 1 to 6.")
    topic_dir = OUTPUT_DIR / f"{topic_number}. {TOPICS[topic_number]}"
    print(f"Output folder: {topic_dir}")

    failures: list[str] = []
    for index, url in enumerate(urls, start=1):
        try:
            download_video(index, url, topic_dir, args.video, args.cookies_from_browser)
        except (DownloadError, OSError, ValueError) as error:
            failures.append(url)
            print(f"[{index}] Failed: {url} ({error})")

    print(f"Finished: {len(urls) - len(failures)}/{len(urls)} URLs complete")
    return int(bool(failures))


if __name__ == "__main__":
    raise SystemExit(main())



# python .\analize_others\steve_kaufman\dowload_pending_urls.py
# python .\analize_others\steve_kaufman\dowload_pending_urls.py --video