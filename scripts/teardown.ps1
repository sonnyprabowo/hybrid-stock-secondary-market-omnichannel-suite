$ErrorActionPreference = "Stop"
& (Join-Path $PSScriptRoot 'lifecycle.ps1') 'destroy' @args
exit $LASTEXITCODE
