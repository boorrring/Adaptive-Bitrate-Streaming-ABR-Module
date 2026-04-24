"""
HLS Encoder — Adaptive Bitrate Streaming Pipeline
===================================================
Automatically converts any video into HLS format with multiple quality levels.

Usage:
    python encode.py <video_path>                     (uses default 4-second segments)
    python encode.py <video_path> --segment-length 6  (custom segment length in seconds)

What it does:
    1. Probes the video to detect codecs, resolution, and audio format
    2. Detects incompatible audio (Dolby E-AC3, DTS, etc.) and transcodes to AAC
    3. Encodes ALL quality profiles SIMULTANEOUSLY in parallel (big speedup!)
    4. Pipes each encode directly into HLS segments — no intermediate MP4 files
    5. Uses GPU hardware encoding if available (h264_nvenc / h264_amf / h264_videotoolbox)
    6. Generates the master.m3u8 playlist

Speed improvements over the original sequential two-pass approach:
    • One-pass: encode → segment in a single FFmpeg command (no temp files)
    • Parallel: all quality levels run at the same time
    • Faster preset: 'veryfast' instead of 'fast'
    • Hardware acceleration: GPU encoding when available (~5-10× faster)
"""

import subprocess
import json
import sys
import os
import argparse
import shutil
from concurrent.futures import ThreadPoolExecutor, as_completed


# ─── QUALITY PROFILES ────────────────────────────────────────────────
# Each profile defines: (label, target_width, video_bitrate, audio_bitrate)
# The script will skip any profile whose width >= source width (never upscales)
QUALITY_PROFILES = [
    {"label": "2160p", "width": 3840, "video_bitrate": "15000k", "audio_bitrate": "192k"},  # 4K UHD
    {"label": "1440p", "width": 2560, "video_bitrate": "8000k",  "audio_bitrate": "192k"},  # 2K QHD
    {"label": "1080p", "width": 1920, "video_bitrate": "4500k",  "audio_bitrate": "192k"},  # Full HD
    {"label": "720p",  "width": 1280, "video_bitrate": "1500k",  "audio_bitrate": "128k"},  # HD
    {"label": "480p",  "width": 854,  "video_bitrate": "800k",   "audio_bitrate": "128k"},  # SD
    {"label": "360p",  "width": 640,  "video_bitrate": "400k",   "audio_bitrate": "96k"},   # Low
]

# Audio codecs that browsers can play natively (no transcoding needed)
WEB_SAFE_AUDIO = {"aac", "mp3", "opus", "vorbis", "flac"}

# Default segment duration in seconds (recommended: 4-6 seconds)
DEFAULT_SEGMENT_LENGTH = 4

# Encoder preference order — script auto-detects what's available on this machine
# h264_nvenc  = NVIDIA GPU   (fastest, requires CUDA)
# h264_amf    = AMD GPU      (fast, requires AMD driver)
# h264_qsv    = Intel QuickSync (fast, requires Intel iGPU/driver)
# libx264     = CPU software  (always available, slowest)
ENCODER_CANDIDATES = ["h264_nvenc", "h264_amf", "h264_qsv", "libx264"]


# ─── DETECT BEST AVAILABLE ENCODER ────────────────────────────────────
def detect_encoder():
    """
    Try each hardware encoder with a tiny test encode.
    Falls back to libx264 (CPU) if none are available.
    """
    for enc in ENCODER_CANDIDATES:
        if enc == "libx264":
            print(f"  Using encoder : libx264 (CPU software — no GPU found)")
            return enc  # Always works, skip the test
        try:
            result = subprocess.run(
                [
                    "ffmpeg", "-y", "-f", "lavfi", "-i", "color=black:s=64x64:d=1",
                    "-c:v", enc, "-frames:v", "1", "-f", "null", "-",
                ],
                capture_output=True, timeout=10,
            )
            if result.returncode == 0:
                print(f"  Using encoder : {enc} (hardware accelerated ✓)")
                return enc
        except Exception:
            pass
    return "libx264"


# ─── STEP 1: PROBE THE VIDEO ─────────────────────────────────────────
def probe_video(input_path):
    """Use ffprobe to extract codec, resolution, and audio info from the video."""
    cmd = [
        "ffprobe", "-v", "quiet",
        "-print_format", "json",
        "-show_streams",
        input_path
    ]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        print(f"  ERROR: ffprobe failed. Is '{input_path}' a valid video?")
        sys.exit(1)

    data = json.loads(result.stdout)
    streams = data.get("streams", [])

    info = {
        "video_codec": None,
        "audio_codec": None,
        "width": 0,
        "height": 0,
        "has_audio": False,
    }

    for stream in streams:
        if stream["codec_type"] == "video" and info["video_codec"] is None:
            info["video_codec"] = stream["codec_name"]
            info["width"] = int(stream.get("width", 0))
            info["height"] = int(stream.get("height", 0))
        elif stream["codec_type"] == "audio" and info["audio_codec"] is None:
            info["audio_codec"] = stream["codec_name"]
            info["has_audio"] = True

    return info


