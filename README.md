# Adaptive Bitrate Streaming (ABR) Module

A minimal, local Adaptive Bitrate Streaming solution built with vanilla web technologies.  
Encode any video into multi-quality HLS format and play it in the browser with automatic quality switching.

## What's Inside

```
├── index.html          — Demo page using the <abr-video> component as a full-screen background
├── style.css           — Page-level styles (layout, volume button)
├── encode.py           — CLI tool: converts any video → multi-quality HLS
└── abr-video/
    ├── index.js        — Reusable <abr-video> Web Component
    └── README.md       — Component-specific docs (attributes, API, events)
```

---

## Quick Start

### 1. Encode your video

```bash
python encode.py video/myvideo.mp4
```

This generates `video/hls/master.m3u8` and all the `.ts` segments.

### 2. Serve locally

```bash
python -m http.server 8000
```

### 3. Open in browser

```
http://localhost:8000
```

---

## The Encoder — `encode.py`

Converts any video file into HLS format with multiple quality levels.

### Features
- **Auto quality selection** — generates only profiles that don't exceed source resolution (never upscales)
- **Parallel encoding** — all quality levels encode simultaneously
- **Hardware acceleration** — auto-detects NVIDIA / AMD / Intel GPU encoders, falls back to CPU
- **Smart audio handling** — copies web-safe audio (AAC, MP3) directly; transcodes Dolby/DTS to AAC

### Quality Profiles

| Profile | Width  | Bitrate  | When active          |
|---------|--------|----------|----------------------|
| 2160p   | 3840px | 15000k   | 4K source            |
| 1440p   | 2560px | 8000k    | 2K+ source           |
| 1080p   | 1920px | 4500k    | 1080p+ source        |
| 720p    | 1280px | 1500k    | 720p+ source         |
| 480p    | 854px  | 800k     | 480p+ source         |
| 360p    | 640px  | 400k     | Always (lowest tier) |

### Usage

```bash
# Basic
python encode.py video/myvideo.mp4

# Custom segment length
python encode.py video/myvideo.mp4 --segment-length 6

# Force a specific encoder
python encode.py video/myvideo.mp4 --encoder libx264
python encode.py video/myvideo.mp4 --encoder h264_nvenc
```

---

## The Component — `<abr-video>`

A self-contained Web Component that plays HLS adaptive bitrate streams.  
See [`abr-video/README.md`](./abr-video/README.md) for the full API.

### Usage (two lines)

```html
<script type="module" src="./abr-video/index.js"></script>
<abr-video src="./video/hls/master.m3u8"></abr-video>
```

### Key Properties

| Feature | Detail |
|---|---|
| HLS playback | via [hls.js](https://github.com/video-dev/hls.js) (loaded from CDN internally) |
| Safari / iOS | uses native HLS — no extra library |
| Style isolation | Shadow DOM — component styles never leak |
| Auto recovery | retries on network errors, recovers from media errors |

---

## How HLS Adaptive Bitrate Works

```
                  ┌─ 1080p.m3u8 ──► 1080p0.ts, 1080p1.ts, ...
                  │
master.m3u8 ──────┼─ 720p.m3u8  ──► 720p0.ts,  720p1.ts,  ...
                  │
                  └─ 360p.m3u8  ──► 360p0.ts,  360p1.ts,  ...
```

The browser downloads small chunks (~4 seconds each). Between chunks, `hls.js` measures bandwidth and switches to a higher or lower quality profile automatically — no buffering interruptions.

---

## Requirements

| Tool    | Purpose                  |
|---------|--------------------------|
| Python 3 | Running `encode.py`     |
| FFmpeg   | Video encoding (must be on PATH) |
| A modern browser | Chrome, Firefox, Edge, Safari |

### Install FFmpeg (Windows)

```bash
winget install ffmpeg
```

Or download from [ffmpeg.org](https://ffmpeg.org/download.html) and add to PATH.
