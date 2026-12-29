# RepoBridge

RepoBridge finds the software projects on your computer and keeps them in one searchable
list. It is a Windows-first desktop app that runs locally.

**Version 1.0 is the Project Finder.** It only reads: it changes nothing in your projects and
makes no network requests. Publishing to GitHub arrives in 1.1, see [ROADMAP.md](ROADMAP.md).

![All Projects page](docs/projects.png)

## Run it on Windows

You need Windows 10 (1809 or newer) or Windows 11, 64-bit, and:

- [Python 3.11 or newer](https://www.python.org/downloads/)
- [Git for Windows](https://git-scm.com/download/win), to get the code and show Git status

Then, in a terminal:

```bat
git clone https://github.com/Gaawaad/RepoBridge.git
cd RepoBridge
run.bat
```

The first start downloads Qt, so it needs a connection and takes a minute or two. After that,
double-click `run.bat`. To update, run `git pull` and start it again.

On Linux or macOS: `python3 -m venv .venv && .venv/bin/pip install -e . && .venv/bin/repobridge`

### Build the .exe

`packaging\build.ps1` creates `dist\RepoBridge.exe`, which runs without Python. The *Windows exe*
workflow builds it, tests it on Windows and attaches the zip to a draft release.

## Use it

1. Open **Discover Projects** and tick folders, or use **Add folder…**.
2. Press **Scan Projects**. You can cancel at any time and keep what was found.
3. Open **All Projects** to search, filter, sort and see details.

**Register project…** adds a folder that is not recognized. **Hide** takes a project off the
list without touching its files; Settings brings it back.

| Status | Meaning |
|---|---|
| Local only | No Git remote |
| Connected to GitHub | Has a GitHub remote, but the branch does not track it yet |
| Changes pending | Has a GitHub remote, and there is something to commit, push or pull |
| Up to date | Matches GitHub as of your last fetch |
| Other remote | The remote is not on github.com |
| Git check failed | Git gave an error; details show it |
| Folder missing | The folder was moved or deleted |

*Synchronization failed* arrives with synchronization in 1.2.

## Limitations

- "Up to date" and "to pull" reflect your last `git fetch`, because 1.0 never goes online.
- Folders without a known project file, `.git` or `.idea` are not detected. Register them by hand.
- Size and file count leave out skipped folders, hidden folders and `.git`.
- Folder links and junctions are not followed.
- Reading a project file that exists only in OneDrive makes Windows download that small file.
- There is one dark theme, and no installer yet. Both are planned for 3.0.

## Your data

The inventory, settings and log are in `%LOCALAPPDATA%\RepoBridge`. Delete that folder to start
fresh. Set `REPOBRIDGE_DATA_DIR` to keep them elsewhere.

## Development

```bat
.venv\Scripts\python -m pip install -e ".[dev]"
.venv\Scripts\python -m pytest
.venv\Scripts\ruff check src tests
```

Tests use temporary folders and local repositories only. GitHub Actions runs them on Windows and
Linux. The design is described in [ARCHITECTURE.md](ARCHITECTURE.md).
