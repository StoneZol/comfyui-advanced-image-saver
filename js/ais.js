import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";

const EXT_NAME = "Comfy.AdvancedImageSaver";
const NODE_CLASS = "AdvancedImageSaver";

const INFO_HTML = `
<div class="ais-info">
  <h2>Advanced Image Saver</h2>

  <h3>iterate_mode</h3>
  <ul>
    <li><b>OFF</b> — unique files in <code>output/</code>, native Assets indexing (like Save Image).</li>
    <li><b>ON</b> — overwrite one scratch file in <code>temp/</code> (no output clutter, no Assets spam).
        <b>Save to Assets</b> copies the current scratch to a unique <code>output/</code> file and
        registers it in Assets — <b>without</b> starting a new generation.</li>
  </ul>

  <h3>Filename pattern</h3>
  <p>Tokens: <code>{seed}</code> <code>{steps}</code> <code>{cfg}</code> <code>{sampler}</code>
  <code>{scheduler}</code> <code>{denoise}</code> <code>{model}</code> <code>{checkpoint}</code>
  <code>{width}</code> <code>{height}</code> <code>{date}</code> <code>{time}</code>
  <code>{datetime}</code> <code>{counter}</code> <code>{batch}</code>.</p>
  <p>Optional format: <code>{date:%Y-%m-%d}</code>, <code>{seed:05d}</code>. Use <code>/</code> for subfolders.</p>
  <p>Missing tokens become <code>unknown</code>.</p>
  <p>Example: <code>{date:%Y-%m-%d}/{seed}_{cfg}_shot</code></p>

  <h3>Formats &amp; limits</h3>
  <ul>
    <li><b>PNG</b> — lossless; uses <code>png_compress_level</code> (0–9). Best for workflow DnD.</li>
    <li><b>JPG</b> — no alpha (flattened on white). Quality 1–100. Workflow DnD not native.</li>
    <li><b>WebP</b> — max side <b>16383px</b>. Quality / lossless / effort. Native DnD if metadata kept.</li>
    <li><b>AVIF</b> — smaller files, slower encode. Native DnD if metadata kept. Needs pyvips/libheif.</li>
    <li><b>TIFF</b> — archival; DnD workflow restore not native.</li>
  </ul>

  <h3>Metadata</h3>
  <p><code>remove_metadata</code> strips prompt/workflow. Also respects Comfy <code>--disable-metadata</code>.
  Embedded metadata follows Comfy’s native layout so PNG/WebP/AVIF drag-and-drop restore works without a custom handler.</p>

  <h3>Engine</h3>
  <p>Encoding prefers <b>pyvips</b> (same engine as Sharp). Falls back to Pillow if pyvips is missing.</p>
</div>
`;

function ensureStyles() {
  if (document.getElementById("ais-styles")) return;
  const style = document.createElement("style");
  style.id = "ais-styles";
  style.textContent = `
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

function syncPromoteVisibility(node) {
  const iterate = getWidget(node, "iterate_mode");
  const btn = node._aisPromoteWidget;
  if (!btn) return;
  const on = !!(iterate && iterate.value);
  setWidgetHidden(btn, !on);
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

async function promoteToAssets(node) {
  console.log("[AIS] Save to Assets clicked, node.id=", node.id);
  try {
    const payload = { unique_id: String(node.id) };
    console.log("[AIS] POST /ais/promote", payload);
    const res = await api.fetchApi("/ais/promote", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const text = await res.text();
    let data;
    try {
      data = JSON.parse(text);
    } catch (_) {
      console.error("[AIS] non-JSON response", res.status, text);
      alert(`Save to Assets failed: HTTP ${res.status}\n${text.slice(0, 400)}`);
      return;
    }
    console.log("[AIS] promote response", res.status, data);
    if (!data.ok) {
      alert(`Save to Assets failed: ${data.error || res.status}`);
      return;
    }
    const where = data.subfolder ? `${data.subfolder}/${data.filename}` : data.filename;
    if (data.ingested) {
      console.log("[AIS] registered OK", data.ingest, "job_id=", data.job_id);
      // GraphView listens for this → assetsStore.updateHistory()
      try {
        api.dispatchEvent(
          new CustomEvent("execution_success", {
            detail: { prompt_id: data.job_id, timestamp: Date.now() },
          })
        );
        console.log("[AIS] dispatched execution_success for Assets refresh");
      } catch (e) {
        console.warn("[AIS] could not dispatch execution_success", e);
      }
      app.ui?.showMessage?.(`Saved + Assets: ${where}`);
      if (!app.ui?.showMessage) alert(`Saved + Assets:\n${where}`);
    } else {
      console.warn("[AIS] disk OK, Assets register failed", data.ingest);
      alert(
        `Saved to output:\n${where}\n\nAssets register failed — see Comfy console [AIS] lines.\n` +
          `${data.ingest?.error || JSON.stringify(data.ingest || {}, null, 2)}`
      );
    }
  } catch (err) {
    console.error("[AIS] promote exception", err);
    alert(`Save to Assets failed: ${err}`);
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

function loadIteratePreview(node, uniqueId) {
  const uid = String(uniqueId ?? node.id);
  const url = api.apiURL(`/ais/scratch?unique_id=${encodeURIComponent(uid)}&t=${Date.now()}`);
  const img = new Image();
  img.onload = () => {
    node.imgs = [img];
    node.images = undefined;
    // Keep room for the bitmap; don't shrink after load
    growToFitWidgets(node);
    node.setDirtyCanvas?.(true, true);
  };
  img.onerror = () => {
    console.warn("[AIS] failed to load iterate scratch preview", url);
  };
  img.src = url;
}

function attachToolbar(node) {
  if (node._aisButtonsAttached) return;
  node._aisButtonsAttached = true;
  ensureStyles();

  // Native LiteGraph buttons stay inside the node bounds (unlike a raw DOM bar).
  const infoW = node.addWidget("button", "Info", null, () => {
    openInfoModal();
  });
  infoW.serialize = false;

  const promoteW = node.addWidget("button", "Save to Assets", null, () => {
    promoteToAssets(node);
  });
  promoteW.serialize = false;
  node._aisPromoteWidget = promoteW;

  hookWidget(node, "iterate_mode", () => {
    syncPromoteVisibility(node);
  });
  hookWidget(node, "format", syncFormatWidgets);
  hookWidget(node, "lossless", syncFormatWidgets);
  syncPromoteVisibility(node);
  syncFormatWidgets(node);
  applyDefaultSize(node);
}

app.registerExtension({
  name: EXT_NAME,
  async beforeRegisterNodeDef(nodeType, nodeData) {
    if (nodeData.name !== NODE_CLASS) return;
    const onNodeCreated = nodeType.prototype.onNodeCreated;
    nodeType.prototype.onNodeCreated = function (...args) {
      const r = onNodeCreated?.apply(this, args);
      attachToolbar(this);
      queueMicrotask(() => {
        syncFormatWidgets(this);
        syncPromoteVisibility(this);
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
        syncPromoteVisibility(this);
      });
      return r;
    };

    const onExecuted = nodeType.prototype.onExecuted;
    nodeType.prototype.onExecuted = function (message) {
      const r = onExecuted?.apply(this, arguments);
      // iterate_mode: backend returns ais_iterate + empty images (no Assets spam)
      const iter = message?.ais_iterate?.[0];
      if (iter) {
        loadIteratePreview(this, iter.unique_id ?? this.id);
      }
      return r;
    };
  },
});
