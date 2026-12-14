# Mihomo Core 桌面版一键构建 (Windows)
# 产物：desktop\dist\MihomoCore-Win-Portable-<ver>-x64.exe
#      desktop\dist\MihomoCore-Win-Setup-<ver>-x64.exe (需安装 Inno Setup 6)
param(
    [string]$Version = "",
    [switch]$SkipAssetDownload
)

$ErrorActionPreference = "Stop"
$DesktopDir = $PSScriptRoot
$RepoDir = Split-Path $DesktopDir -Parent

if (-not $Version) {
    $m = Select-String -Path (Join-Path $RepoDir "manifest") -Pattern '^version\s*=\s*([0-9.]+)' | Select-Object -First 1
    $Version = if ($m) { $m.Matches[0].Groups[1].Value } else { "2.0.0" }
}

Write-Host "== Mihomo Core Windows Desktop Build (v$Version) ==" -ForegroundColor Cyan

$Stage = Join-Path $DesktopDir "staging"
if (-not $SkipAssetDownload) {
    if (Test-Path $Stage) { Remove-Item -Recurse -Force $Stage }
    New-Item -ItemType Directory -Force -Path $Stage | Out-Null

    function Resolve-LatestTag([string]$Repo) {
        $resp = Invoke-RestMethod -Uri "https://api.github.com/repos/$Repo/releases/latest" -Headers @{"User-Agent"="mihomo-core-build"}
        return $resp.tag_name
    }

    $mTag = Resolve-LatestTag "MetaCubeX/mihomo"
    $rTag = Resolve-LatestTag "MetaCubeX/meta-rules-dat"
    $pTag = Resolve-LatestTag "MetaCubeX/metacubexd"

    $mZip = Join-Path $Stage "mihomo.zip"
    Invoke-WebRequest -Uri "https://github.com/MetaCubeX/mihomo/releases/download/$mTag/mihomo-windows-amd64-$mTag.zip" -OutFile $mZip
    Expand-Archive -Path $mZip -DestinationPath (Join-Path $Stage "mbin") -Force
    $exe = Get-ChildItem (Join-Path $Stage "mbin") -Filter "*.exe" | Select-Object -First 1
    Copy-Item $exe.FullName (Join-Path $Stage "mihomo.exe")

    Invoke-WebRequest -Uri "https://github.com/MetaCubeX/meta-rules-dat/releases/download/$rTag/geoip.metadb" -OutFile (Join-Path $Stage "geoip.metadb")
    Invoke-WebRequest -Uri "https://github.com/MetaCubeX/meta-rules-dat/releases/download/$rTag/geosite.dat" -OutFile (Join-Path $Stage "geosite.dat")

    $pTgz = Join-Path $Stage "panel.tgz"
    Invoke-WebRequest -Uri "https://github.com/MetaCubeX/metacubexd/releases/download/$pTag/compressed-dist.tgz" -OutFile $pTgz
    $pDir = Join-Path $Stage "panel-dist"
    New-Item -ItemType Directory -Force -Path $pDir | Out-Null
    tar -xzf $pTgz -C $pDir
    Set-Content -Path (Join-Path $pDir ".panel-version") -Value $pTag -Encoding UTF8
}

Push-Location $DesktopDir
try {
    python gen_desktop_icons.py
    $commonArgs = @(
        "--noconfirm", "--clean", "--windowed",
        "--name", "MihomoCore",
        "--icon", "icon.ico",
        "--paths", (Join-Path $RepoDir "app"),
        "--paths", $DesktopDir,
        "--hidden-import", "status_server",
        "--hidden-import", "core_manager",
        "--hidden-import", "tray_core",
        "--add-data", "icon.png;.",
        "--add-data", "icon.ico;.",
        "--add-data", "icon-tray-on.png;.",
        "--add-data", "icon-tray-off.png;.",
        "--add-data", "$Stage\mihomo.exe;.",
        "--add-data", "$Stage\geoip.metadb;.",
        "--add-data", "$Stage\geosite.dat;.",
        "--add-data", "$Stage\panel-dist;panel-dist"
    )
    Copy-Item (Join-Path $RepoDir "app\mihomoctl") (Join-Path $Stage "mihomoctl.py") -Force

    pyinstaller @commonArgs --onedir tray_app.py
    pyinstaller @commonArgs --onefile tray_app.py
    Copy-Item "dist\MihomoCore.exe" "dist\MihomoCore-Win-Portable-$Version-x64.exe" -Force

    pyinstaller --noconfirm --clean --console --onefile `
        --name "mihomoctl" `
        --icon "icon.ico" `
        --paths (Join-Path $RepoDir "app") `
        --paths $Stage `
        --paths $DesktopDir `
        --hidden-import "status_server" `
        --hidden-import "core_manager" `
        --hidden-import "mihomoctl" `
        ctl_entry.py
    Copy-Item "dist\mihomoctl.exe" "dist\MihomoCore\mihomoctl.exe" -Force

    $iscc = Get-Command "iscc.exe" -ErrorAction SilentlyContinue
    if (-not $iscc) {
        $cand = "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe"
        if (Test-Path $cand) { $iscc = $cand }
    }
    if ($iscc) {
        & $iscc "/DAppVersion=$Version" "/DStageDir=dist\MihomoCore" "/DOutputName=MihomoCore-Win-Setup-$Version-x64" installer.iss
    } else {
        Write-Warning "ISCC.exe not found; skipped Setup installer."
    }
} finally {
    Pop-Location
}
