# Windows PowerShell 5.1, local Windows OCR. One absolute PNG path per input line.
$ErrorActionPreference='Stop'
[Console]::InputEncoding=New-Object System.Text.UTF8Encoding($false)
[Console]::OutputEncoding=New-Object System.Text.UTF8Encoding($false)
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null=[Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]
$null=[Windows.Storage.StorageFile,Windows.Storage,ContentType=WindowsRuntime]
$null=[Windows.Storage.Streams.IRandomAccessStreamWithContentType,Windows.Storage.Streams,ContentType=WindowsRuntime]
$null=[Windows.Graphics.Imaging.BitmapDecoder,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
$null=[Windows.Graphics.Imaging.SoftwareBitmap,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
$null=[Windows.Media.Ocr.OcrResult,Windows.Foundation,ContentType=WindowsRuntime]
$method=[System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.IsGenericMethod -and $_.GetParameters().Count -eq 1 -and $_.GetGenericArguments().Count -eq 1 } | Select-Object -First 1
function Wait-CaacOperation($Action,$Type) {
    $task=$method.MakeGenericMethod($Type).Invoke($null,@($Action))
    $task.GetAwaiter().GetResult()
}
$engine=[Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
if ($null -eq $engine) {throw 'No local OCR language installed'}
while ($null -ne ($fileName=[Console]::ReadLine())) {
    $stream=$null
    $bitmap=$null
    try {
        $file=Wait-CaacOperation ([Windows.Storage.StorageFile]::GetFileFromPathAsync($fileName)) ([Windows.Storage.StorageFile])
        $stream=Wait-CaacOperation ($file.OpenReadAsync()) ([Windows.Storage.Streams.IRandomAccessStreamWithContentType])
        $decoder=Wait-CaacOperation ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
        $bitmap=Wait-CaacOperation ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
        $result=Wait-CaacOperation ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
        $lines=@(foreach($line in $result.Lines){
            $pos=$line.Words[0].BoundingRect
            @{ x=$pos.X; y=$pos.Y; text=$line.Text }
        })
        $obj=@{ lines=$lines; language=$engine.RecognizerLanguage.LanguageTag }
        [Console]::WriteLine((ConvertTo-Json -InputObject $obj -Depth 5 -Compress))
    } catch {
        [Console]::WriteLine((ConvertTo-Json -InputObject @{error=$_.Exception.Message} -Compress))
    } finally {
        if ($null -ne $bitmap) {$bitmap.Dispose()}
        if ($null -ne $stream) {$stream.Dispose()}
    }
}
