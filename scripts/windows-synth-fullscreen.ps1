[CmdletBinding()]
param(
    [ValidateNotNullOrEmpty()]
    [string]$ElectronExecutable = 'C:\qa\electron\electron.exe',

    [ValidateSet('synth-worker', 'synth-rotator')]
    [string]$ProcessMarker = 'synth-worker',

    [ValidateRange(640, 16384)]
    [int]$VisibleWidth = 1920,

    [ValidateRange(480, 16384)]
    [int]$VisibleHeight = 1080,

    [ValidateRange(0, 4096)]
    [int]$CropBottomPixels = 200,

    [ValidateRange(100, 5000)]
    [int]$PollMilliseconds = 750,

    [ValidateNotNullOrEmpty()]
    [string]$LogPath = 'C:\qa\phase0-v3\output\fullscreen-watchdog.log'
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

if ([Environment]::OSVersion.Platform -ne [PlatformID]::Win32NT) {
    throw 'Windows is required.'
}

function Resolve-RequiredFile {
    param(
        [Parameter(Mandatory = $true)]
        [string]$Path,
        [Parameter(Mandatory = $true)]
        [string]$Description
    )

    $item = Get-Item -LiteralPath $Path -Force -ErrorAction SilentlyContinue
    if ($null -eq $item -or $item.PSIsContainer) {
        throw "$Description does not exist."
    }
    if (
        ($item.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0
    ) {
        throw "$Description cannot be a reparse point."
    }
    return $item.FullName
}

function Initialize-LogPath {
    param([Parameter(Mandatory = $true)][string]$Path)

    $fullPath = [System.IO.Path]::GetFullPath($Path)
    $parent = Split-Path -Parent $fullPath
    $parentItem = Get-Item `
        -LiteralPath $parent `
        -Force `
        -ErrorAction SilentlyContinue
    if ($null -eq $parentItem -or -not $parentItem.PSIsContainer) {
        throw 'Fullscreen log parent does not exist.'
    }
    if (
        ($parentItem.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0
    ) {
        throw 'Fullscreen log parent cannot be a reparse point.'
    }
    $existing = Get-Item `
        -LiteralPath $fullPath `
        -Force `
        -ErrorAction SilentlyContinue
    if ($null -ne $existing) {
        if ($existing.PSIsContainer) {
            throw 'Fullscreen log path cannot be a directory.'
        }
        if (
            ($existing.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0
        ) {
            throw 'Fullscreen log path cannot be a reparse point.'
        }
    }
    return $fullPath
}

function Write-FullscreenRecord {
    param(
        [Parameter(Mandatory = $true)]
        [string]$Event,
        [Parameter(Mandatory = $true)]
        [int]$ProcessId,
        [Parameter(Mandatory = $true)]
        [int]$SessionId,
        [string]$Detail = ''
    )

    $record = [ordered]@{
        timestamp = [DateTime]::UtcNow.ToString('o')
        event = $Event
        process_id = $ProcessId
        session_id = $SessionId
    }
    if (-not [string]::IsNullOrWhiteSpace($Detail)) {
        $record.detail = $Detail
    }
    $line = $record | ConvertTo-Json -Compress
    Add-Content -LiteralPath $script:ResolvedLogPath -Value $line -Encoding UTF8
}

Add-Type @'
using System;
using System.Runtime.InteropServices;

public static class InnervisionSynthFullscreenWindow {
    [StructLayout(LayoutKind.Sequential)]
    public struct RECT {
        public int Left;
        public int Top;
        public int Right;
        public int Bottom;
    }

    [DllImport("user32.dll", SetLastError = true)]
    public static extern IntPtr GetWindowLongPtr(IntPtr window, int index);

    [DllImport("user32.dll", SetLastError = true)]
    public static extern IntPtr SetWindowLongPtr(
        IntPtr window,
        int index,
        IntPtr value
    );

    [DllImport("user32.dll", SetLastError = true)]
    public static extern bool SetWindowPos(
        IntPtr window,
        IntPtr insertAfter,
        int x,
        int y,
        int width,
        int height,
        uint flags
    );

    [DllImport("user32.dll", SetLastError = true)]
    public static extern bool SetMenu(IntPtr window, IntPtr menu);

    [DllImport("user32.dll")]
    public static extern bool DrawMenuBar(IntPtr window);

    [DllImport("user32.dll")]
    public static extern bool SetForegroundWindow(IntPtr window);

    [DllImport("user32.dll")]
    public static extern bool GetWindowRect(IntPtr window, out RECT rectangle);
}
'@

$resolvedElectron = Resolve-RequiredFile `
    -Path $ElectronExecutable `
    -Description 'Electron executable'
$processMarkerPattern = (
    '(?:^|\s)--' + [regex]::Escape($ProcessMarker) + '(?:\s|$)'
)
$script:ResolvedLogPath = Initialize-LogPath -Path $LogPath
$sessionId = (Get-Process -Id $PID).SessionId
$windowHeight = $VisibleHeight + $CropBottomPixels
$applied = @{}
$removedWindowStyle = [int64]0x00CF0000
$frameChangedAndShow = [uint32]0x0060

while ($true) {
    $live = @{}
    $candidates = @(
        Get-CimInstance Win32_Process `
            -Filter "Name = 'electron.exe'" `
            -ErrorAction SilentlyContinue |
            Where-Object {
                $_.ExecutablePath -and
                $_.ExecutablePath.Equals(
                    $resolvedElectron,
                    [System.StringComparison]::OrdinalIgnoreCase
                ) -and
                [int]$_.SessionId -eq $sessionId -and
                $_.CommandLine -and
                $_.CommandLine -match $processMarkerPattern
            }
    )
    foreach ($candidate in $candidates) {
        $candidateId = [int]$candidate.ProcessId
        $live[$candidateId] = $true
        $firstApplication = -not $applied.ContainsKey($candidateId)
        try {
            $process = Get-Process -Id $candidateId -ErrorAction Stop
            $window = $process.MainWindowHandle
            if ($window -eq [IntPtr]::Zero) {
                continue
            }
            $style = (
                [InnervisionSynthFullscreenWindow]::GetWindowLongPtr(
                    $window,
                    -16
                )
            ).ToInt64()
            $newStyle = $style -band (-bnot $removedWindowStyle)
            [void][InnervisionSynthFullscreenWindow]::SetWindowLongPtr(
                $window,
                -16,
                [IntPtr]$newStyle
            )
            [void][InnervisionSynthFullscreenWindow]::SetMenu(
                $window,
                [IntPtr]::Zero
            )
            [void][InnervisionSynthFullscreenWindow]::DrawMenuBar($window)
            $positioned = [InnervisionSynthFullscreenWindow]::SetWindowPos(
                $window,
                [IntPtr]::Zero,
                0,
                0,
                $VisibleWidth,
                $windowHeight,
                $frameChangedAndShow
            )
            if ($firstApplication) {
                [void][InnervisionSynthFullscreenWindow]::SetForegroundWindow($window)
            }
            $rectangle = New-Object InnervisionSynthFullscreenWindow+RECT
            $measured = [InnervisionSynthFullscreenWindow]::GetWindowRect(
                $window,
                [ref]$rectangle
            )
            if (
                -not $positioned -or
                -not $measured -or
                $rectangle.Left -ne 0 -or
                $rectangle.Top -ne 0 -or
                ($rectangle.Right - $rectangle.Left) -ne $VisibleWidth -or
                ($rectangle.Bottom - $rectangle.Top) -ne $windowHeight
            ) {
                if ($firstApplication) {
                    Write-FullscreenRecord `
                        -Event 'window_update_failed' `
                        -ProcessId $candidateId `
                        -SessionId $sessionId
                }
                continue
            }
            if ($firstApplication) {
                $applied[$candidateId] = $true
                Write-FullscreenRecord `
                    -Event 'window_updated' `
                    -ProcessId $candidateId `
                    -SessionId $sessionId `
                    -Detail (
                        "visible=${VisibleWidth}x${VisibleHeight};" +
                        "window=${VisibleWidth}x${windowHeight};menu=removed"
                    )
            }
        } catch {
            if ($firstApplication) {
                Write-FullscreenRecord `
                    -Event 'window_update_failed' `
                    -ProcessId $candidateId `
                    -SessionId $sessionId
            }
        }
    }
    foreach ($knownProcessId in @($applied.Keys)) {
        if (-not $live.ContainsKey($knownProcessId)) {
            $applied.Remove($knownProcessId)
        }
    }
    Start-Sleep -Milliseconds $PollMilliseconds
}