# ─── STEP 2: DECIDE WHICH PROFILES TO USE ────────────────────────────
def select_profiles(source_width):
    """Pick quality profiles that don't exceed the source resolution."""
    selected = []
    for profile in QUALITY_PROFILES:
        if profile["width"] <= source_width:
            selected.append(profile)

    if not selected:
        # Source is very small; just use the lowest profile with the original width
        fallback = QUALITY_PROFILES[-1].copy()
        fallback["width"] = source_width
        selected.append(fallback)

    return selected


# ─── STEP 3+4 COMBINED: ENCODE DIRECTLY TO HLS ───────────────────────
def encode_profile_to_hls(input_path, profile, audio_codec, hls_dir, segment_length, encoder):
    """
    One-pass encode: video → HLS segments + playlist in a single FFmpeg command.

    This replaces the old two-step approach of:
      encode → temp.mp4  then  segment temp.mp4 → .ts files

    By piping directly to the HLS muxer we:
      • Skip writing & reading ~GBs of intermediate MP4 data
      • Cut wall-clock time roughly in half per profile
    """
    label = profile["label"]
    playlist_path = os.path.join(hls_dir, f"{label}.m3u8")
    segment_pattern = os.path.join(hls_dir, f"{label}%d.ts")
    vf = f"scale={profile['width']}:-2"

    cmd = [
        "ffmpeg", "-y",
        "-i", input_path,
        "-vf", vf,
        "-c:v", encoder,
        "-b:v", profile["video_bitrate"],
        "-preset", "veryfast",          # faster than 'fast', minimal quality loss
        "-g", "48",                     # keyframe every ~2s at 24fps (helps HLS seeking)
        "-sc_threshold", "0",           # disable scene-cut keyframes for cleaner segments
        "-keyint_min", "48",
    ]

    # Hardware encoders use different option names for some settings
    if encoder in ("h264_nvenc", "h264_amf"):
        # Replace -preset veryfast (CPU option) with the GPU equivalent
        preset_idx = cmd.index("-preset")
        cmd[preset_idx + 1] = "fast"   # nvenc/amf preset names differ from libx264

    # Audio handling
    if audio_codec and audio_codec in WEB_SAFE_AUDIO:
        cmd += ["-c:a", "copy"]
    elif audio_codec:
        cmd += ["-c:a", "aac", "-ac", "2", "-ar", "44100", "-b:a", profile["audio_bitrate"]]
    else:
        cmd += ["-an"]

    # HLS output
    cmd += [
        "-f", "hls",
        "-hls_time", str(segment_length),
        "-hls_playlist_type", "vod",
        "-hls_segment_filename", segment_pattern,
        playlist_path,
    ]

    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        err_msg = result.stderr if result.stderr else ""
        return label, False, err_msg[-500:]

    # Get actual encoded resolution for master playlist
    width, height = _probe_playlist_resolution(playlist_path, hls_dir, label)
    bw = int(str(profile["video_bitrate"]).replace("k", "")) * 1000

    return label, True, {"width": width, "height": height, "bandwidth": bw}


def _probe_playlist_resolution(playlist_path, hls_dir, label):
    """Read the first .ts segment to get the actual encoded resolution."""
    # Find first .ts file for this label
    for fname in sorted(os.listdir(hls_dir)):
        if fname.startswith(label) and fname.endswith(".ts"):
            ts_path = os.path.join(hls_dir, fname)
            cmd = [
                "ffprobe", "-v", "error",
                "-select_streams", "v:0",
                "-show_entries", "stream=width,height",
                "-of", "csv=p=0",
                ts_path,
            ]
            result = subprocess.run(cmd, capture_output=True, text=True)
            parts = result.stdout.strip().split(",")
            if len(parts) == 2:
                try:
                    return int(parts[0]), int(parts[1])
                except ValueError:
                    pass
    return 0, 0


# ─── STEP 5: GENERATE MASTER PLAYLIST ────────────────────────────────
def generate_master_playlist(profiles_info, hls_dir):
    """Write the master.m3u8 that links all quality levels together."""
    master_path = os.path.join(hls_dir, "master.m3u8")
    lines = ["#EXTM3U"]

    for info in profiles_info:
        lines.append(
            f'#EXT-X-STREAM-INF:BANDWIDTH={info["bandwidth"]},'
            f'RESOLUTION={info["width"]}x{info["height"]}'
        )
        lines.append(f'{info["label"]}.m3u8')

    with open(master_path, "w") as f:
        f.write("\n".join(lines) + "\n")

    print(f"  Generated master.m3u8")
    return master_path


