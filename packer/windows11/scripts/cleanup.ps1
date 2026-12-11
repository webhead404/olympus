# Shrink the box before export.
$ErrorActionPreference = 'Continue'
Write-Output 'Component store cleanup'
Dism.exe /Online /Cleanup-Image /StartComponentCleanup /ResetBase /Quiet
Write-Output 'Temp files'
Remove-Item -Recurse -Force "$env:TEMP\*", 'C:\Windows\Temp\*' -ErrorAction SilentlyContinue
Write-Output 'Optimize and zero free space'
Optimize-Volume -DriveLetter C -Defrag -ErrorAction SilentlyContinue
$path = 'C:\zero.tmp'
$volume = Get-Volume -DriveLetter C
$buffer = New-Object byte[] (64MB)
$stream = [IO.File]::OpenWrite($path)
try {
  $left = $volume.SizeRemaining - 512MB
  while ($left -gt 0) { $stream.Write($buffer, 0, $buffer.Length); $left -= $buffer.Length }
} catch { } finally { $stream.Close(); Remove-Item $path -Force -ErrorAction SilentlyContinue }
