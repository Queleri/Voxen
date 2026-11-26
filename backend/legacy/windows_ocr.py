"""Read text from screenshots with the OCR engine built into Windows."""
import base64
import os
import subprocess
from pathlib import Path


SCRIPT=r'''$ErrorActionPreference='Stop'
[Console]::OutputEncoding=[Text.UTF8Encoding]::new()
Add-Type -AssemblyName System.Runtime.WindowsRuntime
[void][Windows.Storage.StorageFile,Windows.Storage,ContentType=WindowsRuntime]
[void][Windows.Graphics.Imaging.BitmapDecoder,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
[void][Windows.Media.Ocr.OcrEngine,Windows.Media.Ocr,ContentType=WindowsRuntime]
[void][Windows.Globalization.Language,Windows.Globalization,ContentType=WindowsRuntime]
$asTask=([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.IsGenericMethod -and $_.GetParameters().Count -eq 1
})[0]
function Await($operation,[Type]$type){
    $task=$asTask.MakeGenericMethod($type).Invoke($null,@($operation)); $task.Wait(); $task.Result
}
$file=Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($env:SOBESEDNIK_OCR_PATH)) ([Windows.Storage.StorageFile])
$stream=Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
$decoder=Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
$bitmap=Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
$engine=[Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage([Windows.Globalization.Language]::new('ru-RU'))
if($null -eq $engine){$engine=[Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()}
if($null -eq $engine){throw 'Windows OCR language component is not installed.'}
$result=Await ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
$result.Text'''


def extract(path):
    path=str(Path(path).resolve())
    env=os.environ.copy(); env['SOBESEDNIK_OCR_PATH']=path
    encoded=base64.b64encode(SCRIPT.encode('utf-16le')).decode('ascii')
    flags=getattr(subprocess,'CREATE_NO_WINDOW',0)
    result=subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-EncodedCommand',encoded],
                          capture_output=True,timeout=45,env=env,creationflags=flags)
    text=result.stdout.decode('utf-8','replace').strip().lstrip('\ufeff')
    if result.returncode:
        error=result.stderr.decode('utf-8','replace').strip()
        raise RuntimeError(error.splitlines()[0] if error else 'Windows OCR завершился с ошибкой.')
    if not text:raise RuntimeError('На выбранной области не удалось распознать текст.')
    return ' '.join(text.split())
