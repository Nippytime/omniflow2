# OmniFlow 2 — Windows-native roadmap

Repository: Nippytime/omniflow2. Control issue [#2](https://github.com/Nippytime/omniflow2/issues/2), draft [PR #1](https://github.com/Nippytime/omniflow2/pull/1), branch `work/windows-automation`. The inherited working Studio and chain baseline is e0a2f38; the original main/dev remain untouched pending verified checks.

## Current implementation

- Native window selector, HWND/PID/process lifetime/class identity, original client pixels and DPI-aware guarded Win32 mouse/key dispatch.
- Explicit native workflow viewport; shared detector and workflow storage preserve the old Android canvas behavior. Native layouts are not squeezed into portrait. Resize fails closed until the recorded client size is restored.
- Shared state-first runtime and priority chains; fixed/matched clicks, left/right/middle buttons, double-clicks, keys, waits and completion counts. Repeated clicks or keys check a fresh recognition frame, support interval/count/timeout and stop issuing input on condition loss or WAIT priority.
- Initial Windows dashboard and screenshot-based state recorder reuse the existing zone and OCR/color/pixel condition editors. New workflows and chains live in `%LOCALAPPDATA%/OmniFlow2`, separate from OmniFlow. Chain editor supports Dynamic/Timed/Run-count stages. Single-workflow dry run defaults to no input.
- Dedicated setup and launcher, with a separate virtual environment. This is a first native authoring/runtime implementation, not a production-certified replacement for every Studio feature.

## Launch and first workflow

1. On Windows, check out `work/windows-automation`.
2. Run `setup-windows.bat` (64-bit Python 3.12 or 3.13).
3. Open `start-windows.bat`. No MuMu or ADB is needed.
4. Open a target application, select its visible window and create a workflow.
5. Record a state; draw a distinctive reference image or add visual conditions. For moving targets, enable search and optionally draw a bounded search region. Add one or more actions, including repeated clicks or keys.
6. Save additional states as needed. Start a dry run first and verify recognition decisions. For real input explicitly enable it, start the workflow and focus its target within three seconds.
7. Hold F12 or use STOP to request cancellation. Real input is foreground-only and may stop when focus or the window geometry changes. Do not use the tool for unattended real input until hardware safety testing succeeds.

Read-only native capture diagnostics remain available through `python tools/windows_capture.py` and its `--hwnd` option.

## Remaining implementation and verification

- Existing-state editing and reordering parity, full action editor parity, live screenshot preview, matching evidence and performance telemetry.
- Shortcuts, text entry, scroll, drag, hold, explicit until rules, pause/resume, robust target reconnection and process/window relaunch, persisted target selection, schedules, backup/restore and profiles.
- Evaluate native Windows Graphics Capture and UI Automation where appropriate. Background input support is application-specific; no bypass of protected content, integrity boundaries or foreground checks.
- Validate actual Windows capture/dispatch, DPI/multi-monitor behavior, minimized/occluded windows, emergency cancellation latency, sustained capture FPS and end-to-end workflows/chains.
- Exact-head GitHub Actions checks, full Qt suites, packaging and real-app acceptance. Existing regression gates remain mandatory. No merge on missing checks.

## Validation state

The retrieved local engine/chain/repeat/target regression subset passed 101 tests with one Windows-only test skipped before this GUI increment. Local environment has no PySide6 or native Windows session; the GUI requires offscreen Qt and real-Windows verification. GitHub Issues are enabled; Actions still had no registered workflows or runs at the last inspection. The available connectors cannot enable repository-level Actions settings. No CI success or hardware acceptance is claimed.

## Shared original interface

The Windows launcher now uses the original charcoal/gold stylesheet and the original OmniStudio editor with a native capture provider. The Dashboard has an application selector, workflow/chain controls, single foreground session, captured-frame preview, activity history, pause/resume and run metrics. The Workflow Library opens the original Studio for recording, editing, recognition tests, undo/redo and state order. Native click, moving-image click, key repeat and limits are edited inside THEN actions. Scheduling, backup parity, drag/hold/shortcut/scroll and native capture performance remain open. Only one active physical-input session is supported. The preview displays actual detector frames, not an independently verified high-FPS stream. Native Windows and Qt acceptance remains required.

The simplified native state dialog has been removed; its fixed-click regression now exercises the shared Studio, and a separate regression covers native moving-image repeat save/load and replay. Local retrieved subset: 101 passed, 3 skipped (two Qt modules, one Windows-only ABI case), 127 subtests passed, compilation passed. No full CI or hardware claim. The native dashboard intentionally supports one physical foreground session; original scheduling and preset parity are not yet implemented.


## Live capture and resizable client geometry

Native window capture uses current visible desktop pixels within the physical client rectangle, without the old HWND rendering path. Minimized, covered, offscreen, or moving-during-capture clients are rejected rather than returning a cached image. Native Studio includes a separate Live application preview and Capture in 3 seconds. Switch to the target during the countdown, then return to Studio to edit the captured frame. Preview never mutates saved or draft templates. Each workflow retains its original coordinate canvas; new client images are resampled for recognition and input coordinates are mapped to current physical client dimensions. Window resizing invalidates prior recognition and requires reconfirmation. Proportional changes are supported; responsive layout reflow or differing icon sizes can still require moving-image search or additional recognition states. Occluded/minimized window capture and independent compositor streaming are not implemented. Windows hardware validation remains necessary.
