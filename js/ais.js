import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";
import { openNamingManager } from "./naming.js";

const EXT_NAME = "Comfy.AdvancedImageSaver";
const NODE_CLASS = "AdvancedImageSaver";
const PREVIEW_WIDGET = "ais_preview";
const PREVIEW_MIN_HEIGHT = 228;
const DEFAULT_FILENAME_PATTERN = "{date:%Y-%m-%d}/{seed}_ComfyUI";
const SHOW_NAMING_SETTING = "AdvancedImageSaver.ShowNamingManager";
const DEFAULT_NAMING_SETTING = "AdvancedImageSaver.DefaultFilenamePattern";

const INFO_HTML = `
<div class="ais-info">
  <h2>Advanced Image Saver</h2>

  <h3>iterate_mode</h3>
  <ul>
    <li><b>OFF</b> — unique files in <code>output/</code>, native Assets indexing (like Save Image).
        After a run, tweak format / metadata and click <b>Save New</b> to write another unique file
        from cached pixels — no re-generation.</li>
    <li><b>ON</b> – show the last frame in the node from memory.
        <b>Save to Assets</b> re-encodes the cached pixels with the <b>current</b> format / quality / metadata
        settings into a unique <code>output/</code> file — <b>without</b> a new generation.</li>
  </ul>

  <h3>Batching</h3>
  <p>This node is aimed at <b>single-image</b> save/iterate workflows.</p>
  <ul>
    <li>On queue with <code>iterate_mode</code> <b>OFF</b>, a batch still writes <b>every</b> frame to <code>output/</code> (like native Save Image).</li>
    <li><b>Save New</b> / <b>Save to Assets</b> only re-encode the <b>last</b> image in the batch.
        Earlier frames are not kept in the pixel cache.</li>
    <li>For full-batch re-saves, use native Save Image (or save one frame at a time).</li>
  </ul>

  <h3>Filename pattern</h3>
  <p>Tokens: <code>{seed}</code> <code>{steps}</code> <code>{cfg}</code> <code>{sampler}</code>
  <code>{scheduler}</code> <code>{denoise}</code> <code>{model}</code> <code>{checkpoint}</code>
  <code>{width}</code> <code>{height}</code> <code>{date}</code> <code>{time}</code>
  <code>{datetime}</code> <code>{counter}</code> <code>{batch}</code>
  <code>{format}</code> (aliases <code>{fmt}</code> <code>{ext}</code> — e.g. <code>png</code>/<code>webp</code>;
  handy when OS hides file extensions).</p>
  <p>Optional format: <code>{date:%Y-%m-%d}</code>, <code>{seed:05d}</code>. Use <code>/</code> for subfolders.</p>
  <p>Missing tokens become <code>unknown</code>.</p>
  <p>Example: <code>{date:%Y-%m-%d}/{seed}_{format}_shot</code></p>

  <h3>Formats &amp; limits</h3>
  <ul>
    <li><b>PNG</b> — always lossless. Best for workflow drag-and-drop.</li>
    <li><b>JPG</b> — no alpha (flattened on white). We still write Comfy EXIF when metadata is kept,
        but <b>ComfyUI will not restore the workflow on drag-and-drop</b> — dropping a JPG creates
        a Load Image node instead (frontend limitation, not this node). Use PNG/WebP/AVIF for DnD restore.</li>
    <li><b>WebP</b> — max side <b>16383px</b>. Native DnD restore if metadata kept.</li>
    <li><b>AVIF</b> — usually smaller than WebP, slower encode. Native DnD if metadata kept. Needs pyvips/libheif.</li>
    <li><b>TIFF</b> — archival; no workflow metadata / DnD restore.</li>
  </ul>

  <h3>Quality / compression / effort</h3>
  <p>Widgets appear only when the current format uses them.</p>
  <ul>
    <li><b>quality</b> (JPG / WebP / AVIF) — <code>1</code>…<code>100</code>.
      <code>1</code> = smallest file, worst look; <code>100</code> = best look, largest file.
      Typical sweet spot ~80–95. Hidden while <b>lossless</b> is on (WebP/AVIF).</li>
    <li><b>lossless</b> (WebP / AVIF) —
      <b>ON</b> = pixel-perfect, ignores quality; <b>OFF</b> = lossy, uses quality.</li>
    <li><b>png_compress_level</b> (PNG only) — <code>0</code>…<code>9</code>.
      Does <b>not</b> change image quality (PNG is always lossless).
      <code>0</code> = fastest write, biggest file; <code>9</code> = slowest write, smallest file.
      Default <code>4</code> is a good balance.</li>
    <li><b>effort</b> (WebP <code>0</code>…<code>6</code>, AVIF <code>0</code>…<code>9</code>) —
      How hard the encoder searches for a better compression.
      <code>0</code> = fastest encode, usually larger file; max = slowest encode, usually smaller file.
      Does not change “look” as much as quality; mainly speed vs size.</li>
  </ul>

  <h3>Metadata</h3>
  <p><code>remove_metadata</code> strips prompt/workflow. Also respects Comfy <code>--disable-metadata</code>.
  For <b>PNG / WebP / AVIF</b>, embedded metadata follows Comfy’s native layout so drag-and-drop
  restores the workflow. <b>JPG</b> may contain the same EXIF tags, but the ComfyUI frontend does not
  read them on drop — you get Load Image, not the graph.</p>

  <h3>Buttons</h3>
  <ul>
    <li><b>Save New</b> / <b>Save to Assets</b> — re-encode the <b>last</b> cached frame with current settings
        (see iterate_mode / Batching).</li>
    <li><b>Open Output Folder</b> — opens the OS file manager at the folder where this node’s
        <code>filename_pattern</code> would write (creates the date subfolder if needed).</li>
    <li><b>Filename patterns</b> - search, edit, and reuse saved patterns. Enable the button
        and set the default pattern under <b>Settings → Advanced Image Saver → Naming</b>.</li>
  </ul>

  <h3>Engine</h3>
  <p>Encoding prefers <b>pyvips</b> (same engine as Sharp). Falls back to Pillow if pyvips is missing.</p>
</div>
`;

