# 从本地归档原件渲染正文片段。页码从 PDF 首页起算，坐标单位为 210 dpi 下的像素。
$ErrorActionPreference = 'Stop'
$figures = Join-Path $PSScriptRoot '../图片'
$raw = Join-Path $PSScriptRoot '../../../../data/caac/2026-12-15/raw'
foreach ($case in @(
    @{ Name='08-02-D21'; Id='caac-gfxwj-20220523_213369'; Page=12; X=188; Y=864; W=1380; H=1136; Sha='fd9cf306d0722c91f69edb6da8c0eb85da50853eff833b8bb9dd29f705cce921' }
    @{ Name='08-03-D32'; Id='caac-gfxwj-20201218_205678'; Page=7; X=168; Y=424; W=1360; H=190; Sha='d78dfd23690545f3bb24ddac3d701db1b3bfd2c9a73303bc3fe25f09d113929d' }
)) {
    $pdf = Join-Path $raw ($case.Id + '/001.pdf')
    if ((Get-FileHash -LiteralPath $pdf -Algorithm SHA256).Hash -ne $case.Sha) { throw 'Unexpected PDF version' }
    $target = Join-Path $figures $case.Name
    pdftoppm -f $case.Page -l $case.Page -r 210 -x $case.X -y $case.Y -W $case.W -H $case.H -singlefile -png $pdf $target
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath "$target.png")) { throw 'PDF rendering failed' }
}
