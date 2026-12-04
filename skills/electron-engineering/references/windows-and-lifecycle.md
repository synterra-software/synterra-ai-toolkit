# Windows and Lifecycle

## Application Lifecycle

- Create windows only after the application reports ready, and register handlers for events that can
  fire earlier at module load so nothing is missed during startup.
- Queue work that arrives before ready — protocol URLs, file-open requests, command-line arguments — and
  replay it once the application is ready.
- Take the single-instance lock before any startup work, and in the second-instance handler focus the
  existing window and process whatever the new invocation carried.
- Decide deliberately what closing the last window means. On macOS an application normally keeps running;
  elsewhere it usually exits. An application with a tray or background role keeps running everywhere.
- Handle the macOS re-activation event by showing or recreating a window.
- Do cleanup on the quit events, and keep it bounded: a handler that awaits indefinitely blocks the quit.

## Windows and Views

- Create windows hidden and show them when their content is ready, so no empty frame appears.
- Set a background colour matching the application's theme to avoid a flash before first paint.
- Keep window bounds and display state persisted and validated on restore; a saved position can land
  off-screen when monitors change.
- Attach native dialogs to the window they belong to, so they appear as sheets where the platform expects.
- Lay out embedded views explicitly, including on window resize, and prefer the current view API over a
  deprecated one.
- Keep one owner for window state. A window created by a tray click, a deep link, or a dock activation
  must converge on the same state as one created normally.

## Platform Differences

- Menus, tray behaviour, window controls, dock and taskbar behaviour, and default shortcuts differ by
  platform. Implement each explicitly rather than assuming the development machine's behaviour.
- Keep a reference to the tray object for the lifetime it should live, or the icon disappears when it is
  collected. Use a template image on macOS so the icon follows the menu bar's appearance.
- Register protocol handlers for both the packaged application and the development run, which need
  different arguments, and verify the packaged build: the OS reads the scheme from the installed
  application, not from the running process.
- Deliver the deep link from the path each platform uses — an event on macOS, process arguments and the
  second-instance handler on Windows — and route both into one handler.
- Validate every deep link against an expected shape before acting. Any web page can open a registered
  scheme, so treat the URL and each of its parts as untrusted.

## Crashes and Resilience

- Handle renderer and child-process termination: log the reason, and either recreate the view or show a
  recoverable error. An unhandled renderer crash leaves a blank window.
- Handle failed loads for both local and remote content, and distinguish a user-visible failure from a
  transient one worth retrying.
- Catch unhandled rejections and exceptions in main. An unhandled error in main takes the whole
  application down.
- Do not let a crashed embedded view take the application with it; isolate it and reload it on its own.

## Check

Exercise cold start, a second launch, a deep link both cold and while running, tray and dock activation,
closing the last window, and quit — in a packaged build on every target platform. Confirm the application
survives a renderer crash and a failed content load.