function ensureStyles() {
  if (document.getElementById("ais-styles")) return;
  const style = document.createElement("style");
  style.id = "ais-styles";
  style.textContent = `
    .ais-preview {
      display: flex;
      flex: 1;
      flex-direction: column;
      box-sizing: border-box;
      min-height: ${PREVIEW_MIN_HEIGHT}px;
      padding: 8px 8px 0;
      color: var(--color-foreground, var(--fg-color, inherit));
    }
    .ais-preview-frame {
      position: relative;
      flex: 1;
      min-height: 0;
      overflow: hidden;
      border-radius: 4px;
    }
    .ais-preview-frame img {
      position: absolute;
      inset: 0;
      display: block;
      width: 100%;
      height: 100%;
      object-fit: contain;
      object-position: center;
    }
    .ais-preview-caption {
      padding-top: 8px;
      text-align: center;
      font-size: 14px;
      line-height: 20px;
    }
    /* Let the preview row consume the free height and bypass the socket column. */
    .lg-node-widgets:has(.ais-preview) {
      flex: 1;
      align-content: stretch;
    }
    .lg-node-widgets [data-widget-name="${PREVIEW_WIDGET}"]:has(.ais-preview) {
      display: flex;
      margin-inline-end: -12px;
    }
    .lg-node-widgets [data-widget-name="${PREVIEW_WIDGET}"]:has(.ais-preview) > div:first-child {
      display: none;
    }
    .lg-node-widgets [data-widget-name="${PREVIEW_WIDGET}"] > div:has(.ais-preview),
    .lg-node-widgets div:has(> .ais-preview) {
      display: flex;
      flex: 1;
      min-width: 0;
      min-height: 0;
    }
    .lg-node-widgets div:has(> .ais-preview) {
      flex-direction: column;
    }
    .ais-info-overlay {
      position: fixed; inset: 0; z-index: 10000;
      background: rgba(0,0,0,.45);
      display: flex; align-items: center; justify-content: center;
    }
    .ais-info-modal {
      max-width: 560px; max-height: 80vh; overflow: auto;
      background: var(--comfy-menu-bg, #202020);
      color: var(--fg-color, #eee);
      border: 1px solid var(--border-color, #444);
      border-radius: 8px; padding: 16px 18px 18px;
      box-shadow: 0 12px 40px rgba(0,0,0,.4);
      font-size: 13px; line-height: 1.45;
    }
    .ais-info-modal h2 { margin: 0 0 10px; font-size: 16px; }
    .ais-info-modal h3 { margin: 14px 0 6px; font-size: 13px; }
    .ais-info-modal p, .ais-info-modal ul { margin: 0 0 8px; }
    .ais-info-modal code {
      font-size: 12px; padding: 1px 4px; border-radius: 3px;
      background: rgba(255,255,255,.08);
    }
    .ais-info-close {
      float: right; cursor: pointer; border: none;
      background: transparent; color: inherit; font-size: 18px; line-height: 1;
    }
  `;
  document.head.appendChild(style);
}

