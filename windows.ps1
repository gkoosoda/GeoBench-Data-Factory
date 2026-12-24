param([string]$FilePath,[string]$LanguageTag)
$ErrorActionPreference='Stop'
[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$method=([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {$_.Name -eq 'AsTask' -and $_.IsGenericMethod -and $_.GetParameters().Count -eq 1})[0]
function Wait-WindowsResult($Operation,$ResultType) {
    $method.MakeGenericMethod($ResultType).Invoke($null,@($Operation)).GetAwaiter().GetResult()
}
$engineType=[Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]
$lang=[Windows.Globalization.Language,Windows.Foundation,ContentType=WindowsRuntime]::new($LanguageTag)
$engine=$engineType::TryCreateFromLanguage($lang)
if (!$engine) {throw "OCR language unavailable: $LanguageTag"}
$storage=[Windows.Storage.StorageFile,Windows.Storage,ContentType=WindowsRuntime]
$file=Wait-WindowsResult ($storage::GetFileFromPathAsync($FilePath)) $storage
$stream=Wait-WindowsResult ($file.OpenReadAsync()) ([Windows.Storage.Streams.IRandomAccessStreamWithContentType,Windows.Storage.Streams,ContentType=WindowsRuntime])
$decoder=[Windows.Graphics.Imaging.BitmapDecoder,Windows.Foundation,ContentType=WindowsRuntime]
$bitmap=Wait-WindowsResult ($decoder::CreateAsync($stream)) $decoder
$image=Wait-WindowsResult ($bitmap.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap,Windows.Foundation,ContentType=WindowsRuntime])
$result=Wait-WindowsResult ($engine.RecognizeAsync($image)) ([Windows.Media.Ocr.OcrResult,Windows.Foundation,ContentType=WindowsRuntime])
foreach ($line in $result.Lines) {
    $boxes=foreach ($word in $line.Words) {
        $r=$word.BoundingRect
        ,@($r.X,$r.Y,($r.X+$r.Width),($r.Y+$r.Height))
    }
    @{text=$line.Text;boxes=@($boxes)} | ConvertTo-Json -Compress -Depth 5
}

