<#
.SYNOPSIS
RSの原本を週1回送る仕事(scripts/send-rs.py)を、このPCのタスクスケジューラに登録する。

.DESCRIPTION
このファイルのある clone のコードが、毎週、所有者の az login で動く。**このタスク専用に
clone し、開発に使わない。** main でないか、コミットしていない変更があれば、登録しない。
登録した後は、自動で pull も uv sync もしない。コードを新しくするときは、所有者が pull して
から、もう一度これを流す(同じ名前のタスクを置き換える)。

毎週月曜 12:30。サインインしている間だけ、普通の利用者の権限で動く。逃した回は、後で動く。
先に `az login` を済ませておく。消すときは Unregister-ScheduledTask -TaskName jgkg-send-rs。

.EXAMPLE
./scripts/register-rs-task.ps1 -Originals <原本の置き場のアカウント名> -WhatIf
#>
[CmdletBinding(SupportsShouldProcess)]
param(
    [Parameter(Mandatory)]
    [ValidatePattern('^[a-z0-9]{3,24}$')]
    [string]$Originals
)
$ErrorActionPreference = 'Stop'

$name = 'jgkg-send-rs'
$root = Split-Path $PSScriptRoot
$uv = (Get-Command uv -CommandType Application | Select-Object -First 1).Source

$loose = @(
    if ((git -C $root branch --show-current) -ne 'main') { '枝が main でない' }
    if (git -C $root status --porcelain) { 'コミットしていない変更がある' }
) -join '。'
if ($loose) {
    if (-not $WhatIfPreference) { throw "$loose。登録していない" }
    Write-Warning "$loose。このままでは登録できない"
}

$task = @{
    Action    = New-ScheduledTaskAction -Execute $uv -WorkingDirectory $root `
        -Argument "run --no-sync python scripts/send-rs.py --originals $Originals"
    Trigger   = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday -At '12:30'
    Principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" `
        -LogonType Interactive -RunLevel Limited
    Settings  = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries `
        -DontStopIfGoingOnBatteries -RunOnlyIfNetworkAvailable `
        -ExecutionTimeLimit (New-TimeSpan -Hours 1)
}

if ($PSCmdlet.ShouldProcess($root, 'uv sync --frozen --group collector')) {
    uv sync --frozen --group collector --directory $root
    if ($LASTEXITCODE) { throw 'uv sync に失敗した。タスクは登録していない' }
}
if ($PSCmdlet.ShouldProcess($name, 'Register-ScheduledTask')) {
    Register-ScheduledTask -TaskName $name -Force @task | Out-Null
    "登録した: $name(毎週月曜 12:30)"
}
