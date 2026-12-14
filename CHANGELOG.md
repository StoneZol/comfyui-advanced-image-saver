# Changelog

## 1.2.0

### Added

- Added a filename pattern manager with search, selection, editing, and deletion in one window. Patterns are saved in SQLite in the ComfyUI user directory.
- Added settings to show the pattern manager button and choose the default filename pattern for new nodes.

## 1.1.2

### Fixed

- Fixed iterate previews breaking when the same workflow branch runs again. The node displays the latest result and keeps the previous image visible while the next one loads.
- Kept the previous preview available briefly during a rerun, so an in-flight image request can finish after the new result replaces the cached frame.

## 1.1.1

### Fixed

- Restored the **Copy Image** context menu action for iterate previews so the displayed image can be copied to the clipboard.

## 1.1.0

### Changed

- Iterate mode keeps the last generated frame in memory and shows it inside the node. **Save to Assets** is the only step that writes an image to disk and adds it to Assets in this mode.
- **Save to Assets** exports the cached frame with the current format, quality, and metadata settings. Saved images are registered as job outputs on supported ComfyUI versions, and the Assets list refreshes after saving.

### Fixed

- Restored missing in-node previews for iterate mode in ComfyUI Nodes 2.0.
- Iterate previews refresh on each run in Nodes 2.0. Each frame has its own preview URL, so ComfyUI displays the latest frame.
- The iterate preview fills the available space when the node is resized. The image stays centered, preserves its aspect ratio, and shows its dimensions below the preview.
