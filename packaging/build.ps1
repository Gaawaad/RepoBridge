# Builds dist\RepoBridge.exe and dist\RepoBridge-<version>-setup.exe. Run from the repository root in an environment that has
# the project and PyInstaller installed:  pip install -e . "pyinstaller>=6.11,<7"
# The installer also needs Inno Setup 6.3 or newer: https://jrsoftware.org/isdl.php
$ErrorActionPreference = "Stop"
$version = python -c "import repobridge; print(repobridge.__version__)"
$tuple = ($version -split "\.") -join ", "
New-Item -ItemType Directory -Force build | Out-Null
@"
VSVersionInfo(
  ffi=FixedFileInfo(filevers=($tuple, 0), prodvers=($tuple, 0)),
  kids=[
    StringFileInfo([StringTable('040904B0', [
      StringStruct('FileDescription', 'RepoBridge'),
      StringStruct('ProductName', 'RepoBridge'),
      StringStruct('FileVersion', '$version'),
      StringStruct('ProductVersion', '$version'),
      StringStruct('OriginalFilename', 'RepoBridge.exe')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"@ | Set-Content -Encoding utf8 build\version.txt

pyinstaller --noconfirm --clean packaging\repobridge.spec
if ($LASTEXITCODE) { exit $LASTEXITCODE }

$compiler = (Get-Command iscc -ErrorAction SilentlyContinue).Source
if (-not $compiler) { $compiler = "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe" }
& $compiler /Qp "/DVersion=$version" packaging\installer.iss
if ($LASTEXITCODE) { exit $LASTEXITCODE }