function openInfoModal() {
  ensureStyles();
  const overlay = document.createElement("div");
  overlay.className = "ais-info-overlay";
  overlay.innerHTML = `
    <div class="ais-info-modal" role="dialog">
      <button class="ais-info-close" title="Close" type="button">×</button>
      ${INFO_HTML}
    </div>`;
  const close = () => overlay.remove();
  overlay.addEventListener("click", (e) => {
    if (e.target === overlay) close();
  });
  overlay.querySelector(".ais-info-close").addEventListener("click", close);
  document.addEventListener("keydown", function onKey(e) {
    if (e.key === "Escape") {
      close();
      document.removeEventListener("keydown", onKey);
    }
  });
  document.body.appendChild(overlay);
}

function getWidget(node, name) {
  return node.widgets?.find((w) => w.name === name);
}

/** Which encode widgets apply to each format. */
const FORMAT_WIDGETS = {
  png: { quality: false, lossless: false, png_compress_level: true, effort: false },
  jpg: { quality: true, lossless: false, png_compress_level: false, effort: false },
  jpeg: { quality: true, lossless: false, png_compress_level: false, effort: false },
  webp: { quality: true, lossless: true, png_compress_level: false, effort: true },
  avif: { quality: true, lossless: true, png_compress_level: false, effort: true },
  tiff: { quality: false, lossless: false, png_compress_level: false, effort: false },
};

function setWidgetHidden(widget, hidden) {
  if (!widget) return;
  widget.hidden = !!hidden;
  if (widget.element) {
    widget.element.style.display = hidden ? "none" : "";
  }
}

/**
 * After show/hide widgets, only grow the node if needed.
 * Never shrink to computeSize() — that collapses the image preview slot and
 * the bitmap draws outside the node frame.
 */
function growToFitWidgets(node) {
  if (!node?.computeSize || !node?.setSize) {
    node?.setDirtyCanvas?.(true, true);
    return;
  }
  const min = node.computeSize();
  const cur = node.size || min;
  const nextW = Math.max(cur[0] || 0, min[0] || 0);
  const nextH = Math.max(cur[1] || 0, min[1] || 0);
  if (nextW !== cur[0] || nextH !== cur[1]) {
    node.setSize([nextW, nextH]);
  }
  node.setDirtyCanvas?.(true, true);
}

function syncFormatWidgets(node) {
  const formatW = getWidget(node, "format");
  const fmt = String(formatW?.value || "png").toLowerCase();
  const flags = FORMAT_WIDGETS[fmt] || FORMAT_WIDGETS.png;

  for (const [name, enabled] of Object.entries(flags)) {
    setWidgetHidden(getWidget(node, name), !enabled);
  }

  // Lossless WebP/AVIF: quality is irrelevant while lossless is on
  const losslessW = getWidget(node, "lossless");
  if (flags.lossless && flags.quality && losslessW?.value) {
    setWidgetHidden(getWidget(node, "quality"), true);
  }

  growToFitWidgets(node);
}

