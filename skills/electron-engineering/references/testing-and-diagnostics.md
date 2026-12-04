# Testing and Diagnostics

## What to Test Where

- Test main-process logic as plain modules: payload validation, deep-link parsing, path resolution, state
  transitions, migrations. Keep that logic out of event handlers so it can be called directly.
- Test the renderer with the repository's existing component tooling, against a stubbed bridge rather
  than a live IPC channel.
- Test the bridge contract itself: that the preload exposes what the renderer expects, and that main
  handles every channel the preload can call. A typed shared module plus a test over its channel list
  catches the mismatch that only appears at runtime.
- Drive the assembled application through Electron's own test driver for the paths that only exist when
  the processes run together: window creation, IPC round trips, menus, lifecycle.
- Do not claim platform behaviour is verified from a development run. Protocol handlers, signing, paths,
  permissions, and updates behave differently in a packaged build.

## Writing Desktop Tests

- Launch the built application in the test, assert on windows and their content, and close it in teardown
  so a failure does not leave a process behind.
- Point the test at a disposable user-data directory so tests neither read nor corrupt real user state,
  and each run starts from a known state.
- Wait for observable conditions — a window appearing, content loading, a value arriving — not for
  elapsed time.
- Stub the update feed and any external service. Never let a test reach a real release channel.
- Cover the failure paths that matter on a desktop: a cancelled native dialog, an unwritable location, a
  missing file, a denied permission, a crashed renderer.

## Diagnostics

- Log from main to a file in the logs directory with rotation, and keep the level configurable. Console
  output is invisible to a user running a packaged application.
- Make logs useful and safe: include the version, platform, and architecture; exclude secrets, tokens, and
  user content.
- Enable crash reporting for main and renderers, and know where reports land locally when no collector is
  configured.
- Give the user a way to reach their logs, so a bug report can arrive with evidence.
- When a failure appears only in the packaged build, suspect the differences that packaging introduces:
  paths, the read-only bundle, the archive, signing and entitlements, fuses, and missing development
  dependencies.

## Check

Run the repository's test commands, then exercise the changed behaviour in a packaged build. Confirm the
bridge contract is covered on both sides, tests use a disposable user-data directory and leave no process
running, and logs carry the version without carrying secrets.
