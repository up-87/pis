[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidateSet('wall', 'matrix')]
    [string]$Target,

    [Parameter(Mandatory = $true)]
    [ValidateSet('Deploy', 'Rollback', 'ListBackups', 'Package', 'Test')]
    [string]$Action,

    [string]$BackupId,

    [string]$OutputPath
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$script:RepositoryRoot = Split-Path -Parent $PSScriptRoot
$script:FileListPath = Join-Path $PSScriptRoot 'file-lists.json'
$script:HelperPath = Join-Path $PSScriptRoot 'pi_deploy.py'
$script:Hosts = @{
    wall = 'pi@wall-display'
    matrix = 'pi@matrix-display'
}
$script:ExpectedRemoteRoots = @{
    wall = '/home/pi/scripts/led'
    matrix = '/home/pi/scripts'
}
function Get-Sha256Hex {
    param([byte[]]$Bytes)

    $sha = [System.Security.Cryptography.SHA256]::Create()
    try {
        return ([BitConverter]::ToString($sha.ComputeHash($Bytes))).Replace('-', '').ToLowerInvariant()
    }
    finally {
        $sha.Dispose()
    }
}

function Convert-GlobToRegex {
    param([string]$Pattern)

    $builder = [System.Text.StringBuilder]::new()
    for ($index = 0; $index -lt $Pattern.Length; $index++) {
        $character = $Pattern[$index]
        if ($character -eq '*') {
            if ($index + 1 -lt $Pattern.Length -and $Pattern[$index + 1] -eq '*') {
                [void]$builder.Append('.*')
                $index++
            }
            else {
                [void]$builder.Append('[^/]*')
            }
        }
        elseif ($character -eq '?') {
            [void]$builder.Append('[^/]')
        }
        elseif ($character -eq '[') {
            $close = $Pattern.IndexOf(']', $index + 1)
            if ($close -gt $index + 1) {
                $characterClass = $Pattern.Substring($index + 1, $close - $index - 1)
                if ($characterClass.StartsWith('!')) {
                    $characterClass = '^' + $characterClass.Substring(1)
                }
                [void]$builder.Append('[' + $characterClass + ']')
                $index = $close
            }
            else {
                [void]$builder.Append('\[')
            }
        }
        else {
            [void]$builder.Append([regex]::Escape([string]$character))
        }
    }
    return '^' + $builder.ToString() + '$'
}

