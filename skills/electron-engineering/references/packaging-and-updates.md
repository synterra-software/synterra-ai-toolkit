# Packaging and Updates

## Build

- Keep one build configuration as the source of truth for every target, and change it rather than adding
  per-platform scripts that drift apart.
- Declare the application identity — identifier, product name, version, icons, protocol schemes, file
  associations — in that configuration. The OS reads these from the installed application.
- Keep the installed Electron major, the build tooling, and native modules in step. Each major can change
  the packaging contract.
- Mark which files ship. Exclude development dependencies, sources, maps, and fixtures, and keep anything
  that must exist as a real file on disk outside the archive.
- Build every architecture the application ships, and treat each as its own artifact to verify.

## Signing and Notarization

- Sign every platform build, and notarize on macOS. An unsigned or unnotarized build is blocked or warned
  about on a user's machine, and auto-update and protocol registration stop working.
- Keep signing identities and credentials in the release environment's secret storage, never in the
  repository or the build configuration.
- Request the narrowest entitlements the features need, and justify any that weaken runtime hardening.
- Verify the signature and notarization of the produced artifact as a build step. Do not infer it from a
  successful build.

## Updates

- Use one update mechanism with a defined feed per channel, and keep channels separate so a prerelease
  never reaches stable users.
- Updates are only as trustworthy as their signatures. Serve the feed over TLS and let the updater verify
  the signature; never accept an update from a path or host a user or a page can influence.
- Decide and implement explicitly when the application checks, when it downloads, and when it installs.
  Do not interrupt the user's work to install.
- Handle the no-update, failed-check, and failed-download cases quietly. A broken update feed must not
  produce an error the user cannot act on.
- Make the version visible in the UI and in logs, so a report can be tied to a build.
- Keep a rollback plan: a way to stop a bad release from reaching more users, and a tested path for users
  already on it.
- Guard against a downgrade loop when the feed serves an older version than the one installed.

## Verification Before Release

- Run the packaged artifact on a clean machine or virtual machine, not only on a development machine
  where dependencies and certificates are already present.
- Test install, launch, update from the previous released version, protocol handlers, file associations,
  and uninstall.
- Confirm the hardening fuses are applied in the produced artifact.

## Check

Build every target, verify signature and notarization on the artifact, install it on a clean machine,
and update to it from the previous release. Confirm the version reported by the running application
matches the artifact.
