[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidateNotNullOrEmpty()]
    [string]$GitHubToken,

    [Parameter(Mandatory = $true)]
    [ValidateRange(1, 9223372036854775807)]
    [long]$ArtifactId,

    [Parameter(Mandatory = $true)]
    [ValidatePattern("^[0-9a-f]{64}$")]
    [string]$NupkgSha256,

    [Parameter(Mandatory = $true)]
    [ValidatePattern("^[0-9a-f]{64}$")]
    [string]$AppAsarSha256,

    [Parameter(Mandatory = $true)]
    [ValidatePattern("^[0-9a-f]{64}$")]
    [string]$DesktopSha256,

    [ValidatePattern("^[0-9]+\.[0-9]+\.[0-9]+$")]
    [string]$Version = "0.3.7",

    [string]$InstallRoot = "C:\Users\qaadmin\AppData\Local\InnervisionDesktop",
    [string]$NupkgName = "InnervisionDesktop-0.3.7-full.nupkg",

    [ValidatePattern("^[A-Za-z0-9 _.-]{1,128}$")]
    [string]$RegularWorkerTaskName = "InnervisionSynth24x7",

    [ValidatePattern("^[A-Za-z0-9 _.-]{1,128}$")]
    [string]$StartRecordingTaskName = "Innervision Desktop Recording Start",

    [ValidatePattern("^[A-Za-z0-9 _.-]{1,128}$")]
    [string]$StopRecordingTaskName = "Innervision Desktop Recording Stop"
)

$ErrorActionPreference = "Stop"
$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$deployRoot = "C:\qa\phase0-v3\desktop-agent-deploy\artifact-$ArtifactId-$stamp"
$archivePath = Join-Path $deployRoot "artifact.zip"
$artifactRoot = Join-Path $deployRoot "artifact"
$packageRoot = Join-Path $deployRoot "package"
$targetDirectory = Join-Path $InstallRoot "app-$Version"
$targetExecutable = Join-Path $targetDirectory "Innervision Desktop.exe"
$targetAsar = Join-Path $targetDirectory "resources\app.asar"
$backupDirectory = "C:\qa\phase0-v3\backups\desktop-agent-$Version-$stamp"
$oldDirectoryMoved = $false
$newDirectoryInstalled = $false
$restartRegularWorker = $false

