param([string]$Path,[string]$Arguments='')
$ErrorActionPreference='Stop'
$voxenRoot=Split-Path -Parent $PSScriptRoot
if(-not (Test-Path -LiteralPath (Join-Path $voxenRoot 'Voxen.exe'))){throw 'Voxen.exe is missing'}
if(-not ('VoxenShellProperties' -as [type])){
Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
[StructLayout(LayoutKind.Sequential)]
public struct VoxenPropertyKey { public Guid Format; public uint Id; }
[StructLayout(LayoutKind.Explicit, Size=24)]
public struct VoxenPropVariant {
    [FieldOffset(0)] public ushort Type;
    [FieldOffset(8)] public IntPtr Value;
}
[ComImport,Guid("886d8eeb-8cf2-4446-8d02-cdba1dbdcf99"),InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
public interface IVoxenPropertyStore {
    [PreserveSig] int GetCount(out uint count);
    [PreserveSig] int GetAt(uint index,out VoxenPropertyKey key);
    [PreserveSig] int GetValue(ref VoxenPropertyKey key,out VoxenPropVariant value);
    [PreserveSig] int SetValue(ref VoxenPropertyKey key,ref VoxenPropVariant value);
    [PreserveSig] int Commit();
}
public static class VoxenShellProperties {
    [DllImport("shell32.dll",CharSet=CharSet.Unicode,PreserveSig=true)]
    static extern int SHGetPropertyStoreFromParsingName(string path,IntPtr binding,uint flags,ref Guid iid,out IVoxenPropertyStore store);
    public static string AppId(string path,bool write) {
        Guid iid=typeof(IVoxenPropertyStore).GUID; IVoxenPropertyStore store;
        Marshal.ThrowExceptionForHR(SHGetPropertyStoreFromParsingName(path,IntPtr.Zero,write?2u:0u,ref iid,out store));
        var key=new VoxenPropertyKey {Format=new Guid("9f4c2855-9f79-4b39-a8d0-e1d42de1d5f3"),Id=5};
        try {
            if(write) {
                var value=new VoxenPropVariant {Type=31,Value=Marshal.StringToCoTaskMemUni("Voxen.Desktop")};
                try {Marshal.ThrowExceptionForHR(store.SetValue(ref key,ref value));Marshal.ThrowExceptionForHR(store.Commit());}
                finally {Marshal.FreeCoTaskMem(value.Value);}
                return "Voxen.Desktop";
            }
            VoxenPropVariant current; Marshal.ThrowExceptionForHR(store.GetValue(ref key,out current));
            try {return current.Type==31?Marshal.PtrToStringUni(current.Value):"";}
            finally {if(current.Value!=IntPtr.Zero)Marshal.FreeCoTaskMem(current.Value);}
        } finally {Marshal.ReleaseComObject(store);}
    }
}
'@
}
$voxenTargets=if($Path){@([IO.Path]::GetFullPath($Path))}else{
    @((Join-Path ([Environment]::GetFolderPath('Desktop')) 'Voxen.lnk'),
      (Join-Path ([Environment]::GetFolderPath('Programs')) 'Voxen.lnk'))
}
$voxenShell=New-Object -ComObject WScript.Shell
foreach($voxenTarget in $voxenTargets){
    if(Test-Path -LiteralPath $voxenTarget){
        $voxenBackup=Join-Path $voxenRoot ('temp\shortcuts\'+[guid]::NewGuid().ToString()+'.lnk')
        New-Item -ItemType Directory -Path (Split-Path -Parent $voxenBackup) -Force | Out-Null
        Copy-Item -LiteralPath $voxenTarget -Destination $voxenBackup
    }
    $voxenLink=$voxenShell.CreateShortcut($voxenTarget)
    $voxenLink.TargetPath=Join-Path $voxenRoot 'Voxen.exe'
    $voxenLink.Arguments=$Arguments
    $voxenLink.WorkingDirectory=$voxenRoot
    $voxenLink.IconLocation=(Join-Path $voxenRoot 'voxen.ico')+',0'
    $voxenLink.Description='Voxen'
    $voxenLink.Save()
    [void][VoxenShellProperties]::AppId($voxenTarget,$true)
    if([VoxenShellProperties]::AppId($voxenTarget,$false) -ne 'Voxen.Desktop'){throw 'Shortcut AppUserModelID mismatch'}
    Write-Output $voxenTarget
}
