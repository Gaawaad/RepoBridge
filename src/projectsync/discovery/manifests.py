"""Read names and frameworks out of manifests.

Manifests come from arbitrary folders, so they are size-limited, never executed, and a
malformed one simply yields fewer facts.
"""

from __future__ import annotations

import configparser
import json
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

MAX_BYTES = 512 * 1024

# Scaffolding defaults say nothing about the project; the folder name is better.
GENERIC_NAMES = frozenset({
    "app", "my-app", "myapp", "vite-project", "project", "my-project", "example", "demo",
    "frontend", "backend", "client", "server", "web", "root", "untitled", "package",
    "nextjs", "vite-react-typescript-starter", "react-app", "new_project",
})


@dataclass
class Facts:
    name: str = ""
    framework: str = ""
    language: str = ""


def read_text(path: Path) -> str:
    try:
        with open(path, "rb") as handle:
            raw = handle.read(MAX_BYTES)
    except OSError:
        return ""
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16", "replace")
    return raw.decode("utf-8-sig", "replace")


def clean_name(value: object) -> str:
    """Accept a manifest name only if it is a usable, literal, non-generic name."""
    if not isinstance(value, str):
        return ""
    value = " ".join(value.split())
    if not value or len(value) > 100 or "$" in value or "@" in value[1:] or not value.isprintable():
        return ""
    return "" if value.lower() in GENERIC_NAMES else value


def _json(path: Path) -> dict:
    try:
        data = json.loads(read_text(path))
    except (ValueError, RecursionError):
        return {}
    return data if isinstance(data, dict) else {}


def _toml(path: Path) -> dict:
    try:
        return tomllib.loads(read_text(path))
    except (ValueError, RecursionError):
        return {}


def _table(data: object, *keys: str) -> dict:
    for key in keys:
        data = data.get(key) if isinstance(data, dict) else None
    return data if isinstance(data, dict) else {}


def _first(options: tuple[tuple[str, str], ...], present: set[str]) -> str:
    return next((label for package, label in options if package in present), "")


def _search(pattern: str, text: str) -> str:
    match = re.search(pattern, text, re.MULTILINE | re.IGNORECASE)
    return match.group(1).strip() if match else ""


def stem(path: Path) -> Facts:
    return Facts(clean_name(path.stem))


# --- JavaScript ---------------------------------------------------------------------------

JS_FRAMEWORKS = (
    ("next", "Next.js"), ("nuxt", "Nuxt"), ("@angular/core", "Angular"), ("gatsby", "Gatsby"),
    ("@remix-run/react", "Remix"), ("astro", "Astro"), ("@sveltejs/kit", "SvelteKit"),
    ("expo", "Expo"), ("react-native", "React Native"), ("@capacitor/core", "Capacitor"),
    ("electron", "Electron"), ("@tauri-apps/api", "Tauri"), ("@tauri-apps/cli", "Tauri"),
    ("react", "React"), ("vue", "Vue"), ("svelte", "Svelte"), ("solid-js", "Solid"),
    ("preact", "Preact"), ("@nestjs/core", "NestJS"), ("fastify", "Fastify"),
    ("express", "Express"), ("hono", "Hono"), ("discord.js", "discord.js"), ("vite", "Vite"),
)


def package_json(path: Path) -> Facts:
    data = _json(path)
    packages: set[str] = set()
    for key in ("dependencies", "devDependencies", "peerDependencies"):
        packages |= set(_table(data, key))
    typed = "typescript" in packages or (path.parent / "tsconfig.json").is_file()
    return Facts(clean_name(data.get("name")), _first(JS_FRAMEWORKS, packages),
                 "TypeScript" if typed else "JavaScript")


def is_stray_package_json(path: Path) -> bool:
    """`npm install` in the wrong folder leaves a package.json with only dependencies."""
    return not (set(_json(path)) - {"dependencies", "devDependencies", "packageManager"})


# --- Python -------------------------------------------------------------------------------

