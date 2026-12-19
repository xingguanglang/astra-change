$ErrorActionPreference = 'Stop'
$compiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
if (-not (Test-Path -LiteralPath $compiler)) {
    $compiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework\v4.0.30319\csc.exe'
}
if (-not (Test-Path -LiteralPath $compiler)) {
    throw 'The .NET Framework C# compiler was not found.'
}

$sources = foreach ($folder in 'Domain', 'Services', 'Api', 'Tests') {
    Get-ChildItem -LiteralPath (Join-Path $PSScriptRoot $folder) -Filter '*.cs' -File |
        Select-Object -ExpandProperty FullName
}
$exe = Join-Path ([IO.Path]::GetTempPath()) ("astra-rewards-{0}.exe" -f [Guid]::NewGuid())
try {
    & $compiler /nologo /langversion:5 /codepage:65001 /warnaserror+ /target:exe "/out:$exe" @sources
    if ($LASTEXITCODE -ne 0) { throw "Build failed ($LASTEXITCODE)." }
    & $exe
    if ($LASTEXITCODE -ne 0) { throw "Reward tests failed ($LASTEXITCODE)." }
} finally {
    if (Test-Path -LiteralPath $exe) { Remove-Item -LiteralPath $exe -Force }
}
