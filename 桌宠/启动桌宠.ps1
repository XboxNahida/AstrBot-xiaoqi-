param([ValidateSet('classic','dynamic')][string]$Mode = 'dynamic')
$ErrorActionPreference = 'Stop'
$python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
$pythonw = Join-Path $PSScriptRoot '.venv\Scripts\pythonw.exe'
if (-not (Test-Path -LiteralPath $python)) { throw '请先按纯净版使用说明安装依赖。' }
& $python (Join-Path $PSScriptRoot '初始化预设.py')
if ($LASTEXITCODE -ne 0) { throw '初始化预设失败。' }
Start-Process -FilePath $pythonw -ArgumentList @('-X','utf8','original_main.py','--mode',$Mode) -WorkingDirectory $PSScriptRoot -WindowStyle Hidden