function syncSaveButton(node) {
  const iterate = getWidget(node, "iterate_mode");
  const btn = node._aisPromoteWidget;
  if (!btn) return;
  const on = !!(iterate && iterate.value);
  const label = on ? "Save to Assets" : "Save New";
  btn.name = label;
  if (btn.label !== undefined) btn.label = label;
  setWidgetHidden(btn, false);
  growToFitWidgets(node);
}

function hookWidget(node, name, fn) {
  const w = getWidget(node, name);
  if (!w) return;
  const prev = w.callback;
  w.callback = function (...args) {
    const r = prev?.apply(this, args);
    fn(node);
    return r;
  };
}

function widgetValue(node, name, fallback) {
  const w = getWidget(node, name);
  return w !== undefined && w.value !== undefined ? w.value : fallback;
}

async function promoteToAssets(node) {
  const preview = node._aisPreview?.result;
  try {
    const res = await api.fetchApi("/ais/promote", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        unique_id: preview?.unique_id ?? String(node.id),
        preview_id: preview?.preview_id,
        format: widgetValue(node, "format", "png"),
        quality: widgetValue(node, "quality", 100),
        lossless: widgetValue(node, "lossless", true),
        png_compress_level: widgetValue(node, "png_compress_level", 4),
        effort: widgetValue(node, "effort", 4),
        remove_metadata: widgetValue(node, "remove_metadata", false),
        filename_pattern: widgetValue(node, "filename_pattern", "{date:%Y-%m-%d}/{seed}_ComfyUI"),
      }),
    });
    const data = await res.json();
    if (!data.ok) {
      console.error("[AIS] promote failed", data);
      return;
    }
    if (data.ingest_error) {
      console.warn("[AIS] File saved, but Assets registration failed:", data.ingest_error);
    }

    if (!preview && !node._aisPreview?.result && app.graph?.getNodeById(node.id) === node) {
      const output = {
        images: [{ filename: data.filename, subfolder: data.subfolder, type: data.type }],
      };
      app.nodeOutputs[node.id] = output;
      node.onExecuted?.(output);
      node.setDirtyCanvas?.(true, true);
    }
  } catch (err) {
    console.error("[AIS] promote exception", err);
  }
}

async function tryDesktopOpenPath(absPath) {
  if (!absPath) return false;
  const bridges = [window.electronAPI, window.api].filter(Boolean);
  for (const bridge of bridges) {
    try {
      if (typeof bridge.openPath === "function") {
        await bridge.openPath(absPath);
        return true;
      }
    } catch (err) {
      console.warn("[AIS] desktop openPath failed", err);
    }
  }
  // Fallback: relative to Comfy basePath via openFolder-style helpers is not
  // exposed for arbitrary subfolders — server open handles that.
  return false;
}

async function openOutputFolder(node) {
  const payload = {
    unique_id: String(node.id),
    filename_pattern: widgetValue(
      node,
      "filename_pattern",
      "{date:%Y-%m-%d}/{seed}_ComfyUI"
    ),
    format: widgetValue(node, "format", "png"),
  };
  try {
    // Resolve + mkdir only; Desktop electron open brings Explorer to foreground
    const res = await api.fetchApi("/ais/open_output", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ...payload, open: false }),
    });
    const data = await res.json();
    if (!data.ok) {
      console.error("[AIS] open_output failed", data);
      return;
    }
    if (await tryDesktopOpenPath(data.folder)) {
      return;
    }
    // Browser / no electronAPI: open from Python (Windows focus-restored)
    const res2 = await api.fetchApi("/ais/open_output", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ...payload, open: true }),
    });
    const data2 = await res2.json();
    if (!data2.ok) {
      console.error("[AIS] open_output failed", data2);
    }
  } catch (err) {
    console.error("[AIS] open_output exception", err);
  }
}

/** Comfortable default: ~2× a stock Save Image footprint. */
const DEFAULT_SIZE = [420, 520];

