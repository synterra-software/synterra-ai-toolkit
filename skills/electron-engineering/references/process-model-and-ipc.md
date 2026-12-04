# Process Model and IPC

## Ownership

- Keep privileged work in main: the filesystem, secrets, OS APIs, child processes, and requests that
  carry credentials.
- Keep the renderer to UI and user intent. It asks main to act; it does not act itself.
- Keep the preload minimal — declare the API surface, forward calls, translate events — and put no
  product logic in it.
- Give each capability one owner. Do not let main and the renderer both decide the same thing.
- Use a utility process for CPU-bound, memory-heavy, or crash-prone work, and for anything that must not
  take the application down with it.

## Main Is Shared

- Every window stalls while main is busy. Treat main as a scheduler, not a worker.
- Keep large parsing, serialization, encoding, compression, hashing, and image work out of main, or move
  it to a utility process, a worker thread, or a stream.
- Prefer the asynchronous filesystem and child-process APIs. A synchronous call in main freezes every
  window, including ones unrelated to the task.
- Bound what a single IPC call can ask for: payload size, item count, and a timeout.

## IPC Contracts

- Use `invoke` and `handle` for request and response, `send` and `on` for one-way events. Do not simulate
  a return value with a pair of one-way messages.
- Declare channels and payload types in one shared module that main, preload, and renderer all import.
- Validate every payload in main against that contract before acting on it. A renderer can be wrong or
  compromised.
- Return typed results that include expected failures. Do not leak internal errors, stack traces, or
  absolute paths to a renderer.
- Never take a filesystem path, URL, shell command, or capability flag from a renderer. Main resolves
  those from its own state or from a native dialog it opened itself.
- Keep privileged state in main and send the renderer only what it renders.
- Pass plain serializable data. Functions, class instances, and native handles do not cross the boundary.

## Senders and Lifetimes

- Check the sender on every privileged handler: it must be the main frame of a page the application owns,
  never an embedded, remote, or child frame.
- Register handlers once, and remove the handlers and listeners belonging to anything that goes away.
  Give the renderer an unsubscribe function and use it on cleanup.
- Guard every send and every call into a window, view, or `webContents` with a destroyed check. A window
  can close while an asynchronous operation is still running.
- Drop destroyed windows and views from module state instead of holding stale references.

## Example

```ts
// ❌ the renderer names the path, so a compromised page reads or reveals anything
ipcMain.handle("file:reveal", (_event, path: string) => shell.showItemInFolder(path));

// ✅ main owns the path; the renderer only expresses intent
ipcMain.handle(Channel.RevealExport, (event) => {
  assertOwnMainFrame(event);                       // sender identity first
  const target = lastExportByContents.get(event.sender.id);
  if (!target) return false;
  shell.showItemInFolder(target);
  return true;
});

// ✅ progress that survives a window closing mid-operation
const report = (done: number): void => {
  if (event.sender.isDestroyed()) return;
  event.sender.send(Channel.ExportProgress, { done, total });
};
```

## Check

Confirm each capability sits in the most restricted process that can own it, every privileged handler
validates its sender and payload, no path or privilege crosses inward from a renderer, and no heavy or
synchronous work runs in main.
