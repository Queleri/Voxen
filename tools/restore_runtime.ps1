param([string]$Destination,[string]$Cache)
$ErrorActionPreference='Stop'
function Remove-VoxenRestoredCrt([string]$RuntimeRoot){
    $voxenRuntimeBoundary=[IO.Path]::GetFullPath($RuntimeRoot).TrimEnd('\')+'\'
    foreach($voxenCrt in Get-ChildItem -LiteralPath $RuntimeRoot -Filter *.dll -Recurse -File){
        if($voxenCrt.Name -notmatch '^(msvc[pr]\d+|vcruntime\d+|concrt\d+|vccorlib\d+|mfcm?\d+|vcomp\d+|vcamp\d+|atl\d+).*\.dll$|^(ucrtbase|api-ms-win-crt-.*)\.dll$'){continue}
        $voxenCrtPath=[IO.Path]::GetFullPath($voxenCrt.FullName)
        if(-not $voxenCrtPath.StartsWith($voxenRuntimeBoundary,[StringComparison]::OrdinalIgnoreCase)){throw 'CRT cleanup escaped the new runtime'}
        $voxenCheck=$voxenCrtPath
        while($voxenCheck -and $voxenCheck.StartsWith($voxenRuntimeBoundary,[StringComparison]::OrdinalIgnoreCase)){
            if((Get-Item -LiteralPath $voxenCheck -Force).Attributes -band [IO.FileAttributes]::ReparsePoint){throw 'CRT cleanup must not traverse links'}
            $voxenCheck=Split-Path -Parent $voxenCheck
        }
        Remove-Item -LiteralPath $voxenCrtPath
    }
}
$voxenRoot=Split-Path -Parent $PSScriptRoot
& (Join-Path $PSScriptRoot 'prepare_prerequisites.ps1') -CheckOnly
if(-not $Destination){$Destination=Join-Path $voxenRoot 'runtime'}
if(-not $Cache){$Cache=Join-Path $voxenRoot 'temp\public-downloads'}
$Destination=[IO.Path]::GetFullPath($Destination)
$Cache=[IO.Path]::GetFullPath($Cache)
$voxenBoundary=[IO.Path]::GetFullPath($voxenRoot).TrimEnd('\')+'\'
if(-not $Destination.StartsWith($voxenBoundary,[StringComparison]::OrdinalIgnoreCase) -or -not $Cache.StartsWith($voxenBoundary,[StringComparison]::OrdinalIgnoreCase)){throw 'Runtime/cache must stay inside this checkout'}
if(Test-Path -LiteralPath $Destination){throw 'Existing runtime is never overwritten'}
foreach($voxenCheckedPath in @($Destination,$Cache)){
    $voxenAncestor=$voxenCheckedPath
    while($voxenAncestor -and $voxenAncestor.StartsWith($voxenBoundary,[StringComparison]::OrdinalIgnoreCase)){
        if((Test-Path -LiteralPath $voxenAncestor) -and ((Get-Item -LiteralPath $voxenAncestor -Force).Attributes -band [IO.FileAttributes]::ReparsePoint)){
            throw 'Runtime/cache paths must not traverse junctions or symbolic links'
        }
        $voxenAncestor=Split-Path -Parent $voxenAncestor
    }
}
[IO.Directory]::CreateDirectory($Cache) | Out-Null
$voxenSources=Get-Content -LiteralPath (Join-Path $voxenRoot 'licenses\runtime-sources.json') -Raw | ConvertFrom-Json
function Get-VoxenPublicFile($item){
    $voxenFile=Join-Path $Cache $item.name
    if(-not (Test-Path -LiteralPath $voxenFile)){
        [Net.ServicePointManager]::SecurityProtocol=[Net.SecurityProtocolType]::Tls12
        $voxenClient=New-Object Net.WebClient
        try {$voxenClient.DownloadFile($item.url,$voxenFile)} finally {$voxenClient.Dispose()}
    }
    $voxenHash=[Security.Cryptography.SHA256]::Create()
    $voxenStream=[IO.File]::OpenRead($voxenFile)
    try {$voxenDigest=[BitConverter]::ToString($voxenHash.ComputeHash($voxenStream)).Replace('-','').ToLowerInvariant()}
    finally {$voxenStream.Dispose();$voxenHash.Dispose()}
    if($voxenDigest -ne $item.sha256){throw ('Public artifact checksum mismatch: '+$item.name)}
    return $voxenFile
}
$voxenPackage=Get-VoxenPublicFile $voxenSources.python
Add-Type -AssemblyName System.IO.Compression.FileSystem
$voxenStage=Join-Path $Cache ('python-'+[guid]::NewGuid().ToString('N'))
[IO.Directory]::CreateDirectory($voxenStage) | Out-Null
$voxenZip=[IO.Compression.ZipFile]::OpenRead($voxenPackage)
try {
    foreach($voxenEntry in $voxenZip.Entries){
        if(-not $voxenEntry.FullName.StartsWith('tools/') -or $voxenEntry.FullName.EndsWith('/')){continue}
        $voxenRelative=$voxenEntry.FullName.Substring(6)
        $voxenTarget=[IO.Path]::GetFullPath((Join-Path $voxenStage $voxenRelative))
        if(-not $voxenTarget.StartsWith($voxenStage+'\',[StringComparison]::OrdinalIgnoreCase)){throw 'Unsafe Python archive path'}
        [IO.Directory]::CreateDirectory((Split-Path -Parent $voxenTarget)) | Out-Null
        [IO.Compression.ZipFileExtensions]::ExtractToFile($voxenEntry,$voxenTarget,$false)
    }
} finally {$voxenZip.Dispose()}
[IO.Directory]::CreateDirectory($Destination) | Out-Null
$voxenPython=Join-Path $Destination 'python'
Move-Item -LiteralPath $voxenStage -Destination $voxenPython
$voxenMsi=Get-VoxenPublicFile $voxenSources.tcltk
$voxenLog=Join-Path $Cache 'tcltk-extraction.log'
$voxenArgs='/a "'+$voxenMsi+'" /qn TARGETDIR="'+$voxenPython+'" /l*v "'+$voxenLog+'"'
$voxenProcess=Start-Process -FilePath (Join-Path $env:WINDIR 'System32\msiexec.exe') -ArgumentList $voxenArgs -Wait -PassThru -WindowStyle Hidden
if($voxenProcess.ExitCode -ne 0){throw 'Official Tcl/Tk administrative extraction failed'}
$env:PIP_CONFIG_FILE='NUL'
$env:PIP_CACHE_DIR=Join-Path $Cache 'pip'
$env:TEMP=Join-Path $Cache 'scratch';$env:TMP=$env:TEMP
[IO.Directory]::CreateDirectory($env:TEMP) | Out-Null
& (Join-Path $voxenPython 'python.exe') -I -B -X utf8 (Join-Path $PSScriptRoot 'restore_runtime.py') --destination $Destination --cache $Cache
if($LASTEXITCODE -ne 0){throw 'Public runtime restoration failed; see output. Existing application data were not modified.'}
# Loaded Python CRT DLLs cannot be removed by that Python process on Windows.
# Only after it exits, trim the newly created local runtime, then make the alias.
Remove-VoxenRestoredCrt $Destination
& (Join-Path $PSScriptRoot 'prepare_prerequisites.ps1')