function applyDefaultSize(node) {
  if (node._aisSized) return;
  node._aisSized = true;
  const w = Math.max(node.size?.[0] || 0, DEFAULT_SIZE[0]);
  const h = Math.max(node.size?.[1] || 0, DEFAULT_SIZE[1]);
  node.setSize([w, h]);
}

function attachToolbar(node) {
  if (node._aisButtonsAttached) return;
  node._aisButtonsAttached = true;
  ensureStyles();

  // Order: Save → Open Output Folder → Info
  const promoteW = node.addWidget("button", "Save New", null, () => {
    promoteToAssets(node);
  });
  promoteW.serialize = false;
  node._aisPromoteWidget = promoteW;

  const namingWidget = node.addWidget("button", "Filename patterns", null, () => {
    void openNamingManager(node);
  });
  namingWidget.serialize = false;
  node._aisNamingWidget = namingWidget;
  setWidgetHidden(namingWidget, app.extensionManager?.setting?.get(SHOW_NAMING_SETTING) !== true);

  const openFolderW = node.addWidget("button", "Open Output Folder", null, () => {
    openOutputFolder(node);
  });
  openFolderW.serialize = false;

  const infoW = node.addWidget("button", "Info", null, () => {
    openInfoModal();
  });
  infoW.serialize = false;

  hookWidget(node, "iterate_mode", () => {
    syncSaveButton(node);
  });
  hookWidget(node, "format", syncFormatWidgets);
  hookWidget(node, "lossless", syncFormatWidgets);
  syncSaveButton(node);
  syncFormatWidgets(node);
  applyDefaultSize(node);
}

function updateIteratePreview(node, result) {
  let preview = node._aisPreview;
  if (!preview && result) {
    const element = document.createElement("div");
    element.className = "ais-preview";
    const frame = document.createElement("div");
    frame.className = "ais-preview-frame";
    const image = document.createElement("img");
    image.alt = "Iterate preview";
    image.draggable = false;
    const caption = document.createElement("div");
    caption.className = "ais-preview-caption";
    image.addEventListener("load", () => {
      caption.textContent = `${image.naturalWidth} x ${image.naturalHeight}`;
      if (preview.staleUrl) URL.revokeObjectURL(preview.staleUrl);
      preview.staleUrl = undefined;
    });
    image.addEventListener("error", () => {
      caption.textContent = "Error loading image";
    });
    frame.append(image);
    element.append(frame, caption);
    const widget = node.addDOMWidget(PREVIEW_WIDGET, PREVIEW_WIDGET, element, {
      serialize: false,
      margin: 0,
      getMinHeight: () => PREVIEW_MIN_HEIGHT,
      getHeight: () => "100%",
    });
    preview = node._aisPreview = { widget, image, caption };
  }
  if (!preview) return;

  preview.result = result;
  if (result) {
    const query = new URLSearchParams(result);
    const url = api.apiURL(`/ais/scratch?${query}`);
    fetch(url)
      .then((response) => {
        if (!response.ok) throw new Error(`Preview request failed (${response.status})`);
        return response.blob();
      })
      .then(async (blob) => {
        if (preview.result !== result) return;
        const objectUrl = URL.createObjectURL(blob);
        const image = new Image();
        try {
          image.src = objectUrl;
          await image.decode();
        } catch (error) {
          URL.revokeObjectURL(objectUrl);
          throw error;
        }
        if (preview.result !== result) {
          URL.revokeObjectURL(objectUrl);
          return;
        }
        if (preview.staleUrl) URL.revokeObjectURL(preview.staleUrl);
        preview.staleUrl = preview.objectUrl;
        preview.objectUrl = objectUrl;
        preview.image.src = objectUrl;
      })
      .catch((error) => console.warn("[AIS] failed to load iterate preview", error));
  } else {
    preview.image.removeAttribute("src");
    if (preview.objectUrl) URL.revokeObjectURL(preview.objectUrl);
    if (preview.staleUrl) URL.revokeObjectURL(preview.staleUrl);
    preview.objectUrl = undefined;
    preview.staleUrl = undefined;
  }
  setWidgetHidden(preview.widget, !result);
  growToFitWidgets(node);
}