try {
    New-Item -ItemType Directory -Force -Path $deployRoot,$artifactRoot,$packageRoot | Out-Null
    $headers = @{
        Authorization = "Bearer $GitHubToken"
        Accept = "application/vnd.github+json"
        "X-GitHub-Api-Version" = "2022-11-28"
        "User-Agent" = "innervision-desktop-artifact-deployment"
    }
    $artifactUri = "https://api.github.com/repos/InnervisionHQ/innervision-apps/actions/artifacts/$ArtifactId/zip"
    Invoke-WebRequest -Uri $artifactUri -Headers $headers -OutFile $archivePath -UseBasicParsing
    Expand-Archive -LiteralPath $archivePath -DestinationPath $artifactRoot -Force

    $nupkgPath = Join-Path $artifactRoot $NupkgName
    if (-not (Test-Path -LiteralPath $nupkgPath -PathType Leaf)) {
        throw "desktop_nupkg_missing"
    }
    $nupkgHash = (Get-FileHash -LiteralPath $nupkgPath -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($nupkgHash -ne $NupkgSha256) {
        throw "desktop_nupkg_sha256_mismatch"
    }
    $packageArchive = Join-Path $deployRoot "package.zip"
    Copy-Item -LiteralPath $nupkgPath -Destination $packageArchive -Force
    Expand-Archive -LiteralPath $packageArchive -DestinationPath $packageRoot -Force

    $stagedDirectory = Join-Path $packageRoot "lib\net45"
    $stagedExecutable = Join-Path $stagedDirectory "Innervision Desktop.exe"
    $stagedAsar = Join-Path $stagedDirectory "resources\app.asar"
    if (-not (Test-Path -LiteralPath $stagedExecutable -PathType Leaf) -or
        -not (Test-Path -LiteralPath $stagedAsar -PathType Leaf)) {
        throw "desktop_package_layout_invalid"
    }
    $desktopHash = (Get-FileHash -LiteralPath $stagedExecutable -Algorithm SHA256).Hash.ToLowerInvariant()
    $asarHash = (Get-FileHash -LiteralPath $stagedAsar -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($desktopHash -ne $DesktopSha256) {
        throw "desktop_executable_sha256_mismatch"
    }
    if ($asarHash -ne $AppAsarSha256) {
        throw "desktop_app_asar_sha256_mismatch"
    }

    $regularTask = Get-ScheduledTask -TaskName $RegularWorkerTaskName -ErrorAction SilentlyContinue
    $restartRegularWorker = $null -ne $regularTask -and $regularTask.State -eq "Running"
    Stop-ScheduledTask -TaskName $RegularWorkerTaskName -ErrorAction SilentlyContinue
    Stop-ScheduledTask -TaskName $StartRecordingTaskName -ErrorAction SilentlyContinue
    Stop-ScheduledTask -TaskName $StopRecordingTaskName -ErrorAction SilentlyContinue
    Start-Sleep -Seconds 3

    $installPrefix = ([IO.Path]::GetFullPath($InstallRoot)).TrimEnd("\") + "\"
    Get-CimInstance Win32_Process |
        Where-Object {
            $_.Name -eq "Innervision Desktop.exe" -and
            $_.ExecutablePath -and
            ([IO.Path]::GetFullPath($_.ExecutablePath)).StartsWith(
                $installPrefix,
                [StringComparison]::OrdinalIgnoreCase
            )
        } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    $processDeadline = (Get-Date).AddSeconds(30)
    do {
        Start-Sleep -Seconds 1
        $desktopProcesses = @(
            Get-CimInstance Win32_Process |
                Where-Object {
                    $_.Name -eq "Innervision Desktop.exe" -and
                    $_.ExecutablePath -and
                    ([IO.Path]::GetFullPath($_.ExecutablePath)).StartsWith(
                        $installPrefix,
                        [StringComparison]::OrdinalIgnoreCase
                    )
                }
        )
    } while ($desktopProcesses.Count -gt 0 -and (Get-Date) -lt $processDeadline)
    if ($desktopProcesses.Count -gt 0) {
        throw "desktop_processes_did_not_stop"
    }

    if (Test-Path -LiteralPath $targetDirectory) {
        New-Item -ItemType Directory -Force -Path (Split-Path -Parent $backupDirectory) | Out-Null
        Move-Item -LiteralPath $targetDirectory -Destination $backupDirectory
        $oldDirectoryMoved = $true
    }
    Move-Item -LiteralPath $stagedDirectory -Destination $targetDirectory
    $newDirectoryInstalled = $true

    if ((Get-FileHash -LiteralPath $targetExecutable -Algorithm SHA256).Hash.ToLowerInvariant() -ne $DesktopSha256 -or
        (Get-FileHash -LiteralPath $targetAsar -Algorithm SHA256).Hash.ToLowerInvariant() -ne $AppAsarSha256) {
        throw "desktop_installed_hash_mismatch"
    }

    if ($restartRegularWorker) {
        Start-ScheduledTask -TaskName $RegularWorkerTaskName
    }

    Remove-Item -LiteralPath $deployRoot -Recurse -Force

    [pscustomobject]@{
        deployed = $true
        artifact_id = $ArtifactId
        version = $Version
        nupkg_sha256 = $nupkgHash
        desktop_sha256 = $desktopHash
        app_asar_sha256 = $asarHash
        backup = if ($oldDirectoryMoved) { $backupDirectory } else { $null }
        regular_worker_restarted = $restartRegularWorker
        staging_removed = -not (Test-Path -LiteralPath $deployRoot)
    } | ConvertTo-Json -Compress
} catch {
    if ($newDirectoryInstalled -and (Test-Path -LiteralPath $targetDirectory)) {
        Move-Item -LiteralPath $targetDirectory -Destination "$targetDirectory.failed-$stamp" -Force -ErrorAction SilentlyContinue
    }
    if ($oldDirectoryMoved -and (Test-Path -LiteralPath $backupDirectory) -and
        -not (Test-Path -LiteralPath $targetDirectory)) {
        Move-Item -LiteralPath $backupDirectory -Destination $targetDirectory -ErrorAction SilentlyContinue
    }
    if ($restartRegularWorker) {
        Start-ScheduledTask -TaskName $RegularWorkerTaskName -ErrorAction SilentlyContinue
    }
    throw
} finally {
    Remove-Variable -Name GitHubToken -Force -ErrorAction SilentlyContinue
}
