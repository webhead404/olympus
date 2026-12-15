# Packer on Windows builds its answer-file CD with xorriso and passes Windows paths.
# Run WSL's xorriso on the same files, with the paths converted.
$converted = foreach ($arg in $args) {
    if ($arg -match '^([A-Za-z]):[\\/](.*)$') {
        '/mnt/{0}/{1}' -f $Matches[1].ToLower(), ($Matches[2] -replace '\\', '/')
    } else {
        $arg
    }
}
& wsl.exe -d $env:OLYMPUS_WSL_DISTRO -- xorriso @converted
exit $LASTEXITCODE
