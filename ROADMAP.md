# Roadmap

| Version | Theme | State |
|---|---|---|
| 1.0 | Project Finder | Built |
| 1.1 | GitHub publishing: sign-in, create repository, file review, first push | Next |
| 1.2 | Synchronization: change detection, manual and scheduled sync, history, conflicts | Planned |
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
10. Nothing in a scanned folder is changed, and the app makes no network requests.

## Rules that apply to every later version

- Nothing is published without explicit approval of repository, visibility and file list.
- New repositories default to private. No force-push, ever.
- Tests use local repositories or mocks, never real GitHub repositories.
