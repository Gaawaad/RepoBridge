# Changelog

## 3.0.0 - Desktop release

- Windows installer, without administrator rights. The single .exe is still available.
- Light theme, dark theme, or the same as the system. The title bar follows.
- Optional: keep running in the notification area, and start when you sign in to the computer.
- Checks for updates when you ask, or once a day if you turn that on, and installs them after you agree.
- Saves settings, favorites and collections to a file, and restores them.
- Starting RepoBridge a second time shows the window that is already open.
- Tested on macOS as well as Windows and Linux.
- Fixed: Discover Projects kept showing the message of an action that had ended.

## 2.1.0 - Advanced management

- Favorites, archive and collections. A new selector in All Projects shows one group at a time.
  Archived projects are not synchronized by themselves.
- GitHub page: all your repositories, which of them are on this computer, and cloning with progress.
  Repositories of others can be cloned by address.
- New Storage page: own files, Git history and generated folders per project.
- Finds duplicates by content, GitHub repository, Git history or name, and lets you archive copies.
- Exports the projects shown in the list as CSV or JSON.
- Hide moved into the Organize menu of the project details.

## 2.0.0 - AI assistant

- Optional assistant with Groq, Google Gemini, NVIDIA, or a model on your own computer with Ollama.
  It is off until you set it up, and everything else works without it.
- Drafts a README and developer documentation, writes commit messages, summarizes changes, identifies
  technologies, and suggests GitHub topics, project names and .gitignore entries.
- The exact text is shown before it is sent. Files that may hold secrets are left out of it.
- Answers are drafts: you edit them, then save, add or copy them. Replaced files are backed up.
- "Suggest..." next to the commit message when you synchronize.
- API keys are kept in Windows Credential Manager.

## 1.2.0 - Synchronization

- Synchronize a published project: review what goes up and what comes down, then commit, merge and
  upload in one step. Nothing is ever forced, and unfinished work is never overwritten.
- Conflicts are explained per file. Keep your version, take the one from GitHub, or combine both in
  an editor. Your files and GitHub stay as they are until every file is decided.
- Optional scheduled synchronization, from every 15 minutes to daily, and automatic synchronization
  after changes. Both are off until you approve them per project, and stop for possible secrets,
  large files, conflicts, mass deletions, and changes of repository, visibility or branch.
- New Synchronization page with commit history and past synchronizations.
- "Check GitHub for changes" refreshes the status of all connected projects.
- New status: Synchronization failed.

## 1.1.1

- Fixed: "Git is not installed" stayed until RepoBridge was restarted when Git was installed while
  it was open. Git is now also found when it is missing from PATH.
- Sign-in uses Git Credential Manager even if Git's setup left it switched off.
- A git.exe in the folder RepoBridge is started from is never run.

## 1.1.0 - GitHub publishing

- Connect to GitHub in the browser through Git Credential Manager, or with a token.
- Publish a project to a new repository (private by default) or an existing one, in three steps:
  destination, files, review.
- Checks files, and all earlier commits, for passwords, keys and tokens. Certain secrets are
  blocked; possible ones need your confirmation.
- Editable .gitignore and README.md suggestions.
- Upload progress, cancellation, clear errors, and a publishing history.
- New GitHub page, and a Publish button in the project details.

## 1.0.1

- The app is now called RepoBridge. It was ProjectSync in 1.0.0.
- An existing ProjectSync inventory and its settings are copied on first start. The old folder,
  `%LOCALAPPDATA%\ProjectSync`, is left alone and can be deleted afterwards.
- `REPOBRIDGE_DATA_DIR` replaces `PROJECTSYNC_DATA_DIR`.
- Windows download: a zip with a single .exe that does not need Python.

## 1.0.0 - Project Finder

- Desktop window with Dashboard, Discover Projects, All Projects, Activity and Settings.
- Scan suggested or custom folders, with progress and cancellation.
- Detection of Python, JavaScript/TypeScript, C/C++, Java, .NET, Rust, Go, Arduino, PlatformIO,
  KiCad, Unity, Godot, Unreal, Flutter, PHP, Ruby and other projects, with framework names.
- Rules for nested projects, duplicates, links, and generated or dependency folders.
- Read-only Git state: branch, changed files, commits to push or pull, GitHub repository.
- Search, language and status filters, sorting, project details.
- Manual registration, hiding, and refreshing of single projects.
- SQLite inventory, settings and activity log that survive a restart.