PY_FRAMEWORKS = (
    ("django", "Django"), ("fastapi", "FastAPI"), ("flask", "Flask"), ("streamlit", "Streamlit"),
    ("gradio", "Gradio"), ("pyside6", "PySide6"), ("pyqt6", "PyQt6"), ("pyqt5", "PyQt5"),
    ("customtkinter", "CustomTkinter"), ("kivy", "Kivy"), ("pygame", "Pygame"),
    ("scrapy", "Scrapy"), ("discord-py", "discord.py"), ("aiogram", "aiogram"),
    ("python-telegram-bot", "python-telegram-bot"), ("torch", "PyTorch"),
    ("tensorflow", "TensorFlow"), ("scikit-learn", "scikit-learn"),
)


def _requirement_names(lines: object) -> set[str]:
    names = set()
    for line in lines if isinstance(lines, list) else []:
        match = re.match(r"\s*([A-Za-z0-9][A-Za-z0-9._-]*)", line) if isinstance(line, str) else None
        if match:
            names.add(re.sub(r"[-_.]+", "-", match.group(1)).lower())
    return names


def _python_framework(folder: Path, extra: set[str] = frozenset()) -> str:
    names = extra | _requirement_names(read_text(folder / "requirements.txt").splitlines())
    names |= {n.lower() for n in _table(_toml(folder / "Pipfile"), "packages")}
    if (folder / "manage.py").is_file() and "django" in read_text(folder / "manage.py").lower():
        names.add("django")
    names = {n.removesuffix("-essentials") for n in names}
    return _first(PY_FRAMEWORKS, names)


def pyproject(path: Path) -> Facts:
    data = _toml(path)
    project, poetry = _table(data, "project"), _table(data, "tool", "poetry")
    names = _requirement_names(project.get("dependencies"))
    names |= {n.lower() for n in _table(poetry, "dependencies")}
    return Facts(clean_name(project.get("name")) or clean_name(poetry.get("name")),
                 _python_framework(path.parent, names))


def python_other(path: Path) -> Facts:
    name = ""
    setup_cfg = path.parent / "setup.cfg"
    if setup_cfg.is_file():
        parser = configparser.ConfigParser(interpolation=None, strict=False)
        try:
            parser.read_string(read_text(setup_cfg))
            name = parser.get("metadata", "name", fallback="")
        except configparser.Error:
            pass
    return Facts(clean_name(name), _python_framework(path.parent))


def requirements(path: Path) -> Facts:
    return Facts("", _python_framework(path.parent))


# --- Other ecosystems ---------------------------------------------------------------------

def cargo(path: Path) -> Facts:
    data = _toml(path)
    packages = set(_table(data, "dependencies")) | set(_table(data, "workspace", "dependencies"))
    return Facts(clean_name(_table(data, "package").get("name")), _first((
        ("tauri", "Tauri"), ("bevy", "Bevy"), ("axum", "Axum"), ("actix-web", "Actix Web"),
        ("rocket", "Rocket"), ("leptos", "Leptos"), ("egui", "egui"), ("eframe", "egui"),
    ), packages))


def go_mod(path: Path) -> Facts:
    text = read_text(path)
    parts = _search(r"^module\s+\"?([^\s\"]+)", text).split("/")
    if len(parts) > 1 and re.fullmatch(r"v\d+", parts[-1]):
        parts.pop()  # example.com/tool/v2 is still "tool"
    framework = next((label for needle, label in (
        ("gin-gonic/gin", "Gin"), ("labstack/echo", "Echo"), ("gofiber/fiber", "Fiber"),
        ("go-chi/chi", "Chi"), ("fyne.io/fyne", "Fyne"), ("wailsapp/wails", "Wails"),
    ) if needle in text), "")
    return Facts(clean_name(parts[-1]), framework)


def _jvm_framework(text: str) -> str:
    return next((label for needle, label in (
        ("com.android.", "Android"), ("libs.plugins.android", "Android"),
        ("org.springframework.boot", "Spring Boot"), ("io.quarkus", "Quarkus"),
        ("io.micronaut", "Micronaut"), ("javafx", "JavaFX"),
    ) if needle in text), "")


