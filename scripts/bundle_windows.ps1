param(
    [string]$AppName = "车辆审核助手"
)

$ErrorActionPreference = "Stop"

$ProjectDir = Split-Path -Parent $PSScriptRoot
$AppDir = Join-Path $ProjectDir "dist\$AppName"
$InternalDir = Join-Path $AppDir "_internal"
$BrowserTarget = Join-Path $InternalDir "ms-playwright"

if (-not (Test-Path $AppDir)) {
    throw "未找到打包目录：$AppDir。请先执行 PyInstaller 构建。"
}

$BrowserSource = $env:PLAYWRIGHT_BROWSERS_PATH
if ([string]::IsNullOrWhiteSpace($BrowserSource)) {
    $BrowserSource = Join-Path $env:LOCALAPPDATA "ms-playwright"
}

if (-not (Test-Path $BrowserSource)) {
    throw "未找到 Playwright Chromium：$BrowserSource。请先执行 python -m playwright install chromium。"
}

Write-Host "[1/3] 复制 Chromium 到 App 内置目录..."
New-Item -ItemType Directory -Force -Path $BrowserTarget | Out-Null
Copy-Item -Path (Join-Path $BrowserSource "*") -Destination $BrowserTarget -Recurse -Force

$ChromeExe = Get-ChildItem -Path $BrowserTarget -Recurse -Filter "chrome.exe" -ErrorAction SilentlyContinue |
    Select-Object -First 1
if (-not $ChromeExe) {
    throw "复制后未找到 chrome.exe，Chromium 可能不完整。"
}
Write-Host "Chromium: $($ChromeExe.FullName)"

Write-Host "[2/3] 补充 Chromium 所需的 VC++ 运行库..."
$VcRuntimePattern = '^(vcruntime140|msvcp140|concrt140)'
$VcDlls = Get-ChildItem -Path (Join-Path $env:WINDIR "System32") -Filter "*.dll" -ErrorAction SilentlyContinue |
    Where-Object { $_.Name -match $VcRuntimePattern }

foreach ($BrowserVersionDir in Get-ChildItem -Path $BrowserTarget -Directory) {
    $ChromeWinDir = Join-Path $BrowserVersionDir.FullName "chrome-win"
    if (Test-Path $ChromeWinDir) {
        foreach ($Dll in $VcDlls) {
            Copy-Item -Path $Dll.FullName -Destination $ChromeWinDir -Force
        }
    }
}

Write-Host "[3/3] 压缩 Windows 便携版..."
$ZipPath = Join-Path $ProjectDir "dist\$AppName-Windows.zip"
if (Test-Path $ZipPath) {
    Remove-Item $ZipPath -Force
}
Compress-Archive -Path $AppDir -DestinationPath $ZipPath -CompressionLevel Optimal

Write-Host "完成：$ZipPath"
