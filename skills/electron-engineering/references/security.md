# Security

Electron gives web content a path to the operating system, so a renderer defect becomes a host compromise.
These rules are invariants; check their current defaults and names against the installed major.

## Renderer Settings

- Keep `contextIsolation` enabled, `nodeIntegration` disabled, and `sandbox` enabled for every window and
  view. Enabling `nodeIntegration` switches the sandbox off for that renderer.
- Never enable `nodeIntegration`, `nodeIntegrationInSubFrames`, or `nodeIntegrationInWorker` for content
  the application does not author.
- Leave `webSecurity` on and `allowRunningInsecureContent` off. Disabling either to make a request work is
  a bug in the request, not in the setting.
- Do not re-enable removed or deprecated escape hatches to avoid a refactor. Prefer the current view API
  over a deprecated one, and verify which the installed major provides.
- Expose capabilities through `contextBridge` only. The bridge is the entire trust boundary: no
  `ipcRenderer`, no Node module, no raw event object, no open-ended invoke wrapper that forwards any
  channel the page names.

## Remote and Third-Party Content

- Load remote content in its own view with no preload, so it can never reach the application's bridge.
- Give it its own session or partition, so its cookies, storage, and permissions stay separate from the
  application's.
- Deny permission requests by default and allow only the ones the feature needs, per origin.
- Control navigation explicitly: handle window-open requests and deny them by default, and cancel
  navigations and redirects that leave the expected origin.
- Hand external links to the OS browser, and only after checking the scheme against an allowlist.
  Never pass a renderer-supplied URL straight to the shell.
- Serve a restrictive Content Security Policy for the application's own pages and avoid inline script.
- Treat anything arriving from outside the application as hostile input: deep links, protocol URLs,
  dropped files, pasted content, command-line arguments, and update metadata.

## Packaged Hardening

- Apply the build-time fuses that remove the ways a packaged application can be turned into a general
  Node runtime: running as Node, Node CLI inspect arguments, and `NODE_OPTIONS`. Without them the signed
  application is a privileged interpreter for anyone on the machine.
- Enable loading only from asar and asar integrity validation, so swapped application code does not run
  under the application's signature and entitlements.
- Keep secrets out of the bundle. Anything inside the package ships to users; asar is not encryption.
- Request the narrowest OS entitlements and permissions the features need.

## Staying Patched

- Electron majors ship roughly every eight weeks, and only the most recent few are supported. Running an
  unsupported major means shipping an unpatched Chromium and Node to users.
- Treat the Electron upgrade as recurring security work with a scheduled owner, not as optional
  maintenance. Read the breaking-changes notes for each major crossed, then verify in a packaged build.
- Keep native modules and build tooling current with the Electron major so a security upgrade is never
  blocked by a module that cannot rebuild.

## Example

```ts
// ✅ remote content: no preload, own session, navigation and permissions controlled
const dashboard = new WebContentsView({
  webPreferences: { partition: "persist:dashboard", contextIsolation: true, sandbox: true },
});
dashboard.webContents.setWindowOpenHandler(({ url }) => {
  openExternalIfAllowedScheme(url);                 // scheme allowlist, then the OS browser
  return { action: "deny" };
});
dashboard.webContents.session.setPermissionRequestHandler((_c, _p, grant) => grant(false));

// ❌ a bridge that forwards any channel the page asks for is no boundary at all
contextBridge.exposeInMainWorld("api", { invoke: (channel, ...args) => ipcRenderer.invoke(channel, ...args) });
```

## Check

Confirm every window and view's `webPreferences`, that no remote content has a preload or shares the
application's session, that navigation and external links are filtered, that the fuses are applied in the
build, and that the installed Electron major is still supported.
