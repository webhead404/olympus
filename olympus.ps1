# Olympus CLI (Windows). Needs only Python 3.9+; no packages to install.
$py = $null
foreach ($c in 'python', 'python3', 'py') {
  $cmd = Get-Command $c -ErrorAction SilentlyContinue | Select-Object -First 1
  if ($cmd) {
    & $cmd.Source -c 'import sys; sys.exit(sys.version_info < (3, 9))' 2>$null
    if ($LASTEXITCODE -eq 0) { $py = $cmd.Source; break }
  }
}
if (-not $py) { Write-Error 'Python 3.9+ is required (winget install Python.Python.3.12)'; exit 1 }
$env:PYTHONPATH = (Join-Path $PSScriptRoot 'cli') + [IO.Path]::PathSeparator + $env:PYTHONPATH
& $py -m olympus @args
exit $LASTEXITCODE
