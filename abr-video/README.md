# `<abr-video>` — Adaptive Bitrate Video Component

A self-contained Web Component that plays HLS adaptive bitrate streams.  
Zero dependencies at the page level — it loads [hls.js](https://github.com/video-dev/hls.js) from CDN internally.

## Quick Start

```html
<!-- 1. Load the module -->
<script type="module" src="./abr-video/index.js"></script>

<!-- 2. Use the component -->
<abr-video src="./video/hls/master.m3u8"></abr-video>
```

That's it. Two lines.

## Attributes

| Attribute  | Default | Description                                  |
|------------|---------|----------------------------------------------|
| `src`      | —       | **(required)** URL to a `.m3u8` HLS playlist |
| `muted`    | `true`  | Start muted (required for autoplay in most browsers) |
| `loop`     | `true`  | Loop playback                                |
| `autoplay` | `true`  | Begin playing on load                        |

Set to `"false"` to disable: `<abr-video loop="false">`.

## JavaScript API

```js
const player = document.querySelector("abr-video");

// Access the underlying <video> element
player.video.currentTime = 30;

// Toggle mute programmatically
player.setMuted(false);

// Access the hls.js instance (null on Safari/iOS which use native HLS)
console.log(player.hls.levels);
```

## Events

| Event       | When                                      | `detail`                    |
|-------------|-------------------------------------------|-----------------------------|
| `abr-ready` | HLS manifest parsed, playback starting   | —                           |
| `abr-error` | Fatal HLS error (auto-recovery attempted)| `{ type, details }`        |

```js
player.addEventListener("abr-ready", () => console.log("Stream ready"));
player.addEventListener("abr-error", (e) => console.error(e.detail));
```

## How It Works

- On **Chrome/Firefox/Edge**: loads `hls.js` from CDN to parse HLS streams
- On **Safari/iOS**: uses the browser's built-in HLS support (no extra library needed)
- Uses **Shadow DOM** for style encapsulation — the component's internal styles never leak out
- The video fills its container with `object-fit: cover` by default

## Browser Support

| Browser       | Method         |
|---------------|----------------|
| Chrome 67+    | hls.js         |
| Firefox 68+   | hls.js         |
| Edge 79+      | hls.js         |
| Safari 11+    | Native HLS     |
| iOS Safari    | Native HLS     |

## Generating HLS Content

Use the included `encode.py` script to convert any video file:

```bash
python encode.py video/myvideo.mp4
python encode.py video/myvideo.mp4 --segment-length 6
```

See `encode.py --help` for all options.
