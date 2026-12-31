# RepoBridge architecture

## Stack decision

| | A: Python, PySide6, SQLite, Git CLI | B: Tauri, React, TypeScript, Rust, SQLite |
|---|---|---|
| Languages to maintain | 1 | 3 (Rust, TypeScript, CSS/HTML) |
| Toolchain on Windows | Python | Rust, MSVC build tools, Node.js, WebView2 |
| SQLite | In the standard library | Extra crate or plugin |
| Background work | `QThread` with signals | Async commands with an IPC layer |
| Installer size | Larger (roughly 50 to 100 MB) | Smaller (roughly 5 to 15 MB) |

**Chosen: option A.** Most of RepoBridge is file system walking, manifest parsing and
driving the Git command line. Python does all three with its standard library, so the
only runtime dependency is Qt. The cost is a larger installer. Installer
sizes above are typical figures, not measurements of this app.

## Modules

```
src/repobridge/
  models.py             Project record and status rules (no I/O)
  discovery/
    markers.py          Which files identify which project type
    manifests.py        Reads names and frameworks from manifests
    scanner.py          Walks folders, handles nesting, exclusions, duplicates
  git_ops.py            Runs the git command safely; read-only inspection
  github/               Sign-in through Git's credential system, and the REST client
  safety.py             Finds secrets, keys and oversized files
  templates.py          Suggested .gitignore and README.md
  publishing.py         Prepares, checks and performs a publication
  syncing.py            Fetches, plans, merges and uploads; conflicts; commit history
  cloning.py            Copies a repository from GitHub to this computer
  storage.py            Measures own files, Git history and generated folders
  duplicates.py         Finds projects that exist more than once
  exporting.py          Project list as CSV or JSON
  scheduling.py         Decides when a project is due (no clock, no I/O beyond file dates)
  ai/
    providers.py        Groq, Gemini and NVIDIA (OpenAI-style) and Ollama (its own API)
    keys.py             API keys in Windows Credential Manager
    context.py          Collects project facts and changes, without files that may hold secrets
    tasks.py            What can be asked, and turning answers into clean suggestions
    apply.py            Writes an approved suggestion into the project
  database.py           SQLite schema, migrations, queries
  settings.py           Typed settings stored in the database
  inventory.py          Joins discovery + Git + database; used by the UI
  autostart.py          Starts RepoBridge at sign-in: registry, LaunchAgent or .desktop file
  updates.py            Finds, downloads, checks and starts a new installer
  backup.py             Settings and marks as one JSON file
  paths.py              Per-user data location, suggested folders
  ui/                   PySide6 windows, pages, background workers
tests/
```

Dependencies point one way: `ui -> inventory -> syncing -> publishing -> github, git_ops, safety -> models`,
with `inventory` also using `discovery` and `database`.
Nothing below `ui` imports Qt, so all logic is testable without a display.

Modules for later versions are not stubbed out.
`ai/` is used by `inventory` and the UI only. No other module needs it.

## Scan flow

1. The UI starts a `ScanWorker` thread with its own SQLite connection.
2. `scanner.scan` walks each folder once, without following links or junctions.
   Sizes and dates are gathered in the same pass.
3. Git is inspected in a pool of four threads.
4. Results are written in one transaction. The UI reloads from the database, so
   what you see is what was saved.

Cancelling keeps the projects found so far and never removes existing entries.

## Publishing flow

1. `prepare` lists files with Git's own ignore logic. For a project without Git it uses a
   throwaway repository outside the project, so looking changes nothing.
2. The user chooses the destination and files, and approves the review page. The result is an
   `Approval`: exactly these paths, this repository, this visibility.
3. `publish` checks that nothing changed since the review, then writes the approved .gitignore and
   README, sets up Git if needed, and commits only the approved paths.
4. Before the first network write, every file version reachable from the commit is checked for
   secrets again. This looks at what Git will send, not at the files on disk.
5. The repository is created or verified, its visibility is compared with the approval, and the
   branch is pushed. There is no force option anywhere in the code.

The token reaches Git through an environment variable that applies to one host. It is not on a
command line, in the repository's settings, in the log or in the database. The remote address
is stored without credentials. A repository whose own settings could redirect the upload or run
programs is refused.

## Synchronization flow

1. `prepare_sync` fetches the branch into its remote-tracking reference and lists both directions.
   The project folder is only read.
2. After the user's review, `synchronize` checks that nothing changed, commits the chosen files, and
   fetches again.
3. If both sides have new commits, `git merge-tree` merges them inside Git's object store. No file in
   the project is touched. Conflicts are returned to the user, and the answers are only used if both
   commits are still the ones they were given for.
4. Every new file version is checked for secrets before the upload. What is on GitHub already is not
   checked again.
5. The finished result reaches the folder as a fast-forward, which Git refuses if it would overwrite
   uncommitted or untracked files. Then it is pushed without force, so a race with someone else
   fails safely and can be repeated.

A crash, a conflict or a cancellation can therefore leave a local commit behind, but never a half
merged folder.

**Unattended runs.** A `SyncRule` stores the mode together with the repository, visibility and branch
the user approved. The window looks once a minute for projects that are due. Automatic mode waits
until files were left alone for two minutes, and asks GitHub every 15 minutes. After a problem it
waits 30 minutes or for the next change. A lock keeps background work and the user's own actions apart,
and opening a window cancels the background work.

## Assistant flow

1. `build_request` collects the material and returns a `Request`. Nothing is sent. The window shows its
   text, and the same object is sent when the user agrees.
2. A file with any finding of `safety.py` is left out whole. Diffs are checked including removed
   lines, so a secret that was just taken out is not sent either.
3. Project content is marked as data in the request, but a model may still follow text it finds there.
   So an answer is only ever text for the user to review. It never triggers an action by itself, and
   .gitignore rules that would hide the whole project or re-include files are dropped.
4. `apply.write` refuses paths outside the project, in `.git` or through links, and refuses if the file
   changed since the user saw it.

Keys are sent to the chosen provider's address only. Redirects are not followed.

## Cloning

The copy is made in a temporary folder next to the destination and renamed at the end. The rename is the
only step that creates the destination, so a failure or a cancellation leaves nothing behind. Git runs
outside the chosen folder with the same protections as an upload: one signed-in address, no hooks, no
submodules, and Git LFS files stay as pointers. The address is stored without credentials.

## Duplicates

Identical content is only checked for projects with the same number of files and the same size, by hashing
their own files. Above 300 MB names and sizes have to do. Files that exist only in the cloud are not
downloaded for this, and a project with a file that cannot be read never counts as identical. Shared GitHub
repositories and shared first commits count for whole repositories only, not for parts of one. Results are
not stored.

## Desktop integration

**One copy.** A lock file next to the inventory admits one RepoBridge. A second one leaves a request and
ends; the first looks for requests twice a second and comes to the front. On Windows it also holds a named
mutex, which tells the installer that it is running.

**Tray.** Closing hides the window only if the user turned that on and there is a notification area. Signing
out of the computer always ends RepoBridge.

**Updates.** Only published releases of the repository count. The installer must come from there, over HTTPS
and through GitHub's own hosts, and match the size and SHA-256 that GitHub reports. This protects against
damaged and swapped downloads, but not against someone who controls the repository: the files are not signed.
RepoBridge starts the installer as its very last step, after everything is saved and closed.

**Installer.** `packaging/installer.iss` installs a folder build, which starts faster than the single .exe.
It writes to the user's own program folder and registry only.

**Themes.** Colours live in `ui/theme.py` and are read when something is painted. Widgets get object names
instead of colours, so a new style sheet recolours everything.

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
