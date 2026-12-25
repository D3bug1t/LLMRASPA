# Creates "LLM-RASPA" shortcuts on the Desktop and in the Start menu.
# Run from PowerShell:  powershell -ExecutionPolicy Bypass -File desktop\install_shortcuts.ps1
$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$project = Split-Path -Parent $here
$pythonw = (Get-Command pythonw.exe -ErrorAction Stop).Source
$launcher = Join-Path $here "launch.pyw"
$icon = Join-Path $here "llmraspa.ico"

$shell = New-Object -ComObject WScript.Shell
foreach ($folder in @([Environment]::GetFolderPath("Desktop"), [Environment]::GetFolderPath("Programs"))) {
    $path = Join-Path $folder "LLM-RASPA.lnk"
    $lnk = $shell.CreateShortcut($path)
    $lnk.TargetPath = $pythonw
    $lnk.Arguments = "`"$launcher`""
    $lnk.WorkingDirectory = $project
    $lnk.IconLocation = "$icon,0"
    $lnk.Description = "LLM-RASPA: natural-language MOF adsorption simulations"
    $lnk.Save()
    Write-Host "Created $path"
}
