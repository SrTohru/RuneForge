# Runeforge — instalador (crea el acceso directo, sin usar el .bat)
# Uso: clic derecho sobre este archivo → "Ejecutar con PowerShell".
$ErrorActionPreference = 'Stop'

$app = $PSScriptRoot
if (-not $app) { $app = (Get-Location).Path }
$main = Join-Path $app 'main.py'
$ico = Join-Path $app 'app.ico'
if (-not (Test-Path $main)) {
    Write-Error "No encuentro main.py junto a este script ($main). Descomprime todo el proyecto primero."
    exit 1
}

# 1) localizar pythonw (lanza sin consola)
function Find-Python {
    foreach ($ver in @('Python313', 'Python312', 'Python311', 'Python310')) {
        $c = "$env:LOCALAPPDATA\Programs\Python\$ver\pythonw.exe"
        if (Test-Path $c) { return $c }
    }
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if ($cmd) {
        $w = Join-Path (Split-Path $cmd.Source) 'pythonw.exe'
        if (Test-Path $w) { return $w }
        return $cmd.Source
    }
    return $null
}

$pyw = Find-Python
if (-not $pyw) {
    $resp = Read-Host "No encuentro Python. ¿Lo instalo ahora con winget? (s/n)"
    if ($resp -match '^[sS]') {
        winget install -e --id Python.Python.3.12 --silent --accept-source-agreements --accept-package-agreements
        $pyw = Find-Python
    }
}
if (-not $pyw) {
    Write-Error "Necesitas Python 3.10+ (https://www.python.org/downloads/). Vuelve a ejecutar este instalador después de instalarlo."
    exit 1
}
Write-Host "Python encontrado: $pyw"

# 2) crear los accesos directos
$ws = New-Object -ComObject WScript.Shell
function New-Link($path) {
    $lnk = $ws.CreateShortcut($path)
    $lnk.TargetPath = $pyw
    $lnk.Arguments = '"' + $main + '"'
    $lnk.WorkingDirectory = $app
    if (Test-Path $ico) { $lnk.IconLocation = "$ico,0" }
    $lnk.Description = 'Runeforge - builds y runas de League of Legends'
    $lnk.Save()
}

$desktop = [Environment]::GetFolderPath('Desktop')
New-Link (Join-Path $desktop 'Runeforge.lnk')
$start = "$env:APPDATA\Microsoft\Windows\Start Menu\Programs"
New-Link (Join-Path $start 'Runeforge.lnk')

Write-Host ""
Write-Host "Acceso creado: $desktop\Runeforge.lnk"
Write-Host "Acceso creado: $start\Runeforge.lnk"
Write-Host ""
Write-Host "Listo. Abre 'Runeforge' desde el acceso directo (sin consola)."
Write-Host "Para anclarlo a la barra de tareas: clic derecho al acceso -> Anclar a la barra de tareas."

$launch = Read-Host "¿Abrir Runeforge ahora? (s/n)"
if ($launch -match '^[sS]') {
    Start-Process -FilePath $pyw -ArgumentList ('"' + $main + '"') -WorkingDirectory $app
}