def maven(path: Path) -> Facts:
    text = read_text(path)
    own = re.sub(r"<(parent|dependencies|build|dependencyManagement|profiles)>.*?</\1>", "", text,
                 flags=re.DOTALL)
    return Facts(clean_name(_search(r"<artifactId>\s*([^<]+)", own)), _jvm_framework(text))


def gradle(path: Path) -> Facts:
    text, name = "", ""
    for filename in ("settings.gradle", "settings.gradle.kts", "build.gradle", "build.gradle.kts"):
        content = read_text(path.parent / filename)
        text += content
        name = name or _search(r"rootProject\.name\s*=\s*[\"']([^\"']+)", content)
    return Facts(clean_name(name), _jvm_framework(text))


def dotnet(path: Path) -> Facts:
    text = read_text(path)
    framework = next((label for pattern, label in (
        (r"<UseMaui>\s*true", ".NET MAUI"), (r"<UseWPF>\s*true", "WPF"),
        (r"<UseWindowsForms>\s*true", "Windows Forms"), (r"<UseWinUI>\s*true", "WinUI"),
        (r"Avalonia", "Avalonia"), (r"Microsoft\.NET\.Sdk\.BlazorWebAssembly", "Blazor"),
        (r"Microsoft\.NET\.Sdk\.Web", "ASP.NET Core"),
        (r"System\.Windows\.Forms", "Windows Forms"), (r"PresentationFramework", "WPF"),
    ) if re.search(pattern, text, re.IGNORECASE)), "")
    return Facts(clean_name(path.stem), framework)


def cmake(path: Path) -> Facts:
    text = read_text(path)
    framework = next((label for pattern, label in (
        (r"pico_sdk_init", "Raspberry Pi Pico SDK"), (r"IDF_PATH", "ESP-IDF"),
        (r"find_package\s*\(\s*Qt", "Qt"), (r"find_package\s*\(\s*SDL", "SDL"),
        (r"find_package\s*\(\s*OpenCV", "OpenCV"),
    ) if re.search(pattern, text, re.IGNORECASE)), "")
    return Facts(clean_name(_search(r"^\s*project\s*\(\s*\"?([\w.+\-${}]+)", text)), framework)


def platformio(path: Path) -> Facts:
    framework = _search(r"^\s*framework\s*=\s*([\w-]+)", read_text(path))
    known = {"arduino": "Arduino", "espidf": "ESP-IDF", "stm32cube": "STM32Cube", "mbed": "Mbed"}
    return Facts("", known.get(framework.lower(), framework))


def arduino_library(path: Path) -> Facts:
    return Facts(clean_name(_search(r"^name\s*=(.+)$", read_text(path))))


def pubspec(path: Path) -> Facts:
    text = read_text(path)
    flutter = re.search(r"^\s+sdk:\s*flutter\s*$", text, re.MULTILINE)
    return Facts(clean_name(_search(r"^name:\s*[\"']?([\w-]+)", text)), "Flutter" if flutter else "")


def godot(path: Path) -> Facts:
    return Facts(clean_name(_search(r"^config/name\s*=\s*\"([^\"]+)", read_text(path))), "Godot")


def composer(path: Path) -> Facts:
    data = _json(path)
    name = data.get("name")
    return Facts(clean_name(name.split("/")[-1]) if isinstance(name, str) else "", _first((
        ("laravel/framework", "Laravel"), ("symfony/framework-bundle", "Symfony"),
        ("slim/slim", "Slim"),
    ), set(_table(data, "require"))))


def gemfile(path: Path) -> Facts:
    text = read_text(path)
    return Facts("", next((label for gem, label in (("rails", "Rails"), ("sinatra", "Sinatra"),
                                                    ("jekyll", "Jekyll"))
                           if re.search(rf"^\s*gem\s+[\"']{gem}[\"']", text, re.MULTILINE)), ""))
