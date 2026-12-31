# Roadmap

| Version | Theme | State |
|---|---|---|
| 1.0 | Project Finder | Built |
| 1.1 | GitHub publishing: sign-in, create repository, file review, first push | Built |
| 1.2 | Synchronization: change detection, manual and scheduled sync, history, conflicts | Built |
| 2.0 | AI assistant: Groq, Gemini, NVIDIA, Ollama, with review before use | Built |
| 2.1 | Collections, favorites, archive, duplicate copies, import, clone, storage, export | Built |
| 3.0 | Windows installer, tray, startup, themes, updates, settings backup, Linux and macOS | Built |

## Version 1.0 acceptance criteria

1. The user can choose suggested folders or any other folder, and the choice is remembered.
2. A scan lists projects with the correct path and project type.
3. Each project shows name, location, language, framework, last modified date, Git state,
   GitHub remote and approximate size.
4. `node_modules`, `.venv`, `build`, `dist`, caches and similar folders are skipped, and the
   list can be edited.
5. Overlapping folders and repeat scans create no duplicates.
6. A folder can be registered by hand and survives later scans.
7. Projects can be searched and filtered by language and status.
8. Scans and Git checks run off the UI thread, show progress and can be cancelled.
9. After a restart the inventory is restored without a new scan.
10. Nothing in a scanned folder is changed by scanning, and scanning makes no network requests.

## Version 1.1 acceptance criteria

1. The user can connect a GitHub account in the browser or with a token, and disconnect it.
   The credential is never stored by RepoBridge.
2. The user can publish a discovered project to a new repository, private by default, or to an
   existing one they may push to.
3. Before anything is uploaded, the app shows the repository, visibility, branch, commit author
   and every file. Public repositories need a second confirmation.
4. Files that certainly hold secrets cannot be published. Possible secrets and large files start
   unselected. The history of an existing repository is checked too.
5. A .gitignore and README.md can be generated, edited and reviewed.
6. Existing commits are kept, and work on GitHub is never overwritten.
7. Uploads show progress and can be cancelled. A failure says what was already done, and the
   upload can be repeated.
8. Each attempt is recorded with time, destination and result.

## Version 1.2 acceptance criteria

1. Changes on both sides are detected and shown before anything happens: files to upload, commits
   and files to receive, and what .gitignore leaves out.
2. Large files and possible secrets start unselected, and certain secrets are blocked, also in
   commits that were made outside RepoBridge.
3. Pull, merge and push never overwrite uncommitted files, untracked files or commits on GitHub.
4. A conflict is explained, changes no file until the user has decided, and can be resolved in the app.
5. Scheduled and automatic synchronization run only for projects the user approved, for the approved
   repository, visibility and branch, and stop for anything a person has to decide.
6. Every synchronization is recorded with time, trigger and result. Commit history can be viewed.
7. All of this runs off the UI thread and can be cancelled.

## Version 2.0 acceptance criteria

1. RepoBridge works fully without AI. The assistant is off until the user chooses a provider.
2. Groq, Gemini, NVIDIA and Ollama can be set up, with a choice of the models they offer.
3. API keys are kept outside the database, the log and project files.
4. The user sees the exact text before it is sent. It never holds files with possible secrets.
5. README, documentation, commit message, change summary, topics, names, technologies and .gitignore
   entries can be requested.
6. Every answer can be edited, and changes nothing until the user approves it. Replacing a file asks
   first and keeps the old version.
7. Requests run off the UI thread, can be cancelled, and failures are explained.

## Version 2.1 acceptance criteria

1. Projects can be marked as favorites and put into any number of named collections. The list can show
   one group at a time.
2. Archived projects leave the normal list, the dashboard and unattended synchronization. Nothing on
   disk changes, and they can be taken out of the archive.
3. Duplicates are found by content, GitHub repository, Git history or name, and each group says why.
4. The user's GitHub repositories are listed with visibility, size and last push, and whether they are
   on this computer.
5. A repository can be cloned from that list or by address, with progress and cancellation. An existing
   folder is never touched, a failed clone leaves nothing behind, and no credential is stored in the copy.
6. The storage page splits each project into own files, Git history and generated folders.
7. The projects shown in the list can be exported as CSV or JSON.
8. RepoBridge never deletes a project's files.

## Version 3.0 acceptance criteria

1. An installer sets RepoBridge up for the current user without administrator rights, updates an older
   version, and uninstalls it. The project list is kept in both cases.
2. The user can choose a dark theme, a light theme, or the one of the system. It changes at once.
3. Optionally, closing the window keeps RepoBridge in the notification area, and it starts when the user
   signs in. Both are off by default. RepoBridge runs once at most.
4. RepoBridge can look for a new version when asked, or daily if the user allows it. An installer only
   runs after the user agreed and only if its checksum matches.
5. Settings, favorites, collections, archived and hidden projects can be saved to a file and restored.
   What is there before a restore is saved first.
6. The automated tests also pass on Linux and macOS.

## Rules that apply to every later version

- Nothing is published without explicit approval of repository, visibility and file list.
- New repositories default to private. No force-push, ever.
- Tests use local repositories or mocks, never real GitHub repositories.
