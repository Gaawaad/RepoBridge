# PyInstaller recipe, used by build.ps1.
import os

root = os.path.dirname(SPECPATH)
analysis = Analysis(
    [os.path.join(SPECPATH, "launcher.py")],
    pathex=[os.path.join(root, "src")],
    datas=[(os.path.join(root, "src", "repobridge", "ui", "assets"), "repobridge/ui/assets")],
    excludes=["tkinter", "PySide6.QtNetwork", "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtOpenGL"],
)

# Qt parts that a widgets-only application never loads. They are a large share of the download.
UNUSED = ("opengl32sw", "qt6quick", "qt6qml", "qt6pdf", "qt6virtualkeyboard", "qt6opengl", "qt6network",
          "d3dcompiler", "libcrypto-3-x64", "libssl-3-x64", "qtvirtualkeyboardplugin",
          "\\translations\\", "\\tls\\", "\\networkinformation\\")


def needed(entry):
    name = entry[0].replace("/", "\\").lower()
    return not any(part in name for part in UNUSED)


analysis.binaries = [entry for entry in analysis.binaries if needed(entry)]
analysis.datas = [entry for entry in analysis.datas if needed(entry)]

EXE(
    PYZ(analysis.pure), analysis.scripts, analysis.binaries, analysis.datas,
    name="RepoBridge", console=False, upx=False,
    icon=os.path.join(SPECPATH, "repobridge.ico"), version=os.path.join(root, "build", "version.txt"),
)
