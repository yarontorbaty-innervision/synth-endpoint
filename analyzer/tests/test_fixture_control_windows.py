from pathlib import Path

SCRIPTS = Path(__file__).parents[2] / "scripts"


def test_windows_control_installer_security_contract() -> None:
    source = (SCRIPTS / "windows-fixture-control-install.ps1").read_text(encoding="utf-8")

    assert "Get-FileHash -LiteralPath $resolvedArchive -Algorithm SHA512" in source
    assert "Arguments = 'hash-password --algorithm argon2id'" in source
    assert "RedirectStandardInput = $true" in source
    assert "Encoding]::ASCII.GetBytes($Plaintext" in source
    assert "StandardInput.BaseStream.Write" in source
    assert "bind_host = '127.0.0.1'" in source
    assert "desktop_recordings_root =" in source
    assert "[int]$MinDisplayWidth = 1600" in source
    assert "[int]$MinDisplayHeight = 900" in source
    assert "min_display_width = $MinDisplayWidth" in source
    assert "min_display_height = $MinDisplayHeight" in source
    assert "reverse_proxy 127.0.0.1:$controlPort" in source
    assert "basic_auth argon2id" in source
    assert "New-StrongPassword" in source
    assert "Set-RestrictedAcl" in source
    assert "LocalPort $port" in source
    assert "analyzer.fixtures.control" in source
    assert "Get-NetTCPConnection -State Listen -LocalPort $controlPort" in source
    assert "$controlProcesses = @(Get-CimInstance Win32_Process" in source
    assert "Stop-Process -Id $controlProcess.ProcessId -Force" in source
    assert 'Uri "http://127.0.0.1:$controlPort/healthz"' in source
    assert "@($PythonExecutable, $ConfigPath)" in (
        SCRIPTS / "windows-fixture-control-run.ps1"
    ).read_text(encoding="utf-8")
    launcher = (SCRIPTS / "windows-fixture-control-run.ps1").read_text(encoding="utf-8")
    assert "while ($true)" in launcher
    assert "2>> $errorLog" in launcher
    deploy = (SCRIPTS / "windows-fixture-control-deploy.ps1").read_text(encoding="utf-8")
    assert "Assert-SafeArchive" in deploy
    assert "Get-FileHash -LiteralPath $overlay -Algorithm SHA256" in deploy
    assert "Get-FileHash -LiteralPath $caddy -Algorithm SHA512" in deploy
    assert "Parser]::ParseFile" in deploy
    hot_deploy = (
        SCRIPTS / "windows-deploy-fixture-recording-control.ps1"
    ).read_text(encoding="utf-8")
    assert "[string]$RunnerSha256" in hot_deploy
    assert 'Join-Path $SourceRoot "runner.py"' in hot_deploy
    assert 'throw "Staged runner.py SHA256 mismatch"' in hot_deploy
    assert "Get-ScheduledTask -TaskName $ControlTaskName" in hot_deploy
    assert "$controlPrincipal = New-ScheduledTaskPrincipal" in hot_deploy
    assert "-Principal $controlPrincipal" in hot_deploy
    assert "control_task_logon" in hot_deploy


def test_windows_installer_does_not_accept_password_or_command_parameters() -> None:
    first_block = (
        SCRIPTS / "windows-fixture-control-install.ps1"
    ).read_text(encoding="utf-8").split("$ErrorActionPreference", maxsplit=1)[0]

    assert "Password" not in first_block
    assert "Command" not in first_block
