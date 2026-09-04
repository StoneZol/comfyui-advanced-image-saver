# Advanced Image Saver

ComfyUI custom node: save images as **PNG / JPG / WebP / AVIF / TIFF** with quality controls, optional workflow metadata, `{seed}`-style filename patterns, and **iterate_mode** (overwrite one scratch file, then promote keepers to Assets).

Encoding prefers **pyvips** (same engine as Sharp), with Pillow fallback.

## Features

| Feature | Behavior |
| --- | --- |
| Formats | `png`, `jpg`, `webp`, `avif`, `tiff` |
| Quality | `quality` for JPG/WebP/AVIF; `png_compress_level` for PNG; `lossless` + `effort` for WebP/AVIF |
| Metadata | Embed or strip Comfy prompt/workflow (native layout → PNG/WebP/AVIF drag-and-drop restore) |
| Filename pattern | `{seed}`, `{steps}`, `{cfg}`, `{date:%Y-%m-%d}`, … — see **Info** on the node |
| `iterate_mode` | **OFF**: unique files in `output/` (native Assets). **ON**: overwrite scratch in `temp/`; **Save to Assets** copies current image to unique `output/`, registers it, and injects a history job so the Assets sidebar updates — no new generation |
| Info | In-node **Info** modal with tokens, limits (e.g. WebP max side 16383), and mode notes |

## Install

```bash
cd ComfyUI/custom_nodes
git clone https://github.com/StoneZol/comfyui-advanced-image-saver.git
cd comfyui-advanced-image-saver
# into the same Python env ComfyUI uses:
pip install -r requirements.txt
```

Restart ComfyUI. Node menu: **image → Advanced Image Saver**.

> If `pyvips` fails to load, the node still runs via Pillow (AVIF may need an extra plugin or a working pyvips build).

## iterate_mode

1. Leave **iterate_mode** off for normal unique saves into `output/`.
2. Turn it **on** while tuning: each run overwrites `temp/AIS_iterate_<nodeId>.<ext>` — `output/` does not fill up.
3. When you like a frame, click **Save to Assets** on the node → unique name from your pattern → written to `output/` and ingested into Desktop Assets when available.

## License

MIT — see [LICENSE](LICENSE).
