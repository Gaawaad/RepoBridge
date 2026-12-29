# Builds dist\ProjectSync.exe. Run from the repository root in an environment that has
# the project and PyInstaller installed:  pip install -e . "pyinstaller>=6.11,<7"
$ErrorActionPreference = "Stop"
$version = python -c "import projectsync; print(projectsync.__version__)"
$tuple = ($version -split "\.") -join ", "
New-Item -ItemType Directory -Force build | Out-Null
@"
VSVersionInfo(
  ffi=FixedFileInfo(filevers=($tuple, 0), prodvers=($tuple, 0)),
  kids=[
    StringFileInfo([StringTable('040904B0', [
      StringStruct('FileDescription', 'ProjectSync'),
      StringStruct('ProductName', 'ProjectSync'),
      StringStruct('FileVersion', '$version'),
      StringStruct('ProductVersion', '$version'),
      StringStruct('OriginalFilename', 'ProjectSync.exe')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"@ | Set-Content -Encoding utf8 build\version.txt

pyinstaller --noconfirm --clean --onefile --windowed --name ProjectSync `
    --specpath build --icon "$PWD\packaging\projectsync.ico" --version-file "$PWD\build\version.txt" `
    --paths src --add-data "$PWD\src\projectsync\ui\assets;projectsync\ui\assets" `
    packaging\launcher.py
if ($LASTEXITCODE) { exit $LASTEXITCODE }
