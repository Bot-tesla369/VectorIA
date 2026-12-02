# Instala VectorIA en Windows 11 (crea .venv, acceso directo en Menú Inicio y comando vectoria).
param(
    [switch]$Uninstall,
    [switch]$DesktopShortcut
)

$ErrorActionPreference = "Stop"
$AppDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$BinDir = Join-Path $env:LOCALAPPDATA "VectorIA\bin"
$CmdPath = Join-Path $BinDir "vectoria.cmd"
$StartMenuLink = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\VectorIA.lnk"
$DesktopLink = Join-Path ([Environment]::GetFolderPath("Desktop")) "VectorIA.lnk"
$IcoPath = Join-Path $AppDir "assets\vectoria.ico"

if ($Uninstall) {
    Remove-Item -Force -ErrorAction SilentlyContinue $CmdPath, $StartMenuLink, $DesktopLink
    Write-Host "VectorIA desinstalado. Tus datos siguen en $env:APPDATA\VectorIA y $env:LOCALAPPDATA\VectorIA."
    exit 0
}

function Find-Python {
    if (Get-Command py -ErrorAction SilentlyContinue) {
        $ok = & py -3 -c "import sys; print(sys.executable if sys.version_info >= (3, 11) else '')" 2>$null
        if ($ok) { return $ok.Trim() }
    }
    if (Get-Command python -ErrorAction SilentlyContinue) {
        $ok = & python -c "import sys; print(sys.executable if sys.version_info >= (3, 11) else '')" 2>$null
        if ($ok) { return $ok.Trim() }
    }
    return $null
}

$PythonSys = Find-Python
if (-not $PythonSys) {
    Write-Error "Se requiere Python 3.11 o superior. Instálalo con: winget install Python.Python.3.13"
    exit 1
}

$VenvDir = Join-Path $AppDir ".venv"
if (-not (Test-Path $VenvDir)) {
    & $PythonSys -m venv $VenvDir
}
$VenvPython = Join-Path $VenvDir "Scripts\python.exe"
$VenvPythonW = Join-Path $VenvDir "Scripts\pythonw.exe"
if (-not (Test-Path $VenvPythonW)) { $VenvPythonW = $VenvPython }

& $VenvPython -m pip install --upgrade pip | Out-Null
$ReqFile = Join-Path $AppDir "requirements.txt"
if (Test-Path $ReqFile) {
    & $VenvPython -m pip install -r $ReqFile
} else {
    & $VenvPython -m pip install "PyQt6>=6.4" "httpx>=0.24" "keyring>=23.0" "PyYAML>=6.0"
}

# Genera assets\vectoria.ico desde assets\vectoria.svg usando PyQt6 (PNG embebido en ICO).
$SvgPath = Join-Path $AppDir "assets\vectoria.svg"
if (Test-Path $SvgPath) {
    $genIco = @'
import struct, sys
from pathlib import Path
from PyQt6.QtCore import QBuffer, QIODevice, Qt
from PyQt6.QtGui import QImage, QPainter
from PyQt6.QtSvg import QSvgRenderer
from PyQt6.QtWidgets import QApplication

app = QApplication([])
renderer = QSvgRenderer(sys.argv[1])
img = QImage(256, 256, QImage.Format.Format_ARGB32)
img.fill(Qt.GlobalColor.transparent)
p = QPainter(img)
renderer.render(p)
p.end()
buf = QBuffer()
buf.open(QIODevice.OpenModeFlag.WriteOnly)
img.save(buf, "PNG")
png = bytes(buf.data())
header = struct.pack("<HHH", 0, 1, 1)
entry = struct.pack("<BBBBHHII", 0, 0, 0, 0, 1, 32, len(png), 22)
Path(sys.argv[2]).write_bytes(header + entry + png)
'@
    try {
        & $VenvPython -c $genIco $SvgPath $IcoPath
    } catch {
        Write-Warning "No se pudo generar vectoria.ico: $_"
    }
}

New-Item -ItemType Directory -Force -Path $BinDir | Out-Null
$MainPy = Join-Path $AppDir "main.py"
$CmdContent = @"
@echo off
setlocal
set "APP=$MainPy"
if not exist "%APP%" (
  echo VectorIA ya no esta en $AppDir. Ejecuta install.ps1 desde su carpeta actual. 1>&2
  exit /b 1
)
if "%~1"=="--debug" goto console
if "%~1"=="--check-secrets" goto console
start "" "$VenvPythonW" "%APP%" %*
exit /b 0
:console
"$VenvPython" "%APP%" %*
"@
Set-Content -Path $CmdPath -Value $CmdContent -Encoding ASCII

# Añadir BinDir al PATH del usuario sin duplicados.
$UserPath = [Environment]::GetEnvironmentVariable("Path", "User")
$Parts = @()
if ($UserPath) { $Parts = $UserPath.Split(";") | Where-Object { $_ } }
if ($Parts -notcontains $BinDir) {
    $NewPath = (@($Parts) + $BinDir) -join ";"
    [Environment]::SetEnvironmentVariable("Path", $NewPath, "User")
}

function New-Shortcut($Path) {
    $Wsh = New-Object -ComObject WScript.Shell
    $Sc = $Wsh.CreateShortcut($Path)
    $Sc.TargetPath = $VenvPythonW
    $Sc.Arguments = "`"$MainPy`""
    $Sc.WorkingDirectory = $AppDir
    $Sc.Description = "VectorIA - Orquestador multiagente local"
    if (Test-Path $IcoPath) { $Sc.IconLocation = $IcoPath }
    $Sc.Save()
}

New-Shortcut $StartMenuLink
if ($DesktopShortcut) { New-Shortcut $DesktopLink }

Write-Host "VectorIA instalado en Windows 11."
Write-Host "  Menú Inicio: $StartMenuLink"
Write-Host "  Comando CLI: $CmdPath (abre una terminal nueva para usar 'vectoria')"
Write-Host "  Configuración: $env:APPDATA\VectorIA   Datos/Logs: $env:LOCALAPPDATA\VectorIA"
