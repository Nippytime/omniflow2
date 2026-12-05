# OmniFlow 2 — Windows-native roadmap

Repository: Nippytime/omniflow2. Inherited baseline: e0a2f38 (existing visual Studio and chain scheduler). The fork's dev/main were 466 commits behind the working branch at kickoff. Issues are disabled (GitHub 410); use the draft PR and this plan as durable progress until enabled.

## Product goal

A standalone Windows automation application with no MuMu or ADB requirement. Select a particular window, record OCR/image/color/pixel conditions and actions, and run the existing state-first workflows and priority chains. Retain the original product's behavior and never modify its saved files.

## Milestones

1. **Native target and repeat primitive — initial implementation.** Enumerate visible windows, bind HWND/PID/process lifetime/class, capture native client pixels using Pillow HWND capture, dispatch foreground click/key via Win32 SendInput. Repeated action uses a newly captured frame per dispatch; condition loss, cancellation, stale capture, timeout, count limit, or missing target stops it. Read-only CLI for capture validation. Unit tests for repeat decisions; actual Win32 behavior not verified.
2. **Geometry and shared recognition.** Replace implicit 540×960 portrait assumptions with explicit workflow viewport/version and per-target native geometry. Preserve the original image/OCR matching engine, not a second parallel engine. Keep legacy manifests compatible; prevent implicit cross-platform imports. Record arbitrary aspect ratio client screenshots, moving anchors, OCR zones, color and negative predicates.
3. **Desktop action integration.** Integrate repeat primitive into the existing action-chain editor and runner, including fixed/matched click, keyboard repeats, shortcuts, Unicode text, scroll, drag, hold, button selection, count/time/while/until limits, per-action interval, and explicit timeout/failure transitions. Stop matching immediately on condition change; no input queued from previous matches. Add global emergency stop and foreground ownership; release held inputs on every exit.
4. **Windows dashboard and Studio.** Native window selector (title/process/class/handle), capture/preview, region and point editing, dry-run and match diagnostics, repeat controls and easy presets. Use isolated %LOCALAPPDATA%/OmniFlow2. Remove emulator-specific UI/dependencies from desktop launch, preserve original installation. Save window selectors rather than assuming handles persist. Retain priority chains Dynamic/Timed/Run count, schedules and session metrics.
5. **Compatibility and performance.** Evaluate Windows Graphics Capture for sustained low-latency preview, UI Automation for supported controls, background input only where supported and explicitly chosen. Do not silently activate windows, bypass capture protections or claim all apps support background actions. Test real standard apps, browser, custom-rendered windows, multi-monitor mixed DPI, resize, occlusion, focus changes, protected/elevated targets, and emergency stop. Measure capture FPS, input rate and stop latency. Existing regression gates remain mandatory.

## Initial smoke test

On Windows from the repository root:

    python -m pip install -r requirements-desktop.txt
    python tools/windows_capture.py
    python tools/windows_capture.py --hwnd 0x123456 --output capture.png

Replace the example HWND with a listed value. The tool captures only; it never sends input. Inspect image size/content and compare with the actual client. The native adapter and RepeatAction are not wired to Studio yet. Initial capture may be unavailable for minimized, protected or custom-rendered windows; HWND capture is not a guaranteed high-FPS compositor stream. Physical foreground input is subject to Windows focus races and integrity restrictions. No background automation or actual desktop workflow execution is claimed at this checkpoint.