function Test-ExcludedPath {
    param(
        [string]$RelativePath,
        [string[]]$Patterns
    )

    $candidate = $RelativePath.ToLowerInvariant()
    foreach ($pattern in $Patterns) {
        $normalized = ([string]$pattern).Replace('\', '/').ToLowerInvariant()
        $regex = Convert-GlobToRegex -Pattern $normalized
        if ($candidate -match $regex) {
            return $true
        }
        if ($normalized.StartsWith('**/')) {
            $rootPattern = $normalized.Substring(3)
            $rootRegex = Convert-GlobToRegex -Pattern $rootPattern
            if ($candidate -match $rootRegex) {
                return $true
            }
        }
    }
    return $false
}

function Get-TargetConfiguration {
    if (-not (Test-Path -LiteralPath $script:FileListPath -PathType Leaf)) {
        throw "Deployment allowlist not found: $script:FileListPath"
    }

    $rawBytes = [System.IO.File]::ReadAllBytes($script:FileListPath)
    $jsonText = [System.Text.Encoding]::UTF8.GetString($rawBytes)
    $configuration = ConvertFrom-Json -InputObject $jsonText
    if ($configuration.version -ne 1 -or -not $configuration.targets.$Target) {
        throw 'Deployment allowlist version or target is invalid.'
    }

    $targetConfiguration = $configuration.targets.$Target
    if ($targetConfiguration.remoteRoot -cne $script:ExpectedRemoteRoots[$Target]) {
        throw "Unexpected remote application root for target '$Target'."
    }
    if (-not $targetConfiguration.files -or $targetConfiguration.files.Count -eq 0) {
        throw "Target '$Target' has no allowlisted files."
    }

    return [PSCustomObject]@{
        Configuration = $configuration
        RawBytes = $rawBytes
        Target = $targetConfiguration
    }
}

function Get-ValidatedSourceFile {
    param(
        [string]$SourceRoot,
        [string]$RelativePath,
        [string[]]$ExcludedPatterns
    )

    if ([string]::IsNullOrWhiteSpace($RelativePath) -or $RelativePath.Contains('\') -or
        [System.IO.Path]::IsPathRooted($RelativePath) -or $RelativePath.Contains(':')) {
        throw "Unsafe allowlist path: '$RelativePath'."
    }
    $segments = $RelativePath.Split('/')
    if ($segments -contains '.' -or $segments -contains '..' -or $segments -contains '') {
        throw "Unsafe allowlist path: '$RelativePath'."
    }
    if (Test-ExcludedPath -RelativePath $RelativePath -Patterns $ExcludedPatterns) {
        throw "Excluded path appears in the allowlist: '$RelativePath'."
    }

    $fullRoot = [System.IO.Path]::GetFullPath($SourceRoot).TrimEnd([System.IO.Path]::DirectorySeparatorChar)
    $joinedPath = Join-Path $fullRoot ($RelativePath.Replace('/', [System.IO.Path]::DirectorySeparatorChar))
    $fullPath = [System.IO.Path]::GetFullPath($joinedPath)
    $rootPrefix = $fullRoot + [System.IO.Path]::DirectorySeparatorChar
    if (-not $fullPath.StartsWith($rootPrefix, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "Allowlist path escapes its source root: '$RelativePath'."
    }

    $item = Get-Item -LiteralPath $fullPath -Force -ErrorAction Stop
    if ($item.PSIsContainer -or ($item.Attributes -band [System.IO.FileAttributes]::ReparsePoint)) {
        throw "Allowlisted path is not a regular file: '$RelativePath'."
    }

    $parent = Split-Path -Parent $fullPath
    while ($parent.StartsWith($rootPrefix, [System.StringComparison]::OrdinalIgnoreCase)) {
        $parentItem = Get-Item -LiteralPath $parent -Force -ErrorAction Stop
        if ($parentItem.Attributes -band [System.IO.FileAttributes]::ReparsePoint) {
            throw "Source path contains a reparse point: '$RelativePath'."
        }
        $parent = Split-Path -Parent $parent
    }
    return $item
}

function Add-ZipBytes {
    param(
        [System.IO.Compression.ZipArchive]$Archive,
        [string]$EntryName,
        [byte[]]$Bytes
    )

    $entry = $Archive.CreateEntry($EntryName, [System.IO.Compression.CompressionLevel]::Optimal)
    $stream = $entry.Open()
    try {
        $stream.Write($Bytes, 0, $Bytes.Length)
    }
    finally {
        $stream.Dispose()
    }
}

function Add-ZipFile {
    param(
        [System.IO.Compression.ZipArchive]$Archive,
        [string]$EntryName,
        [string]$SourcePath
    )

    $entry = $Archive.CreateEntry($EntryName, [System.IO.Compression.CompressionLevel]::Optimal)
    $inputStream = [System.IO.File]::OpenRead($SourcePath)
    $outputStream = $entry.Open()
    try {
        $inputStream.CopyTo($outputStream)
    }
    finally {
        $outputStream.Dispose()
        $inputStream.Dispose()
    }
}

function New-DeploymentPackage {
    param(
        [string]$Destination,
        [PSCustomObject]$TargetConfiguration
    )

    Add-Type -AssemblyName System.IO.Compression
    $sourceRoot = Join-Path $script:RepositoryRoot $TargetConfiguration.Target.sourceRoot
    $sourceRoot = (Resolve-Path -LiteralPath $sourceRoot -ErrorAction Stop).Path
    $records = [System.Collections.Generic.List[object]]::new()
    $paths = [System.Collections.Generic.HashSet[string]]::new([System.StringComparer]::Ordinal)
    [long]$totalBytes = 0

    foreach ($relativePath in $TargetConfiguration.Target.files) {
        if (-not $paths.Add([string]$relativePath)) {
            throw "Duplicate file in allowlist: '$relativePath'."
        }
        $sourceFile = Get-ValidatedSourceFile -SourceRoot $sourceRoot -RelativePath $relativePath -ExcludedPatterns $TargetConfiguration.Configuration.exclude
        $fileBytes = [System.IO.File]::ReadAllBytes($sourceFile.FullName)
        if ([System.Text.Encoding]::ASCII.GetString($fileBytes) -match 'AIza[0-9A-Za-z_-]{20,}') {
            throw "Potential embedded YouTube API key in allowlisted file '$relativePath'; remove it before packaging."
        }
        $totalBytes += $fileBytes.Length
        if ($totalBytes -gt 250MB) {
            throw 'Package exceeds the maximum uncompressed size of 250 MiB.'
        }
        $records.Add([PSCustomObject]@{
            path = [string]$relativePath
            sha256 = Get-Sha256Hex -Bytes $fileBytes
        })
    }

    $manifest = [ordered]@{
        version = 1
        target = $Target
        fileListSha256 = Get-Sha256Hex -Bytes $TargetConfiguration.RawBytes
        files = @($records)
    }
    $manifestBytes = [System.Text.UTF8Encoding]::new($false).GetBytes(($manifest | ConvertTo-Json -Depth 8 -Compress))

    $fileStream = [System.IO.File]::Open(
        $Destination,
        [System.IO.FileMode]::CreateNew,
        [System.IO.FileAccess]::ReadWrite,
        [System.IO.FileShare]::None
    )
    $archive = $null
    try {
        $archive = [System.IO.Compression.ZipArchive]::new(
            $fileStream,
            [System.IO.Compression.ZipArchiveMode]::Create,
            $false
        )
        Add-ZipBytes -Archive $archive -EntryName 'manifest.json' -Bytes $manifestBytes
        Add-ZipBytes -Archive $archive -EntryName 'deployment/file-lists.json' -Bytes $TargetConfiguration.RawBytes

        foreach ($record in $records) {
            $sourceFile = Get-ValidatedSourceFile -SourceRoot $sourceRoot -RelativePath $record.Path -ExcludedPatterns $TargetConfiguration.Configuration.exclude
            Add-ZipFile -Archive $archive -EntryName $record.Path -SourcePath $sourceFile.FullName
        }
    }
    catch {
        if ($archive) {
            $archive.Dispose()
        }
        else {
            $fileStream.Dispose()
        }
        Remove-Item -LiteralPath $Destination -Force -ErrorAction SilentlyContinue
        throw
    }
    finally {
        if ($archive) {
            $archive.Dispose()
        }
    }

    return Get-Item -LiteralPath $Destination
}

function New-TestPackage {
    param(
        [string]$Destination,
        [PSCustomObject]$TargetConfiguration
    )

    Add-Type -AssemblyName System.IO.Compression
    $fileStream = [System.IO.File]::Open(
        $Destination,
        [System.IO.FileMode]::CreateNew,
        [System.IO.FileAccess]::ReadWrite,
        [System.IO.FileShare]::None
    )
    $archive = $null
    try {
        $archive = [System.IO.Compression.ZipArchive]::new(
            $fileStream,
            [System.IO.Compression.ZipArchiveMode]::Create,
            $false
        )
        foreach ($relativePath in @('deploy/pi_deploy.py', 'deploy/file-lists.json', 'tests/test_pi_deploy.py', 'tests/test_youtube_api_key.py', 'tests/test_display_regressions.py', 'tests/test_matrix_control.py', 'tests/test_wall_control.py', 'tests/test_wall_video.py', 'tests/test_picture_effect.py')) {
            $sourcePath = Join-Path $script:RepositoryRoot $relativePath
            $sourceFile = Get-Item -LiteralPath $sourcePath -Force -ErrorAction Stop
            if ($sourceFile.PSIsContainer -or ($sourceFile.Attributes -band [System.IO.FileAttributes]::ReparsePoint)) {
                throw "Test input is not a regular file: '$relativePath'."
            }
            Add-ZipFile -Archive $archive -EntryName $relativePath -SourcePath $sourceFile.FullName
        }

        foreach ($targetName in @('wall', 'matrix')) {
            $target = $TargetConfiguration.Configuration.targets.$targetName
            $sourceRoot = Join-Path $script:RepositoryRoot $target.sourceRoot
            $sourceRoot = (Resolve-Path -LiteralPath $sourceRoot -ErrorAction Stop).Path
            foreach ($relativePath in $target.files) {
                $sourceFile = Get-ValidatedSourceFile -SourceRoot $sourceRoot -RelativePath $relativePath -ExcludedPatterns $TargetConfiguration.Configuration.exclude
                Add-ZipFile -Archive $archive -EntryName "$($target.sourceRoot)/$relativePath" -SourcePath $sourceFile.FullName
            }
        }
    }
    catch {
        if ($archive) {
            $archive.Dispose()
        }
        else {
            $fileStream.Dispose()
        }
        Remove-Item -LiteralPath $Destination -Force -ErrorAction SilentlyContinue
        throw
    }
    finally {
        if ($archive) {
            $archive.Dispose()
        }
    }

    return Get-Item -LiteralPath $Destination
}

function Invoke-Remote {
    param([string]$Command)

    $arguments = @('-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8', $script:Hosts[$Target], $Command)
    & ssh.exe @arguments
    if ($LASTEXITCODE -ne 0) {
        throw "SSH command failed for target '$Target' with exit code $LASTEXITCODE."
    }
}

function Copy-ToRemote {
    param(
        [string]$LocalPath,
        [string]$RemotePath
    )

    $remoteTarget = "{0}:{1}" -f $script:Hosts[$Target], $RemotePath
    $arguments = @('-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8', $LocalPath, $remoteTarget)
    & scp.exe @arguments
    if ($LASTEXITCODE -ne 0) {
        throw "SCP transfer failed for target '$Target' with exit code $LASTEXITCODE."
    }
}

function Install-RemoteHelper {
    param([string]$Suffix)

    $remoteHelper = "/tmp/pis-display-helper-$Suffix.py"
    $remoteList = "/tmp/pis-display-file-list-$Suffix.json"
    try {
        Copy-ToRemote -LocalPath $script:HelperPath -RemotePath $remoteHelper
        Copy-ToRemote -LocalPath $script:FileListPath -RemotePath $remoteList

        $installCommand = @"
set -eu
sudo -n install -d -o root -g root -m 0755 /usr/local/sbin /usr/local/share/pis-display-deploy
sudo -n python3 -c 'from pathlib import Path
helper=Path("/usr/local/sbin/pis-display-deploy")
file_list=Path("/usr/local/share/pis-display-deploy/file-lists.json")
marker="# PIS_DISPLAY_DEPLOY_HELPER"
if helper.is_symlink() or (helper.exists() and (not helper.is_file() or marker not in helper.read_text(encoding="utf-8"))):
    raise SystemExit("helper path is occupied by an unrelated file")
if file_list.is_symlink() or (file_list.exists() and not file_list.is_file()):
    raise SystemExit("file-list path is unsafe")'
sudo -n install -o root -g root -m 0755 $remoteHelper /usr/local/sbin/pis-display-deploy
sudo -n install -o root -g root -m 0644 $remoteList /usr/local/share/pis-display-deploy/file-lists.json
"@.Trim()
        $installCommand = $installCommand.Replace("`r`n", "`n")
        $encodedInstall = [Convert]::ToBase64String([System.Text.Encoding]::UTF8.GetBytes($installCommand))
        Invoke-Remote -Command "printf %s $encodedInstall | base64 -d | sh"
    }
    finally {
        try {
            Invoke-Remote -Command "rm -f $remoteHelper $remoteList"
        }
        catch {
            Write-Warning 'Could not remove temporary helper upload files from /tmp.'
        }
    }
}

function Invoke-Helper {
    param([string]$Arguments)

    Invoke-Remote -Command "sudo -n /usr/local/sbin/pis-display-deploy $Arguments"
}

function Show-RemoteService {
    $serviceName = @{
        wall = 'display-wall.service'
        matrix = 'display-matrix.service'
    }[$Target]
    if ($Target -eq 'matrix') {
        Write-Host 'Waiting for MatrixCleaner to finish and Pac-Man to start...'
        Start-Sleep -Seconds 3
    }
    Invoke-Remote -Command "set -eu; sudo -n systemctl status --no-pager -l $serviceName; sudo -n journalctl -u $serviceName -n 40 --no-pager"
}

function Invoke-Deployment {
    $targetConfiguration = Get-TargetConfiguration
    if ($Action -eq 'Rollback') {
        if ([string]::IsNullOrWhiteSpace($BackupId) -or $BackupId -notmatch "^$Target-\d{8}T\d{6}Z$") {
            throw "A valid backup ID for '$Target' is required."
        }
    }
    elseif ($BackupId) {
        throw '-BackupId is accepted only with -Action Rollback.'
    }
    if ($OutputPath -and $Action -ne 'Package') {
        throw '-OutputPath is accepted only with -Action Package.'
    }

    if ($Action -eq 'Package') {
        if ([string]::IsNullOrWhiteSpace($OutputPath)) {
            throw '-OutputPath is required with -Action Package.'
        }
        $destination = [System.IO.Path]::GetFullPath($OutputPath)
        if (Test-Path -LiteralPath $destination) {
            throw "Refusing to overwrite package output: $destination"
        }
        $package = New-DeploymentPackage -Destination $destination -TargetConfiguration $targetConfiguration
        Write-Output "Package created: $($package.FullName) ($($package.Length) bytes)"
        return
    }

    if ($Action -eq 'Test') {
        $suffix = [Guid]::NewGuid().ToString('N')
        $packagePath = Join-Path ([System.IO.Path]::GetTempPath()) "pis-display-tests-$Target-$suffix.zip"
        $remoteArchive = "/tmp/pis-display-tests-$Target-$suffix.zip"
        $remoteRoot = "/tmp/pis-display-tests-$Target-$suffix"
        $runner = @'
import pathlib
import shutil
import subprocess
import sys
import zipfile

archive_path = pathlib.Path(sys.argv[1])
test_root = pathlib.Path(sys.argv[2])
root_created = False
try:
    test_root.mkdir(mode=0o700)
    root_created = True
    (test_root / ".pis-display-test-runner").write_text("temporary test bundle", encoding="utf-8")
    with zipfile.ZipFile(archive_path) as archive:
        for info in archive.infolist():
            path = pathlib.PurePosixPath(info.filename)
            if path.is_absolute() or "\\" in info.filename or any(part in ("", ".", "..") for part in path.parts):
                raise RuntimeError("unsafe test package entry")
            if info.is_dir():
                continue
            destination = test_root.joinpath(*path.parts)
            destination.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(info) as source, destination.open("xb") as target:
                shutil.copyfileobj(source, target)
    result = subprocess.run(
        [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-p", "test_*.py", "-v"],
        cwd=str(test_root),
    )
    sys.exit(result.returncode)
finally:
    if root_created:
        shutil.rmtree(test_root, ignore_errors=True)
    try:
        archive_path.unlink()
    except OSError:
        pass
'@
        try {
            New-TestPackage -Destination $packagePath -TargetConfiguration $targetConfiguration | Out-Null
            Invoke-Remote -Command 'python3 --version'
            Copy-ToRemote -LocalPath $packagePath -RemotePath $remoteArchive
            $encodedRunner = [Convert]::ToBase64String([System.Text.Encoding]::UTF8.GetBytes($runner))
            Invoke-Remote -Command "printf %s $encodedRunner | base64 -d | python3 - $remoteArchive $remoteRoot"
        }
        finally {
            Remove-Item -LiteralPath $packagePath -Force -ErrorAction SilentlyContinue
            try {
                Invoke-Remote -Command "rm -f $remoteArchive; if [ -f $remoteRoot/.pis-display-test-runner ]; then rm -rf -- $remoteRoot; fi"
            }
            catch {
                Write-Warning 'Could not remove temporary test files from /tmp.'
            }
        }
        return
    }

    if ($Action -eq 'ListBackups') {
        $suffix = [Guid]::NewGuid().ToString('N')
        Invoke-Remote -Command 'sudo -n true'
        Install-RemoteHelper -Suffix $suffix
        Invoke-Helper -Arguments "list --target $Target"
        return
    }

    $mutex = [System.Threading.Mutex]::new($false, 'Local\PiDisplayDeploy')
    $ownsMutex = $false
    try {
        try {
            $ownsMutex = $mutex.WaitOne(0)
        }
        catch [System.Threading.AbandonedMutexException] {
            $ownsMutex = $true
        }
        if (-not $ownsMutex) {
            throw 'Another display deployment is already running on this computer.'
        }

        $suffix = [Guid]::NewGuid().ToString('N')
        Write-Host "Checking SSH and non-interactive sudo for '$Target'..."
        Invoke-Remote -Command 'sudo -n true'
        Write-Host "Installing or updating the Pi-side helper for '$Target'..."
        Install-RemoteHelper -Suffix $suffix
        if ($Action -eq 'Rollback') {
            Write-Host "Restoring backup '$BackupId' on '$Target'..."
            Invoke-Helper -Arguments "rollback --target $Target --backup-id $BackupId"
            Write-Host 'Checking service status and recent logs...'
            Show-RemoteService
            return
        }

        $packagePath = Join-Path ([System.IO.Path]::GetTempPath()) "pis-display-$Target-$suffix.zip"
        $remoteArchive = "/tmp/pis-display-$Target-$suffix.zip"
        try {
            Write-Host "Building allowlisted package for '$Target'..."
            $package = New-DeploymentPackage -Destination $packagePath -TargetConfiguration $targetConfiguration
            Write-Host "Running Pi preflight for '$Target'..."
            Invoke-Helper -Arguments "preflight --target $Target"
            Write-Host "Transferring staged package for '$Target'..."
            Copy-ToRemote -LocalPath $package.FullName -RemotePath $remoteArchive
            Write-Host "Applying package to '$Target' (a restricted backup will be created first)..."
            Invoke-Helper -Arguments "deploy --target $Target --archive $remoteArchive"
            Write-Host 'Checking service status and recent logs...'
            Show-RemoteService
        }
        finally {
            Remove-Item -LiteralPath $packagePath -Force -ErrorAction SilentlyContinue
            try {
                Invoke-Remote -Command "rm -f $remoteArchive"
            }
            catch {
                Write-Warning "Could not remove temporary archive $remoteArchive; inspect it manually after confirming its target and contents."
            }
        }
    }
    finally {
        if ($ownsMutex) {
            $mutex.ReleaseMutex()
        }
        $mutex.Dispose()
    }
}

Invoke-Deployment