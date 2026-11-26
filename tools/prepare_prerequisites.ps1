param([switch]$CheckOnly)
$ErrorActionPreference='Stop'
$voxenRoot=Split-Path -Parent $PSScriptRoot
if(-not ('VoxenPrerequisites' -as [type])){
    Add-Type -Path (Join-Path $PSScriptRoot 'VoxenLauncher.cs') -ReferencedAssemblies System.Windows.Forms,System.Security
}
$voxenMissing=[VoxenPrerequisites]::Missing([Environment]::SystemDirectory)
if($voxenMissing){throw ('Install Microsoft Visual C++ Redistributable x64 14.51.36247 or newer: '+[VoxenPrerequisites]::MicrosoftUrl+' ; missing/outdated: '+$voxenMissing)}
if(-not $CheckOnly){[VoxenPrerequisites]::PrepareNumpy($voxenRoot,[Environment]::SystemDirectory)}
Write-Output 'System Microsoft Runtime verified; no system installation or modification performed.'
