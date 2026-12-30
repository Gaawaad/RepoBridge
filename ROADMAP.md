# Roadmap

| Version | Theme | State |
|---|---|---|
| 1.0 | Project Finder | Built |
| 1.1 | GitHub publishing: sign-in, create repository, file review, first push | Built |
| 1.2 | Synchronization: change detection, manual and scheduled sync, history, conflicts | Next |
| 2.0 | AI assistant: Groq, Gemini, NVIDIA, Ollama, with review before use | Planned |
| 2.1 | Collections, favorites, archive, duplicate copies, import, clone, storage, export | Planned |
| 3.0 | Windows installer, tray, startup, themes, updates, settings backup, Linux and macOS | Planned |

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

## Rules that apply to every later version

- Nothing is published without explicit approval of repository, visibility and file list.
- New repositories default to private. No force-push, ever.
- Tests use local repositories or mocks, never real GitHub repositories.
