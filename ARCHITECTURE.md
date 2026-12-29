# ProjectSync architecture

## Stack decision

| | A: Python, PySide6, SQLite, Git CLI | B: Tauri, React, TypeScript, Rust, SQLite |
|---|---|---|
| Languages to maintain | 1 | 3 (Rust, TypeScript, CSS/HTML) |
| Toolchain on Windows | Python | Rust, MSVC build tools, Node.js, WebView2 |
| SQLite | In the standard library | Extra crate or plugin |
| Background work | `QThread` with signals | Async commands with an IPC layer |
| Installer size | Larger (roughly 50 to 100 MB) | Smaller (roughly 5 to 15 MB) |

**Chosen: option A.** Most of ProjectSync is file system walking, manifest parsing and
driving the Git command line. Python does all three with its standard library, so the
only runtime dependency is Qt. The cost is a larger installer in version 3.0. Installer
sizes above are typical figures, not measurements of this app.

## Modules

```
src/projectsync/
  models.py             Project record and status rules (no I/O)
  discovery/
    markers.py          Which files identify which project type
    manifests.py        Reads names and frameworks from manifests
    scanner.py          Walks folders, handles nesting, exclusions, duplicates
  git_ops.py            Read-only Git inspection through the git command
  database.py           SQLite schema, migrations, queries
  settings.py           Typed settings stored in the database
  inventory.py          Joins discovery + Git + database; used by the UI
  paths.py              Per-user data location, suggested folders
  ui/                   PySide6 windows, pages, background workers
tests/
```

Dependencies point one way: `ui -> inventory -> discovery, git_ops, database -> models`.
Nothing below `ui` imports Qt, so all logic is testable without a display.

Modules for later versions are not stubbed out in 1.0. They will be added as `github/`
(1.1), `sync/` and `scheduling/` (1.2) and `ai/` (2.0), beside `git_ops.py`, and called
through service classes in the same way as `inventory.py`.

## Scan flow

1. The UI starts a `ScanWorker` thread with its own SQLite connection.
2. `scanner.scan` walks each folder once, without following links or junctions.
   Sizes and dates are gathered in the same pass.
3. Git is inspected in a pool of four threads.
4. Results are written in one transaction. The UI reloads from the database, so
   what you see is what was saved.

Cancelling keeps the projects found so far and never removes existing entries.

## Rules worth knowing

**Identity.** A project is its resolved, case-normalised path. That key is unique in the
database, so overlapping folders, links and repeat scans cannot create duplicates.

**Nesting.** A subfolder of the same technology is treated as a component of the project
above it (a `.csproj` below a `.sln`, a Cargo workspace member). It is listed separately
if it uses a different technology or has its own `.git`. Loose markers, such as a stray
`requirements.txt` in a folder full of projects, never absorb what is below them.

**Disappearing projects.** If a folder is gone the entry is marked *Folder missing*. If
the folder is there but no longer qualifies, the entry is removed. Folders that could not
be read, and drives that are unplugged, leave their entries untouched.

**Untrusted repositories.** A repository's own configuration can name programs that
`git status` would run. Since scans cover places such as Downloads, `git_ops.py` turns off
file system monitors, hooks, repository-defined filters and network protocols.

**Credentials.** User names and tokens inside remote URLs are removed before a URL is
stored or displayed.
