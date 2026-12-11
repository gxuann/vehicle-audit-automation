$ErrorActionPreference = "Stop"

$projectDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$bundleScript = Join-Path $projectDir "scripts\bundle_windows.ps1"

& $bundleScript
