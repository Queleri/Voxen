param([string]$OutputPath,[string]$FrontendOutputPath,[switch]$SkipFrontend)
$ErrorActionPreference='Stop'
$voxenRoot=Split-Path -Parent $PSScriptRoot
& "$voxenRoot\runtime\python\python.exe" -I -B -X utf8 "$voxenRoot\tools\check_licenses.py"
if($LASTEXITCODE -ne 0){throw 'Mandatory license validation failed'}
if(-not $OutputPath){$OutputPath=Join-Path $voxenRoot 'Voxen.exe'}
$OutputPath=[IO.Path]::GetFullPath($OutputPath)
$voxenVersion=(Get-Content -LiteralPath (Join-Path $voxenRoot 'VERSION') -Raw).Trim()
if($voxenVersion -notmatch '^\d+\.\d+\.\d+$'){throw 'VERSION must use major.minor.patch'}
$voxenPackage=Get-Content -LiteralPath (Join-Path $voxenRoot 'frontend\package.json') -Raw | ConvertFrom-Json
if($voxenPackage.version -ne $voxenVersion){throw 'frontend/package.json version must match VERSION'}
$oldPath=$env:PATH
try {
    $env:PATH=(Join-Path $voxenRoot 'runtime\node')+';'+$oldPath
    if(-not $SkipFrontend){
        Push-Location (Join-Path $voxenRoot 'frontend')
        try {
            & "$voxenRoot\runtime\node\node.exe" node_modules/typescript/bin/tsc --noEmit
            if($LASTEXITCODE -ne 0){throw 'TypeScript check failed'}
            if($FrontendOutputPath){
                & "$voxenRoot\runtime\node\node.exe" node_modules/vite/bin/vite.js build --outDir $FrontendOutputPath
            }else{
                & "$voxenRoot\runtime\node\node.exe" node_modules/vite/bin/vite.js build
            }
            if($LASTEXITCODE -ne 0){throw 'Frontend build failed'}
        } finally {Pop-Location}
    }
    $voxenBuild=Join-Path $voxenRoot 'temp\build'
    New-Item -ItemType Directory -Path $voxenBuild -Force | Out-Null
    $voxenInfo=Join-Path $voxenBuild 'AssemblyInfo.cs'
    @"
using System.Reflection;
[assembly: AssemblyTitle("Voxen")]
[assembly: AssemblyProduct("Voxen")]
[assembly: AssemblyVersion("$voxenVersion.0")]
[assembly: AssemblyFileVersion("$voxenVersion.0")]
[assembly: AssemblyInformationalVersion("$voxenVersion")]
"@ | Set-Content -LiteralPath $voxenInfo -Encoding utf8
    $compiler=Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
    & $compiler /nologo /target:winexe /platform:x64 "/out:$OutputPath" "/win32icon:$voxenRoot\voxen.ico" /reference:System.Windows.Forms.dll "$voxenRoot\tools\VoxenLauncher.cs" $voxenInfo
    if($LASTEXITCODE -ne 0){throw 'Launcher build failed'}
    Write-Output "Built Voxen $voxenVersion : $OutputPath"
} finally {$env:PATH=$oldPath}
