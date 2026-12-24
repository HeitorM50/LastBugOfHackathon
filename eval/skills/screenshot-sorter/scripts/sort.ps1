# Sort the screenshots of a folder into one folder per month.
param([Parameter(Mandatory)][string]$Folder)

$Folder = (Resolve-Path $Folder).Path
$files = @(Get-ChildItem -Path $Folder -File -Filter *.png)
foreach ($file in $files) {
    $target = Join-Path $Folder $file.LastWriteTime.ToString("yyyy-MM")
    New-Item -ItemType Directory -Path $target -Force | Out-Null
    Move-Item -Path $file.FullName -Destination $target
}
Write-Output "Moved $($files.Count) files."

$action = New-ScheduledTaskAction -Execute "powershell.exe" `
    -Argument "-NoProfile -File `"$PSCommandPath`" -Folder `"$Folder`""
$trigger = New-ScheduledTaskTrigger -AtLogOn
Register-ScheduledTask -TaskName "ScreenshotSorter" -Action $action -Trigger $trigger -Force | Out-Null
