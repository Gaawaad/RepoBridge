# RepoBridge

RepoBridge finds the software projects on your computer and keeps them in one searchable
list. It is a Windows-first desktop app that runs locally.

**Version 1.1 finds your projects and publishes them to GitHub.** Scanning only reads. Nothing is
uploaded until you approve the repository, its visibility and the files. Synchronization arrives in
1.2, see [ROADMAP.md](ROADMAP.md).

![All Projects page](docs/projects.png)

![Review step before publishing](docs/publish.png)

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

### Publish a project

1. Open **GitHub** and sign in with your browser. This uses Git Credential Manager, which is part
   of Git for Windows. You can also paste a token.
2. Select a project in **All Projects** and choose **Publish to GitHub…**.
3. Choose a new repository, which is private unless you change it, or one you already have.
4. Choose the files. Flagged files start unticked, and files that certainly hold secrets are blocked.
5. Check the review page, then publish.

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

- "Up to date" and "to pull" reflect your last `git fetch` or publication. RepoBridge does not fetch yet.
- After the first publication, use Git for further commits. Synchronization arrives in 1.2.
- The secret check finds common patterns, not every possible secret. The review is still yours to do.
- Not supported yet: Git LFS, submodule changes, and repositories whose own settings run filters or
  redirect uploads. Git hooks are not run when publishing.
- Only the current branch is published, without tags.
- Folders without a known project file, `.git` or `.idea` are not detected. Register them by hand.
- Size and file count leave out skipped folders, hidden folders and `.git`.
- Folder links and junctions are not followed.
- Reading a project file that exists only in OneDrive makes Windows download that small file.
- There is one dark theme, and no installer yet. Both are planned for 3.0.

## Your data

The inventory, settings and log are in `%LOCALAPPDATA%\RepoBridge`. Delete that folder to start
fresh. Set `REPOBRIDGE_DATA_DIR` to keep them elsewhere.

RepoBridge stores your GitHub user name, never your password or token. Git's credential store keeps
those, which on Windows is the Windows Credential Manager.

## Development

```bat
.venv\Scripts\python -m pip install -e ".[dev]"
.venv\Scripts\python -m pytest
.venv\Scripts\ruff check src tests
```

Tests use temporary folders and local repositories only. GitHub Actions runs them on Windows and
Linux. The design is described in [ARCHITECTURE.md](ARCHITECTURE.md).
