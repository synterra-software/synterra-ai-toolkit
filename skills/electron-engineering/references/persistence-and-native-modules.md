# Persistence and Native Modules

## Locations

- Resolve every path through the application's own path API. Never build a path from a home directory,
  the current working directory, or a path relative to the bundle.
- Keep user data, caches, logs, and temporary files in their proper directories, so the OS can clear
  caches and back up data correctly.
- Treat the application bundle as read-only. A development run may let a write succeed where the packaged,
  signed application will not.
- Keep paths in main. A renderer receives a display name or an opaque handle, never a path it can send
  back to be acted on.

## Settings and User Data

- Keep one owner and one schema for persisted settings, and version it. Migrate forward on read and
  tolerate a file written by an older or newer build.
- Validate persisted data on load. A settings file is user-writable, so treat it as untrusted input
  rather than as a typed object.
- Write atomically — a temporary file plus a rename — so an interrupted write cannot leave a truncated
  file that bricks startup.
- Never let a corrupt or unreadable store block startup. Fall back to defaults, report it, and keep the
  broken file for diagnosis.

## Secrets

- Store tokens and credentials through the OS keychain integration, and check that encryption is
  actually available before relying on it.
- Have a defined behaviour when the keychain is unavailable: keep the secret in memory for the session,
  and tell the user it was not persisted. Never silently fall back to plaintext.
- Keep the secret in main. The renderer asks whether it is signed in and triggers sign-in and sign-out; it
  never reads the secret back.
- Attach credentials to outbound requests in main, or scope header injection to one origin. Do not inject
  the application's token into third-party content.
- Keep secrets out of logs, crash reports, error messages, and IPC results.

## Databases and Native Modules

- Prefer a dependency that ships prebuilt binaries for the Electron targets in use. A module that must
  compile on the user's machine does not belong in a desktop application.
- Rebuild native modules against Electron's own ABI, not the system Node, and rebuild for every target
  architecture that is shipped, including both macOS architectures.
- Keep native modules unpacked from the archive where the platform requires a real file on disk for a
  loadable binary.
- Open a database only in main or in a utility process, and keep one connection owner. Several processes
  writing one local database file corrupt it.
- Run schema migrations on startup before any feature reads, make them idempotent, and keep a recovery
  path for a failed migration.
- Treat a native module as part of the Electron upgrade: verify it builds and loads on the new major
  before shipping.

## Check

Verify the changed read and write paths in a packaged build, with a missing store, a corrupt store, and
one written by the previous version. Confirm no secret reaches a renderer, a log, or a crash report, and
that every native module loads in the packaged application on each target.
