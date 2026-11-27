param(
    [Parameter(Mandatory=$true)][string]$Python,
    [Parameter(ValueFromRemainingArguments=$true)][string[]]$DeploymentArguments
)
$ErrorActionPreference='Stop'
if(-not (Test-Path -LiteralPath $Python -PathType Leaf)){throw 'Specify an existing local Python executable.'}
& $Python -I -B -X utf8 (Join-Path $PSScriptRoot 'deploy.py') @DeploymentArguments
exit $LASTEXITCODE
