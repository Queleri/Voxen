param([switch]$CheckOnly)
$ErrorActionPreference='Stop'
$voxenRoot=Split-Path -Parent $PSScriptRoot
if(-not ('VoxenPrerequisites' -as [type])){
    # Compile only the prerequisite helper, not the GUI/deployment entry point.
    # Default BCL references work in both Windows PowerShell and PowerShell 7.
    $voxenLauncherSource=Get-Content -LiteralPath (Join-Path $PSScriptRoot 'VoxenLauncher.cs') -Raw
    $voxenHelperStart=$voxenLauncherSource.IndexOf('public static class VoxenPrerequisites')
    $voxenHelperEnd=$voxenLauncherSource.IndexOf('static class VoxenLauncher')
    if($voxenHelperStart -lt 0 -or $voxenHelperEnd -le $voxenHelperStart){throw 'Unknown launcher prerequisite helper layout'}
    $voxenHelperSource='using System; using System.Diagnostics; using System.IO; using System.Security.Cryptography;'+[Environment]::NewLine+$voxenLauncherSource.Substring($voxenHelperStart,$voxenHelperEnd-$voxenHelperStart)
    Add-Type -TypeDefinition $voxenHelperSource
}
$voxenMissing=[VoxenPrerequisites]::Missing([Environment]::SystemDirectory)
if($voxenMissing){throw ('Install Microsoft Visual C++ Redistributable x64 14.51.36247 or newer: '+[VoxenPrerequisites]::MicrosoftUrl+' ; missing/outdated: '+$voxenMissing)}
if(-not $CheckOnly){[VoxenPrerequisites]::PrepareNumpy($voxenRoot,[Environment]::SystemDirectory)}
Write-Output 'System Microsoft Runtime verified; no system installation or modification performed.'
