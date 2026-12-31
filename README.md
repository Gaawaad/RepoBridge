# RepoBridge

RepoBridge finds the software projects on your computer and keeps them in one searchable
list. It is a Windows-first desktop app that runs locally.

**RepoBridge finds your projects, publishes them to GitHub and keeps them synchronized.** Scanning only
reads. Nothing is uploaded until you approve it. An optional AI assistant helps
with texts. What each version added is in [ROADMAP.md](ROADMAP.md).

![All Projects page](docs/projects.png)

![All Projects page in the light theme](docs/light.png)

![Synchronization page](docs/sync.png)

![Storage page](docs/storage.png)

![AI Assistant page](docs/assistant.png)

![Review step before publishing](docs/publish.png)

## Install it on Windows

Download and run `RepoBridge-<version>-setup.exe` from the [releases page](https://github.com/Gaawaad/RepoBridge/releases).
No administrator rights and no Python are needed. The files are not signed, so Windows may show a warning:
choose **More info**, then **Run anyway**. To use it without installing, take the zip with the single .exe.

[Git for Windows](https://git-scm.com/download/win) is needed for Git status, publishing and synchronization.

## Run it from the source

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

On Linux or macOS there is no installer, but it runs from the source: `python3 -m venv .venv && .venv/bin/pip install -e . && .venv/bin/repobridge`

### Build the .exe

`packaging\build.ps1` creates `dist\RepoBridge.exe`, which runs without Python, and the installer, for which
it needs [Inno Setup 6](https://jrsoftware.org/isdl.php). The *Windows exe* workflow builds both, tests them on
Windows and attaches them to a draft release. Updates are only offered once that release is published.

## Use it

1. Open **Discover Projects** and tick folders, or use **Add folder…**.
2. Press **Scan Projects**. You can cancel at any time and keep what was found.
3. Open **All Projects** to search, filter, sort and see details.

**Register project…** adds a folder that is not recognized. **Organize**, **Hide** takes a project off
the list without touching its files; Settings brings it back.

### Organize your projects

- **Favorite** and **Organize** in the project details mark favorites, fill collections and archive projects.
  The first selector above the list shows one group at a time.
- **Storage** shows what each project takes up, and finds projects you have more than once. RepoBridge never
  deletes files. To free space, open the folder and decide yourself.
- **Export…** saves the projects shown in the list as a CSV or JSON file.

### Clone from GitHub

1. Open **GitHub**, sign in and choose **Load my repositories**.
2. Select one and choose **Clone to this PC…**, or use **Clone by address…** for any other repository.
3. Choose the folder. The copy appears in **All Projects**.

### Publish a project

1. Open **GitHub** and sign in with your browser. This uses Git Credential Manager, which is part
   of Git for Windows. You can also paste a token.
2. Select a project in **All Projects** and choose **Publish to GitHub…**.
3. Choose a new repository, which is private unless you change it, or one you already have.
4. Choose the files. Flagged files start unticked, and files that certainly hold secrets are blocked.
5. Check the review page, then publish.

### Synchronize a project

1. Open **Synchronization**, select a project and choose **Synchronize now…**.
2. Check what will be uploaded and what comes from GitHub, then confirm.
3. If both sides changed the same lines, choose your version, the one from GitHub, or combine them.

With **Synchronize** next to the project name you can choose a schedule, or **Automatically, after
changes**. You are asked to approve this for each project. It works while RepoBridge is open, and it
stops and shows *Synchronization failed* when something needs you.

### Use the AI assistant (optional)

1. Open **AI Assistant** and choose **Set it up**. Pick a provider, paste an API key, load the models and
   choose one. For [Ollama](https://ollama.com) install it, run `ollama pull gemma3`, and no key is needed.
2. Pick a project and a task. RepoBridge shows the exact text it would send. Nothing is sent until you
   press **Send**.
3. Edit the answer, then save, add or copy it.

When you synchronize, **Suggest…** writes a commit message for the selected files.

### Settings

- **Theme:** dark, light, or the same as the system.
- **Background:** keep RepoBridge in the notification area when you close the window, and start it when you
  sign in to the computer. Scheduled synchronization then keeps working.
- **Updates:** RepoBridge asks GitHub for a new version only when you press the button or allow the daily check.
- **Backup:** saves settings, favorites, collections, archived and hidden projects in one file.

| Status | Meaning |
|---|---|
| Local only | No Git remote |
| Connected to GitHub | Has a GitHub remote, but the branch does not track it yet |
| Changes pending | Has a GitHub remote, and there is something to commit, push or pull |
| Up to date | Matches GitHub as of the last check |
| Synchronization failed | The last attempt stopped; the Synchronization page says why |
| Other remote | The remote is not on github.com |
| Git check failed | Git gave an error; details show it |
| Folder missing | The folder was moved or deleted |

## Limitations

- "Up to date" reflects the last check. Use **Check GitHub for changes** for the current state.
- Scheduled and automatic synchronization only run while RepoBridge is open.
- Merging needs Git 2.38 or newer. Conflicts that involve renamed folders, submodules or links have to
  be merged with Git; RepoBridge then stops without changing anything.
- Merge commits are used, never rebase.
- AI answers can be wrong. The assistant sees file names, project files and short excerpts, not the
  whole project. Long changes are shortened.
- What a provider does with your text is up to its terms. The AI settings link to them.
- The secret check finds common patterns, not every possible secret. The review is still yours to do.
- Not supported yet: Git LFS, submodule changes, and repositories whose own settings run filters or
  redirect uploads. Git hooks are not run.
- Only the current branch is published and synchronized, without tags.
- Folders without a known project file, `.git` or `.idea` are not detected. Register them by hand.
- Size and file count leave out skipped folders, hidden folders and `.git`.
- Cloned repositories come without submodules, and Git LFS files stay as small pointer files.
- Storage sizes are file sizes. Windows may show other values for compressed or cloud files.
- Projects over 300 MB are compared by file names and sizes only.
- Folder links and junctions are not followed.
- Reading a project file that exists only in OneDrive makes Windows download that small file.
- The Windows files are not signed. Updates are checked against the checksum on GitHub.
- A backup does not hold API keys, the GitHub sign-in, approvals for synchronization or the activity log.
- On Linux and macOS RepoBridge runs from the source, without an installer and without updates of its own.

## Your data

The inventory, settings and log are in `%LOCALAPPDATA%\RepoBridge`. Uninstalling leaves them there. Delete that folder to start
fresh. Set `REPOBRIDGE_DATA_DIR` to keep them elsewhere.

RepoBridge stores your GitHub user name, never your password or token. Git's credential store keeps
those, which on Windows is the Windows Credential Manager. API keys for the assistant are kept there too.
On Linux and macOS they are forgotten when RepoBridge closes. Earlier versions of files that an AI
suggestion replaced are in the `backups` folder next to the inventory.

## Development

```bat
.venv\Scripts\python -m pip install -e ".[dev]"
.venv\Scripts\python -m pytest
.venv\Scripts\ruff check src tests
```

Tests use temporary folders and local repositories only. GitHub Actions runs them on Windows and
Linux. The design is described in [ARCHITECTURE.md](ARCHITECTURE.md).