async function copyIteratePreview(url) {
  try {
    // Start the clipboard write during the menu click, even if the PNG is still being fetched.
    const png = fetch(url).then((response) => {
      if (!response.ok) throw new Error(`Preview request failed (${response.status})`);
      return response.blob();
    });
    await navigator.clipboard.write([new ClipboardItem({ "image/png": png })]);
  } catch (error) {
    console.warn("[AIS] Copy Image failed", error);
    app.extensionManager?.toast?.add({
      severity: "warn",
      summary: "Could not copy image",
      detail: error.message,
      life: 4000,
    });
  }
}

app.registerExtension({
  name: EXT_NAME,
  settings: [
    {
      id: SHOW_NAMING_SETTING,
      category: ["Advanced Image Saver", "Naming", "Pattern manager"],
      name: "Show filename pattern manager button",
      type: "boolean",
      defaultValue: false,
      onChange: () => {
        for (const node of app.graph?._nodes || []) {
          if (node.comfyClass !== NODE_CLASS) continue;
          setWidgetHidden(
            node._aisNamingWidget,
            app.extensionManager?.setting?.get(SHOW_NAMING_SETTING) !== true
          );
          growToFitWidgets(node);
        }
      },
    },
    {
      id: DEFAULT_NAMING_SETTING,
      category: ["Advanced Image Saver", "Naming", "Default pattern"],
      name: "Default filename pattern for new nodes",
      type: "text",
      defaultValue: DEFAULT_FILENAME_PATTERN,
    },
  ],
  async beforeRegisterNodeDef(nodeType, nodeData) {
    if (nodeData.name !== NODE_CLASS) return;
    const onNodeCreated = nodeType.prototype.onNodeCreated;
    nodeType.prototype.onNodeCreated = function (...args) {
      const r = onNodeCreated?.apply(this, args);
      attachToolbar(this);
      const filename = getWidget(this, "filename_pattern");
      const preferred = app.extensionManager?.setting?.get(DEFAULT_NAMING_SETTING);
      if (filename?.value === DEFAULT_FILENAME_PATTERN && typeof preferred === "string" && preferred.trim()) {
        filename.value = preferred.trim();
      }
      queueMicrotask(() => {
        syncFormatWidgets(this);
        syncSaveButton(this);
        applyDefaultSize(this);
      });
      return r;
    };

    const onConfigure = nodeType.prototype.onConfigure;
    nodeType.prototype.onConfigure = function (...args) {
      const r = onConfigure?.apply(this, args);
      // Workflow may restore a custom size — don't force DEFAULT over saved size
      this._aisSized = true;
      queueMicrotask(() => {
        syncFormatWidgets(this);
        syncSaveButton(this);
      });
      return r;
    };

    const getExtraMenuOptions = nodeType.prototype.getExtraMenuOptions;
    nodeType.prototype.getExtraMenuOptions = function (canvas, options) {
      const extra = getExtraMenuOptions?.call(this, canvas, options);
      const preview = this._aisPreview;
      if (preview?.result && preview.image.naturalWidth &&
          typeof ClipboardItem !== "undefined" && navigator.clipboard?.write) {
        const url = preview.image.src;
        options.unshift({
          content: "Copy Image",
          callback: () => copyIteratePreview(url),
        });
      }
      return extra;
    };

    const onExecuted = nodeType.prototype.onExecuted;
    nodeType.prototype.onExecuted = function (output) {
      const result = output?.ais_iterate?.at(-1);
      const value = onExecuted?.call(this, output);
      if (result) {
        this.imgs = undefined;
        this.images = undefined;
      }
      updateIteratePreview(this, result);
      return value;
    };

    const onRemoved = nodeType.prototype.onRemoved;
    nodeType.prototype.onRemoved = function (...args) {
      const preview = this._aisPreview;
      if (preview?.objectUrl) URL.revokeObjectURL(preview.objectUrl);
      if (preview?.staleUrl) URL.revokeObjectURL(preview.staleUrl);
      if (preview) preview.result = undefined;
      return onRemoved?.apply(this, args);
    };
  },
});
