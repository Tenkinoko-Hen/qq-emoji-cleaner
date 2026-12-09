$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

Write-Host "[1/4] Generating app icon and splash image..."
.\.venv\Scripts\python.exe scripts\make_icon.py

Write-Host "[2/4] Running PyInstaller build (onefile + portable onedir)..."
.\.venv\Scripts\pyinstaller.exe --clean --noconfirm --distpath ".\build\stage_dist" qq_emoji_cleaner.spec
if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller build failed with exit code $LASTEXITCODE"
}

Write-Host "[3/4] Assembling v2.4.2 release artifacts..."
New-Item -ItemType Directory -Force -Path ".\release" | Out-Null

$exeSrc = ".\dist\QQ表情管家.exe"
$exeRel = ".\release\QQ表情管家-v2.4.2-win64.exe"
try { Copy-Item -Force ".\build\stage_dist\QQ表情管家.exe" $exeSrc -ErrorAction Stop } catch { Write-Warning "dist\QQ表情管家.exe 正在运行中，已跳过覆盖" }
Copy-Item -Force ".\build\stage_dist\QQ表情管家.exe" $exeRel

$oneZip = ".\release\QQ表情管家-v2.4.2-win64.zip"
if (Test-Path $oneZip) { Remove-Item -Force $oneZip }
Compress-Archive -Path $exeRel, ".\release\使用说明.txt" -DestinationPath $oneZip

$portableDir = ".\dist\QQ表情管家-v2.4.2-便携版"
if (Test-Path $portableDir) { Remove-Item -Recurse -Force $portableDir }
Copy-Item -Recurse -Force ".\build\stage_dist\QQ表情管家-便携版" $portableDir
Copy-Item -Force ".\release\使用说明.txt" (Join-Path $portableDir "使用说明.txt")

$portableZip = ".\release\QQ表情管家-v2.4.2-win64-秒开便携版.zip"
if (Test-Path $portableZip) { Remove-Item -Force $portableZip }
Compress-Archive -Path $portableDir -DestinationPath $portableZip

Write-Host "[4/4] Done! Output files:"
Get-Item $exeSrc, $exeRel, $oneZip, $portableZip | Select-Object Name, @{Name='SizeMB';Expression={[Math]::Round($_.Length/1MB, 2)}}, FullName
