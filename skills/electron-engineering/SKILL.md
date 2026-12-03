---
name: electron-engineering
description: Always use for any Electron work — main and renderer processes, preload and contextBridge, IPC, window and application lifecycle, native OS integration, tray and menus, deep links, local persistence and secrets, native modules, packaging, code signing, auto-update, and desktop testing. Load it together with `software-engineering` and `frontend-engineering`, add `react-engineering` when the renderer is React, and add `backend-engineering` when the application also owns a server, a database, or background jobs.
---

# Electron Engineering

Apply `software-engineering` and `frontend-engineering` first, then this skill for every Electron change;
add `react-engineering` for a React renderer. Preserve the installed Electron major, the process layout,
the preload contract, the build tooling, and the repository's conventions.

## Establish the project model first

Electron bundles its own Chromium and Node, so its APIs, defaults, and deprecations move with the major.
Before changing code, read `package.json`, the build configuration, the main entry, every preload, and
the `webPreferences` of each window and view. Use the installed version's own documentation rather than
remembered defaults.

Classify the work by the process that owns it:

1. **Main** — a single Node process. It owns windows, the OS, the filesystem, secrets, and privileged work.
2. **Renderer** — one Chromium process per page. Untrusted by design; it owns UI only.
3. **Preload** — the only bridge. It runs before the page with limited Node access.
4. **Utility or worker** — separate processes for CPU-bound or crash-prone work.

A capability belongs to the most restricted process that can own it. Privilege moves toward main, never
outward.

## Read Before Work

- Process ownership, IPC contracts, blocking work, sender and lifetime checks: [Process Model and IPC](references/process-model-and-ipc.md)
- `webPreferences`, remote content, navigation, permissions, CSP, fuses, staying on a patched Electron: [Security](references/security.md)
- Application and window lifecycle, platform differences, single instance, deep links, tray, menus, crashes: [Windows and Lifecycle](references/windows-and-lifecycle.md)
- Application paths, settings, secrets, databases, native modules: [Persistence and Native Modules](references/persistence-and-native-modules.md)
- Build targets, asar, signing, notarization, auto-update, release channels: [Packaging and Updates](references/packaging-and-updates.md)
- Automated tests, logs, crash reports, packaged-only failures: [Testing and Diagnostics](references/testing-and-diagnostics.md)

Read every matching reference.

## Non-Negotiable

- Treat every renderer as untrusted. Validate each IPC payload in main, and never accept a filesystem
  path, URL, command, or privilege decision from a renderer.
- Keep `contextIsolation` on, `nodeIntegration` off, and `sandbox` on. Enabling `nodeIntegration`
  disables the sandbox for that renderer.
- Expose a narrow, typed API through `contextBridge`. Never expose `ipcRenderer`, a Node module, or the
  raw event object to page code.
- Stay on a supported Electron major. Majors ship roughly every eight weeks and only the most recent few
  receive fixes, so an outdated major ships an unpatched Chromium to users.
- Do not block main. It is shared by every window, so CPU-bound or large synchronous work belongs in a
  utility process, a worker thread, or a stream.
- Keep remote and third-party content in its own process with no preload, its own session, and explicit
  navigation and permission handling.
- Keep secrets in the OS keychain through `safeStorage`, never in a plain settings file, and never hand
  them to a renderer that does not need them.
- Ship signed and notarized builds with the hardening fuses applied. Auto-update and protocol
  registration both depend on a correctly signed application.
- Verify platform behavior in a packaged build. A development run proves nothing about paths, signing,
  protocol handlers, or updates.

## Check

Run the repository's lint, type, and test commands, then build the application. Exercise the changed
behavior in a packaged build on every target platform, and confirm the process boundaries, IPC contracts,
and lifecycle paths still hold.
