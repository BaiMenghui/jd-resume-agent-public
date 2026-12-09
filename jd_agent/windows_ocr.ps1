$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName System.Runtime.WindowsRuntime

$fileType = [Windows.Storage.StorageFile, Windows.Storage, ContentType = WindowsRuntime]
$streamType = [Windows.Storage.Streams.IRandomAccessStreamWithContentType, Windows.Storage.Streams, ContentType = WindowsRuntime]
$decoderType = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType = WindowsRuntime]
$bitmapType = [Windows.Graphics.Imaging.SoftwareBitmap, Windows.Graphics.Imaging, ContentType = WindowsRuntime]
$engineType = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime]
$resultType = [Windows.Media.Ocr.OcrResult, Windows.Foundation, ContentType = WindowsRuntime]

$asTask = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.IsGenericMethodDefinition -and $_.GetParameters().Count -eq 1 `
        -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
} | Select-Object -First 1
function Resolve-OcrOperation($operation, [Type]$resultClass) {
    $task = $asTask.MakeGenericMethod($resultClass).Invoke($null, @($operation))
    $task.GetAwaiter().GetResult()
}

$installedChinese = $engineType::AvailableRecognizerLanguages | Where-Object { $_.LanguageTag -like 'zh-Hans*' } | Select-Object -First 1
$engine = if ($installedChinese) { $engineType::TryCreateFromLanguage($installedChinese) } else { $engineType::TryCreateFromUserProfileLanguages() }
if (-not $engine) { throw 'Windows OCR language pack is unavailable.' }

$source = Resolve-OcrOperation ($fileType::GetFileFromPathAsync($env:JDA_RESUME_IMAGE_PATH)) $fileType
$stream = Resolve-OcrOperation ($source.OpenReadAsync()) $streamType
try {
    $decoder = Resolve-OcrOperation ($decoderType::CreateAsync($stream)) $decoderType
    $bitmap = Resolve-OcrOperation ($decoder.GetSoftwareBitmapAsync()) $bitmapType
    try {
        $result = Resolve-OcrOperation ($engine.RecognizeAsync($bitmap)) $resultType
        [Console]::Write(($result.Lines | ForEach-Object { $_.Text }) -join "`n")
    } finally { $bitmap.Dispose() }
} finally { $stream.Dispose() }