# ─── MAIN PIPELINE ───────────────────────────────────────────────────
def main():
    # Parse command line arguments
    parser = argparse.ArgumentParser(
        description="Convert a video to HLS adaptive bitrate format.",
        epilog="Example: python encode.py video/dune.mp4 --segment-length 6"
    )
    parser.add_argument("video", help="Path to the input video file (e.g., video/dune.mp4)")
    parser.add_argument(
        "--segment-length", "-s",
        type=int,
        default=DEFAULT_SEGMENT_LENGTH,
        help=f"Length of each segment in seconds (default: {DEFAULT_SEGMENT_LENGTH}s, recommended: 2-10s)"
    )
    parser.add_argument(
        "--encoder", "-e",
        default=None,
        help="Force a specific encoder (e.g. libx264, h264_nvenc). Auto-detected by default."
    )
    args = parser.parse_args()

    input_path = args.video
    segment_length = args.segment_length

    if not os.path.isfile(input_path):
        print(f"ERROR: File '{input_path}' not found.")
        sys.exit(1)

    print("=" * 55)
    print("  HLS ENCODER — Adaptive Bitrate Streaming Pipeline")
    print("=" * 55)

    # ── Step 1: Probe ──
    print(f"\n[1/5] Probing video: {input_path}")
    info = probe_video(input_path)
    print(f"  Video codec  : {info['video_codec']}")
    print(f"  Audio codec  : {info['audio_codec'] or 'None (no audio track)'}")
    print(f"  Resolution   : {info['width']}x{info['height']}")

    # ── Audio decision ──
    if info["has_audio"] and info["audio_codec"] not in WEB_SAFE_AUDIO:
        print(f"  ⚠ Audio '{info['audio_codec']}' is NOT web-compatible → will transcode to AAC")
    elif info["has_audio"]:
        print(f"  ✓ Audio '{info['audio_codec']}' is web-compatible → will copy directly")
    else:
        print(f"  ⚠ No audio track found → video will be silent")

    # ── Step 2: Select profiles ──
    print(f"\n[2/5] Selecting quality profiles (source: {info['width']}px wide)")
    profiles = select_profiles(info["width"])
    for p in profiles:
        print(f"  → {p['label']} ({p['width']}px, {p['video_bitrate']})")

    # ── Detect encoder ──
    encoder = args.encoder if args.encoder else detect_encoder()

    # ── Setup output directory ──
    hls_dir = os.path.join(os.path.dirname(input_path), "hls")

    # Clean existing HLS files
    if os.path.exists(hls_dir):
        print(f"\n  Cleaning existing HLS directory...")
        shutil.rmtree(hls_dir)
    os.makedirs(hls_dir)

    # ── Step 3+4: Encode ALL profiles in PARALLEL, directly to HLS ──
    print(f"\n[3/5] Encoding {len(profiles)} profiles in parallel → HLS segments")
    print(f"  (all {len(profiles)} quality levels are running simultaneously)\n")

    profiles_info = []
    failed = []

    with ThreadPoolExecutor(max_workers=len(profiles)) as executor:
        futures = {
            executor.submit(
                encode_profile_to_hls,
                input_path, profile, info["audio_codec"],
                hls_dir, segment_length, encoder
            ): profile
            for profile in profiles
        }

        for future in as_completed(futures):
            profile = futures[future]
            label = profile["label"]
            try:
                label_out, success, payload = future.result()
                if success:
                    print(f"  ✓ {label_out} — done")
                    profiles_info.append({
                        "label": label_out,
                        "width": payload["width"],
                        "height": payload["height"],
                        "bandwidth": payload["bandwidth"],
                    })
                else:
                    print(f"  ✗ {label_out} — FAILED")
                    print(f"    FFmpeg error: {payload}")
                    failed.append(label_out)
            except Exception as e:
                print(f"  ✗ {label} — exception: {e}")
                failed.append(label)

    if not profiles_info:
        print("\nERROR: All encodings failed. Check FFmpeg output above.")
        sys.exit(1)

    # Sort profiles_info by bandwidth descending (highest quality first in master playlist)
    profiles_info.sort(key=lambda x: x["bandwidth"], reverse=True)

    # ── Step 5: Generate master playlist ──
    print(f"\n[4/5] Generating master playlist")
    generate_master_playlist(profiles_info, hls_dir)

    # ── Summary ──
    segment_count = len([f for f in os.listdir(hls_dir) if f.endswith(".ts")])
    playlist_count = len([f for f in os.listdir(hls_dir) if f.endswith(".m3u8")])

    print(f"\n[5/5] Complete!")
    print(f"\n{'=' * 55}")
    print(f"  ✓ DONE!")
    print(f"  Output folder   : {hls_dir}")
    print(f"  Encoder used    : {encoder}")
    print(f"  Quality levels  : {len(profiles_info)}" + (f" ({len(failed)} failed)" if failed else ""))
    print(f"  Segment length  : {segment_length}s")
    print(f"  Total playlists : {playlist_count} (.m3u8)")
    print(f"  Total segments  : {segment_count} (.ts)")
    print(f"{'=' * 55}")
    print(f"\n  To test: open http://localhost:8000 in your browser")
    print(f"  (run 'python -m http.server 8000' if not already running)")


if __name__ == "__main__":
    main()
