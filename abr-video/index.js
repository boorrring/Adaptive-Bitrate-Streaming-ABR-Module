/**
 * <abr-video> — Reusable Adaptive Bitrate Video Web Component
 * ============================================================
 * Drop this anywhere to get an HLS-backed adaptive video player.
 *
 * Usage:
 *   <script type="module" src="./abr-video/index.js"></script>
 *   <abr-video src="./video/hls/master.m3u8"></abr-video>
 *
 * Attributes:
 *   src      — (required) path or URL to the HLS master.m3u8 playlist
 *   muted    — (optional) start muted, default: true
 *   loop     — (optional) loop the video, default: true
 *   autoplay — (optional) autoplay on load, default: true
 *
 * Public API (JS):
 *   element.video          — the underlying <video> element
 *   element.hls            — the Hls.js instance (null on native HLS browsers)
 *   element.setMuted(bool) — mute or unmute programmatically
 *
 * Events dispatched on the element:
 *   abr-ready   — HLS manifest parsed, playback about to start
 *   abr-error   — fatal HLS error, detail: { type, details }
 */

const HLS_CDN = "https://cdn.jsdelivr.net/npm/hls.js@latest";

// ── Load hls.js only once, even if multiple <abr-video> elements exist ──
function loadHlsJs() {
  if (window.Hls) return Promise.resolve(window.Hls);

  return new Promise((resolve, reject) => {
    const script = document.createElement("script");
    script.src = HLS_CDN;
    script.onload = () => resolve(window.Hls);
    script.onerror = () => reject(new Error("Failed to load hls.js from CDN"));
    document.head.appendChild(script);
  });
}

// Shared promise so concurrent elements don't double-load hls.js
let hlsLoadPromise = null;

class AbrVideo extends HTMLElement {

  // Observed attributes — changes trigger attributeChangedCallback
  static get observedAttributes() {
    return ["src", "muted", "loop", "autoplay"];
  }

  constructor() {
    super();

    // ── Shadow DOM: styles are fully encapsulated ──
    this._shadow = this.attachShadow({ mode: "open" });

    // ── Internal stylesheet ──
    // :host makes the custom element behave as a block (default is inline),
    // which prevents the 1-2px edges caused by inline baseline alignment.
    // These styles live inside the shadow root so they never leak out.
    const style = document.createElement("style");
    style.textContent = `
      :host {
        display: block;          /* prevent inline-element edge gaps */
        width: 100%;
        height: 100%;
      }
      video {
        width: 100%;
        height: 100%;
        display: block;          /* remove the default inline bottom gap */
        object-fit: cover;       /* fill the host without letterboxing */
        pointer-events: none;    /* don't intercept clicks on the page */
      }
    `;
    this._shadow.appendChild(style);

    // The <video> element lives inside the shadow root
    this.video = document.createElement("video");

    this._shadow.appendChild(this.video);

    // Will hold the Hls.js instance once initialised
    this.hls = null;
  }

  // ── Lifecycle: element added to the DOM ──
  connectedCallback() {
    this._applyAttributes();
    this._init();
  }

  // ── Lifecycle: element removed from the DOM ──
  disconnectedCallback() {
    if (this.hls) {
      this.hls.destroy();
      this.hls = null;
    }
  }

  // ── Lifecycle: a watched attribute changed ──
  attributeChangedCallback(name, oldVal, newVal) {
    if (!this.isConnected || oldVal === newVal) return;

    if (name === "src") {
      // Hot-swap the stream source without destroying the element
      this._loadSource(newVal);
    } else {
      this._applyAttributes();
    }
  }

  // ── Public helper ──
  setMuted(isMuted) {
    this.video.muted = isMuted;
    if (isMuted) {
      this.setAttribute("muted", "");
    } else {
      this.removeAttribute("muted");
    }
  }

  // ── Private: read attributes and apply to <video> ──
  _applyAttributes() {
    // Default: muted, loop, autoplay (safe for background video use-case)
    this.video.muted      = !this.hasAttribute("muted") || this.getAttribute("muted") !== "false";
    this.video.loop       = !this.hasAttribute("loop")  || this.getAttribute("loop")  !== "false";
    this.video.autoplay   = !this.hasAttribute("autoplay") || this.getAttribute("autoplay") !== "false";
    this.video.playsInline = true; // required for iOS autoplay
  }

  // ── Private: initialise HLS or native playback ──
  async _init() {
    const src = this.getAttribute("src");
    if (!src) return;

    // ── Path 1: hls.js (Chrome, Firefox, Edge, etc.) ──
    try {
      if (!hlsLoadPromise) hlsLoadPromise = loadHlsJs();
      const Hls = await hlsLoadPromise;

      if (Hls.isSupported()) {
        this._initHlsJs(src, Hls);
        return;
      }
    } catch (err) {
      console.warn("<abr-video>: hls.js failed to load:", err);
    }

    // ── Path 2: Native HLS (Safari, iOS) ──
    if (this.video.canPlayType("application/vnd.apple.mpegurl")) {
      this._initNative(src);
    } else {
      console.error("<abr-video>: HLS is not supported in this browser.");
    }
  }

  // ── Private: hls.js playback ──
  _initHlsJs(src, Hls) {
    if (this.hls) this.hls.destroy();

    this.hls = new Hls({
      startLevel: -1, // let hls.js pick the best starting quality automatically
    });

    this.hls.loadSource(src);
    this.hls.attachMedia(this.video);

    this.hls.on(Hls.Events.MANIFEST_PARSED, () => {
      this.video.play().catch(e => console.log("<abr-video>: autoplay blocked:", e));
      this.dispatchEvent(new CustomEvent("abr-ready", { bubbles: true }));
    });

    this.hls.on(Hls.Events.ERROR, (event, data) => {
      if (!data.fatal) return;

      console.error("<abr-video>: fatal HLS error:", data);
      this.dispatchEvent(new CustomEvent("abr-error", {
        bubbles: true,
        detail: { type: data.type, details: data.details },
      }));

      // Attempt automatic recovery
      switch (data.type) {
        case Hls.ErrorTypes.NETWORK_ERROR:
          this.hls.startLoad();
          break;
        case Hls.ErrorTypes.MEDIA_ERROR:
          this.hls.recoverMediaError();
          break;
        default:
          this.hls.destroy();
          this.hls = null;
      }
    });
  }

  // ── Private: native HLS (Safari) ──
  _initNative(src) {
    this.video.src = src;
    this.video.addEventListener("loadedmetadata", () => {
      this.video.play().catch(e => console.log("<abr-video>: autoplay blocked:", e));
      this.dispatchEvent(new CustomEvent("abr-ready", { bubbles: true }));
    }, { once: true });
  }

  // ── Private: swap stream source on the fly ──
  _loadSource(src) {
    if (this.hls) {
      this.hls.loadSource(src);
    } else {
      this._initNative(src);
    }
  }
}

customElements.define("abr-video", AbrVideo);

// ── Export for ES module consumers ──
export default AbrVideo;
