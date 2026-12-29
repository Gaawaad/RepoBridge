# Changelog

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
