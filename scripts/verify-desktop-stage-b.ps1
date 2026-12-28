#Requires -Version 5.1
<#
.SYNOPSIS
  Desktop delivery verifier: one approval, on the pull request at hand (ADR 0030).

.DESCRIPTION
  Credential seam: LOOPPLANE_STAGE_B_GITHUB_TOKEN only (no GH_TOKEN / GITHUB_TOKEN fallback).
  -SelfTest <case> gives made-up GitHub answers to the functions of the live run.
  The live run fetches singular GitHub PR/review/commit/tree resources.

  This script is the sole tokenized authority process for desktop delivery gates.
#>
[CmdletBinding()]
param(
    [ValidateSet('delivery')]
    [string] $Mode,

    [string] $SelfTest,

    [string] $Owner,
    [string] $Repository,
    [int] $PullNumber,
    [string] $ExpectedApprover,

    [string] $DeliveryReviewId,
    [string] $DeliveryCommitSha,

    [string] $AllowSelfApproval,

    [switch] $MaterializeAcceptedInputs,
    [string] $DescriptorPath,
    [string] $AssertMaterializedInputs
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$script:RepositoryRoot = [System.IO.Path]::GetFullPath(
    (Join-Path $PSScriptRoot '..')
).TrimEnd([char[]]@('\', '/'))
$script:ApiVersion = '2022-11-28'
$script:AllowedAssociations = @('OWNER', 'MEMBER', 'COLLABORATOR')
$script:TokenEnv = 'LOOPPLANE_STAGE_B_GITHUB_TOKEN'
$script:C2Env = 'LOOPPLANE_DESKTOP_ALLOW_SELF_APPROVAL'
$script:ForbiddenChildTokens = @('LOOPPLANE_STAGE_B_GITHUB_TOKEN', 'GH_TOKEN', 'GITHUB_TOKEN')

$script:RequiredLocators = @(
    'Owner', 'Repository', 'PullNumber', 'ExpectedApprover',
    'DeliveryReviewId', 'DeliveryCommitSha'
)
$script:ForbiddenAppLocks = @(
    'apps/web/package-lock.json',
    'apps/desktop/package-lock.json'
)
$script:AcceptedInputPaths = [ordered]@{
    rootPackageJsonPath = 'package.json'
    rootPackageLockPath = 'package-lock.json'
    webPackageJsonPath = 'apps/web/package.json'
    desktopPackageJsonPath = 'apps/desktop/package.json'
    sharedPackageJsonPath = 'packages/cowork-presentation/package.json'
    pyprojectPath = 'pyproject.toml'
    uvLockPath = 'uv.lock'
    pyinstallerLockPath = 'apps/desktop/sidecar/pyinstaller-build-windows-py312.txt'
}
$script:DeliveryExactPaths = @(
    'package.json',
    'package-lock.json',
    'pyproject.toml',
    'uv.lock',
    '.github/workflows/desktop.yml',
    'scripts/verify-desktop-stage-b.ps1',
    'scripts/build-desktop-sidecar.ps1',
    'scripts/build-desktop-package.ps1',
    'scripts/smoke-desktop-artifact.ps1',
    'docs/adr/0015-desktop-cowork-boundary.md',
    'docs/adr/0030-packaging-needs-one-approval.md'
)
$script:DeliveryPrefixes = @(
    'src/loopplane/',
    'apps/desktop/',
    'apps/web/',
    'packages/cowork-presentation/',
    'tests/',
    'specs/078-desktop-cowork-parity/'
)
$script:GeneratedSegments = @(
    '.git',
    '.superpowers',
    'node_modules',
    '.build',
    'release',
    'dist',
    'dist-electron',
    '__pycache__',
    'profiles',
    'backups'
)

function Write-PublicFail {
    param([string] $Code, [string] $Detail = '')
    # Never print tokens, Authorization headers, or raw response bodies.
    if ($Detail) {
        [Console]::Error.WriteLine("FAIL $Code :: $Detail")
    } else {
        [Console]::Error.WriteLine("FAIL $Code")
    }
}

function Get-C2Enabled {
    param([string] $Raw)
    if ($null -eq $Raw -or $Raw -eq '') {
        $Raw = [Environment]::GetEnvironmentVariable($script:C2Env)
    }
    return ($Raw -ceq 'true')
}

function Test-ReviewerLoginAllowed {
    param(
        [string] $ReviewLogin,
        [string] $ExpectedApprover,
        [string] $PrAuthorLogin,
        [string] $AllowSelfApprovalRaw
    )
    if ($ReviewLogin -cne $ExpectedApprover) { return $false }
    if ($ReviewLogin.ToLowerInvariant() -eq $PrAuthorLogin.ToLowerInvariant()) {
        return (Get-C2Enabled -Raw $AllowSelfApprovalRaw)
    }
    return $true
}

function Test-ReviewActorAllowed {
    param([string] $UserType, [string] $AuthorAssociation)
    return ($UserType -eq 'User') -and ($script:AllowedAssociations -contains $AuthorAssociation)
}

function Test-LocatorsPresent {
    param([hashtable] $Values)
    foreach ($name in $script:RequiredLocators) {
        if (-not $Values.ContainsKey($name) -or [string]::IsNullOrWhiteSpace([string]$Values[$name])) {
            return $false
        }
    }
    return $true
}

function Assert-ReviewAccepted {
    param(
        $Review,
        [string] $ExpectedCommit,
        [string] $ExpectedApprover,
        [string] $PrAuthor,
        [string] $AllowSelfApprovalRaw
    )
    if ($Review.state -ne 'APPROVED') {
        throw 'review_not_approved'
    }
    if ([string]::IsNullOrWhiteSpace([string]$Review.submitted_at)) {
        throw 'review_missing_submitted_at'
    }
    if ([string]::IsNullOrWhiteSpace([string]$Review.commit_id) -or
        $Review.commit_id -ne $ExpectedCommit) {
        throw 'review_commit_mismatch'
    }
    if (-not (Test-ReviewActorAllowed -UserType $Review.user.type -AuthorAssociation $Review.author_association)) {
        throw 'review_actor_rejected'
    }
    if (-not (Test-ReviewerLoginAllowed -ReviewLogin $Review.user.login -ExpectedApprover $ExpectedApprover `
                -PrAuthorLogin $PrAuthor -AllowSelfApprovalRaw $AllowSelfApprovalRaw)) {
        throw 'reviewer_login_rejected'
    }
}

function Assert-TreeComplete {
    param($Tree)
    if ($Tree.truncated -eq $true) {
        throw 'truncated_tree'
    }
}

function New-DeliveryAuthority {
    param([string] $ReviewId, [string] $CommitSha, [string] $TreeSha)
    return [ordered]@{
        delivery_review_id = $ReviewId
        delivery_commit_sha = $CommitSha
        delivery_tree_sha = $TreeSha
    }
}

function Test-DeliveryAuthority {
    param($Authority)
    return $null -ne $Authority -and
        -not [string]::IsNullOrWhiteSpace([string]$Authority.delivery_review_id) -and
        [string]$Authority.delivery_commit_sha -match '^[0-9a-f]{40}$' -and
        [string]$Authority.delivery_tree_sha -match '^[0-9a-f]{40}$'
}

function Get-CanonicalPath {
    param([Parameter(Mandatory = $true)][string] $Path)
    if ([string]::IsNullOrWhiteSpace($Path)) {
        throw 'path_required'
    }
    return [System.IO.Path]::GetFullPath($Path).TrimEnd([char[]]@('\', '/'))
}

function Test-PathInside {
    param(
        [Parameter(Mandatory = $true)][string] $Candidate,
        [Parameter(Mandatory = $true)][string] $Root
    )
    $candidatePath = Get-CanonicalPath $Candidate
    $rootPath = Get-CanonicalPath $Root
    $comparison = if ($env:OS -eq 'Windows_NT') {
        [System.StringComparison]::OrdinalIgnoreCase
    } else {
        [System.StringComparison]::Ordinal
    }
    if ($candidatePath.Equals($rootPath, $comparison)) {
        return $true
    }
    return $candidatePath.StartsWith(
        $rootPath + [System.IO.Path]::DirectorySeparatorChar,
        $comparison
    )
}

function Get-Hex {
    param([Parameter(Mandatory = $true)][AllowEmptyCollection()][byte[]] $Bytes)
    return ([System.BitConverter]::ToString($Bytes)).Replace('-', '').ToLowerInvariant()
}

function Get-Sha256Bytes {
    param([Parameter(Mandatory = $true)][AllowEmptyCollection()][byte[]] $Bytes)
    $sha = [System.Security.Cryptography.SHA256]::Create()
    try {
        return Get-Hex ($sha.ComputeHash($Bytes))
    } finally {
        $sha.Dispose()
    }
}

function Get-Sha256File {
    param([Parameter(Mandatory = $true)][string] $Path)
    # Hash with .NET rather than Get-FileHash: that cmdlet has to be resolved from
    # Microsoft.PowerShell.Utility at call time, and a hosted runner reported it as
    # not recognized, failing the delivery verifier long after its own checks passed.
    $full = (Resolve-Path -LiteralPath $Path).Path
    $sha = [System.Security.Cryptography.SHA256]::Create()
    try {
        $stream = [System.IO.File]::OpenRead($full)
        try {
            return [System.BitConverter]::ToString(
                $sha.ComputeHash($stream)
            ).Replace('-', '').ToLowerInvariant()
        } finally {
            $stream.Dispose()
        }
    } finally {
        $sha.Dispose()
    }
}

function Get-GitExecutable {
    # `git.exe` only resolves on Windows, but the delivery contracts also run under
    # pwsh on Linux, where the application is plain `git`. Bind the application
    # explicitly so a shell alias or function can never stand in for it.
    # Take the first PATH match: a runner can expose several `git.exe` entries, and
    # reading `.Source` off the whole set yields one string of joined paths, which is
    # not a command that exists.
    $name = if ($env:OS -eq 'Windows_NT') { 'git.exe' } else { 'git' }
    $found = @(Get-Command $name -CommandType Application -ErrorAction Stop)
    if ($found.Count -lt 1) {
        throw 'git_executable_missing'
    }
    return [string]$found[0].Source
}

function Get-GitBlobSha {
    param([Parameter(Mandatory = $true)][AllowEmptyCollection()][byte[]] $Bytes)
    $header = [System.Text.Encoding]::ASCII.GetBytes(
        'blob ' + $Bytes.Length + [char]0
    )
    $payload = New-Object byte[] ($header.Length + $Bytes.Length)
    [System.Buffer]::BlockCopy($header, 0, $payload, 0, $header.Length)
    [System.Buffer]::BlockCopy($Bytes, 0, $payload, $header.Length, $Bytes.Length)
    $sha = [System.Security.Cryptography.SHA1]::Create()
    try {
        return Get-Hex ($sha.ComputeHash($payload))
    } finally {
        $sha.Dispose()
    }
}

function Assert-SafeRelativePath {
    param([Parameter(Mandatory = $true)][string] $RelativePath)
    if ([string]::IsNullOrWhiteSpace($RelativePath) -or
        [System.IO.Path]::IsPathRooted($RelativePath)) {
        throw 'unsafe_relative_path'
    }
    $segments = $RelativePath.Replace('\', '/').Split('/')
    foreach ($segment in $segments) {
        if ([string]::IsNullOrWhiteSpace($segment) -or
            $segment -eq '.' -or
            $segment -eq '..' -or
            $segment.IndexOfAny([System.IO.Path]::GetInvalidFileNameChars()) -ge 0) {
            throw 'unsafe_relative_path'
        }
    }
}

function Test-DeliveryDeterminantPath {
    param([Parameter(Mandatory = $true)][string] $Path)
    if ($script:DeliveryExactPaths -contains $Path) {
        return $true
    }
    foreach ($prefix in $script:DeliveryPrefixes) {
        if ($Path.StartsWith($prefix, [System.StringComparison]::Ordinal)) {
            return $true
        }
    }
    return $false
}

function Test-GeneratedPath {
    param([Parameter(Mandatory = $true)][string] $Path)
    $segments = $Path.Replace('\', '/').Split('/')
    foreach ($segment in $segments) {
        if ($script:GeneratedSegments -contains $segment) {
            return $true
        }
    }
    return $false
}

function Get-LeafTreeMap {
    param($Tree)
    $result = @{}
    foreach ($entry in $Tree.tree) {
        if ([string]$entry.type -eq 'tree') {
            continue
        }
        $path = [string]$entry.path
        if ($result.ContainsKey($path)) {
            throw 'duplicate_tree_path'
        }
        $result[$path] = @{
            Mode = [string]$entry.mode
            Type = [string]$entry.type
            Sha = [string]$entry.sha
        }
    }
    return $result
}

function Get-DependencyEntries {
    param($Tree)
    $map = Get-LeafTreeMap $Tree
    foreach ($appLock in $script:ForbiddenAppLocks) {
        if ($map.ContainsKey($appLock)) {
            throw 'app_local_lock_reappeared'
        }
    }
    $result = @{}
    foreach ($property in $script:AcceptedInputPaths.Keys) {
        $path = $script:AcceptedInputPaths[$property]
        if (-not $map.ContainsKey($path)) {
            throw 'accepted_input_missing_from_tree'
        }
        $entry = $map[$path]
        if ($entry.Type -cne 'blob' -or $entry.Mode -cne '100644') {
            throw 'accepted_input_not_plain_file'
        }
        $result[$property] = [pscustomobject]@{
            path = $path
            sha = $entry.Sha
        }
    }
    return $result
}

function Get-DeliveryEntries {
    param($Tree)
    $caseSet = [System.Collections.Generic.HashSet[string]]::new(
        [System.StringComparer]::OrdinalIgnoreCase
    )
    $result = New-Object System.Collections.Generic.List[object]
    foreach ($entry in $Tree.tree) {
        if ([string]$entry.type -eq 'tree') {
            continue
        }
        $path = [string]$entry.path
        if (-not (Test-DeliveryDeterminantPath $path)) {
            continue
        }
        if (Test-GeneratedPath $path) {
            throw 'reviewed_tree_contains_generated_output'
        }
        Assert-SafeRelativePath $path
        if (-not $caseSet.Add($path)) {
            throw 'case_colliding_tree_path'
        }
        if ([string]$entry.type -ne 'blob' -or
            [string]$entry.mode -notin @('100644', '100755')) {
            throw 'reviewed_tree_non_regular_entry'
        }
        [void]$result.Add([pscustomobject]@{
            path = $path
            mode = [string]$entry.mode
            type = [string]$entry.type
            sha = [string]$entry.sha
        })
    }
    if ($result.Count -eq 0) {
        throw 'delivery_tree_empty'
    }
    return $result.ToArray()
}

function Read-AsciiLine {
    param([Parameter(Mandatory = $true)][System.IO.Stream] $Stream)
    $bytes = New-Object System.Collections.Generic.List[byte]
    while ($true) {
        $value = $Stream.ReadByte()
        if ($value -lt 0) {
            throw 'git_batch_unexpected_eof'
        }
        if ($value -eq 10) {
            break
        }
        if ($value -ne 13) {
            if ($bytes.Count -ge 256) {
                throw 'git_batch_header_too_large'
            }
            [void]$bytes.Add([byte]$value)
        }
    }
    return [System.Text.Encoding]::ASCII.GetString($bytes.ToArray())
}

function New-GitBatchStartInfo {
    $start = New-Object System.Diagnostics.ProcessStartInfo
    $start.FileName = Get-GitExecutable
    $start.Arguments = '-c credential.interactive=never cat-file --batch'
    $start.WorkingDirectory = $script:RepositoryRoot
    $start.UseShellExecute = $false
    $start.CreateNoWindow = $true
    $start.RedirectStandardInput = $true
    $start.RedirectStandardOutput = $true
    $start.RedirectStandardError = $true
    foreach ($name in $script:ForbiddenChildTokens) {
        [void]$start.EnvironmentVariables.Remove($name)
    }
    $start.EnvironmentVariables['GIT_TERMINAL_PROMPT'] = '0'
    $start.EnvironmentVariables['GCM_INTERACTIVE'] = 'Never'
    return $start
}

function Get-GitBlobBatch {
    param([Parameter(Mandatory = $true)][string[]] $ObjectIds)
    $unique = [System.Collections.Generic.HashSet[string]]::new(
        [System.StringComparer]::Ordinal
    )
    foreach ($objectId in $ObjectIds) {
        if ($objectId -notmatch '^[0-9a-f]{40}$') {
            throw 'git_blob_id_invalid'
        }
        [void]$unique.Add($objectId)
    }
    $ordered = [string[]]($unique | ForEach-Object { [string]$_ })
    [Array]::Sort($ordered, [System.StringComparer]::Ordinal)

    $start = New-GitBatchStartInfo
    $process = New-Object System.Diagnostics.Process
    $process.StartInfo = $start
    if (-not $process.Start()) {
        throw 'git_batch_start_failed'
    }
    try {
        $stderrTask = $process.StandardError.ReadToEndAsync()
        $input = $process.StandardInput.BaseStream
        # Windows PowerShell 5.1 會在 redirected StandardInput 前置 UTF-8 BOM；
        # 先送一個必定 missing 的犧牲查詢，避免 BOM 汙染第一個真實 object id。
        $probeId = '0000000000000000000000000000000000000000'
        $probe = [System.Text.Encoding]::ASCII.GetBytes($probeId + "`n")
        $input.Write($probe, 0, $probe.Length)
        $input.Flush()

        $output = $process.StandardOutput.BaseStream
        $probeHeader = Read-AsciiLine $output
        if (-not $probeHeader.EndsWith(
            ' missing',
            [System.StringComparison]::Ordinal
        )) {
            throw 'git_batch_probe_mismatch'
        }
        $result = @{}
        [long]$total = 0
        foreach ($objectId in $ordered) {
            $line = [System.Text.Encoding]::ASCII.GetBytes($objectId + "`n")
            $input.Write($line, 0, $line.Length)
            $input.Flush()

            $header = Read-AsciiLine $output
            $parts = $header.Split(' ')
            if ($parts.Count -ne 3 -or
                $parts[0] -cne $objectId -or
                $parts[1] -cne 'blob') {
                throw 'git_batch_object_mismatch'
            }
            [long]$size = 0
            if (-not [long]::TryParse($parts[2], [ref]$size) -or
                $size -lt 0 -or
                $size -gt 16777216) {
                throw 'git_blob_size_invalid'
            }
            $total += $size
            if ($total -gt 134217728) {
                throw 'git_blob_total_too_large'
            }
            $bytes = New-Object byte[] $size
            $offset = 0
            while ($offset -lt $size) {
                $read = $output.Read($bytes, $offset, $size - $offset)
                if ($read -le 0) {
                    throw 'git_batch_unexpected_eof'
                }
                $offset += $read
            }
            if ($output.ReadByte() -ne 10) {
                throw 'git_batch_delimiter_invalid'
            }
            if ((Get-GitBlobSha $bytes) -cne $objectId) {
                throw 'git_blob_identity_mismatch'
            }
            $result[$objectId] = $bytes
        }
        $input.Close()
        if (-not $process.WaitForExit(60000)) {
            $process.Kill()
            throw 'git_batch_timeout'
        }
        [void]$stderrTask.Result
        if ($process.ExitCode -ne 0) {
            throw 'git_batch_failed'
        }
        return $result
    } finally {
        $process.Dispose()
    }
}

function New-FreshDirectory {
    param([Parameter(Mandatory = $true)][string] $Path)
    $canonical = Get-CanonicalPath $Path
    if (Test-Path -LiteralPath $canonical) {
        throw 'materialization_root_exists'
    }
    New-Item -ItemType Directory -Path $canonical | Out-Null
    return $canonical
}

function Write-MaterializedFile {
    param(
        [Parameter(Mandatory = $true)][string] $BaseRoot,
        [Parameter(Mandatory = $true)][string] $RelativePath,
        [Parameter(Mandatory = $true)][AllowEmptyCollection()][byte[]] $Bytes,
        [Parameter(Mandatory = $true)] $OwnedDirectories
    )
    Assert-SafeRelativePath $RelativePath
    $segments = $RelativePath.Replace('\', '/').Split('/')
    $directory = Get-CanonicalPath $BaseRoot
    for ($index = 0; $index -lt ($segments.Count - 1); $index++) {
        $directory = Join-Path $directory $segments[$index]
        $canonicalDirectory = Get-CanonicalPath $directory
        if (-not $OwnedDirectories.Contains($canonicalDirectory)) {
            if (Test-Path -LiteralPath $canonicalDirectory) {
                throw 'preexisting_materialization_entry'
            }
            New-Item -ItemType Directory -Path $canonicalDirectory | Out-Null
            [void]$OwnedDirectories.Add($canonicalDirectory)
        }
    }
    $destination = Get-CanonicalPath (Join-Path $BaseRoot $RelativePath)
    if (-not (Test-PathInside $destination $BaseRoot)) {
        throw 'materialization_path_escape'
    }
    $stream = [System.IO.File]::Open(
        $destination,
        [System.IO.FileMode]::CreateNew,
        [System.IO.FileAccess]::Write,
        [System.IO.FileShare]::None
    )
    try {
        $stream.Write($Bytes, 0, $Bytes.Length)
        $stream.Flush($true)
    } finally {
        $stream.Dispose()
    }
    return $destination
}

function Write-JsonCreateNew {
    param(
        [Parameter(Mandatory = $true)][string] $Path,
        [Parameter(Mandatory = $true)] $Value,
        [int] $Depth = 8,
        [int] $MaximumBytes = 2097152
    )
    $json = $Value | ConvertTo-Json -Depth $Depth -Compress
    $bytes = [System.Text.UTF8Encoding]::new($false).GetBytes($json)
    if ($bytes.Length -gt $MaximumBytes) {
        throw 'json_output_too_large'
    }
    $parent = Split-Path -Parent $Path
    if (-not (Test-Path -LiteralPath $parent -PathType Container)) {
        throw 'json_parent_missing'
    }
    $stream = [System.IO.File]::Open(
        $Path,
        [System.IO.FileMode]::CreateNew,
        [System.IO.FileAccess]::Write,
        [System.IO.FileShare]::None
    )
    try {
        $stream.Write($bytes, 0, $bytes.Length)
        $stream.Flush($true)
    } finally {
        $stream.Dispose()
    }
}

function Set-FileReadOnly {
    param([Parameter(Mandatory = $true)][string] $Path)
    $item = Get-Item -LiteralPath $Path -Force
    if ($item.PSIsContainer) {
        throw 'readonly_target_not_file'
    }
    $item.IsReadOnly = $true
}

function Assert-NoReparseChain {
    param([Parameter(Mandatory = $true)][string] $Path)
    $current = Get-CanonicalPath $Path
    while ($true) {
        if (Test-Path -LiteralPath $current) {
            $item = Get-Item -LiteralPath $current -Force
            if (($item.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) {
                throw 'linked_materialization_entry'
            }
        }
        $parent = Split-Path -Parent $current
        if ([string]::IsNullOrEmpty($parent) -or $parent -eq $current) {
            break
        }
        $current = $parent
    }
}

function Get-TreeInventorySha256 {
    param([Parameter(Mandatory = $true)][object[]] $Entries)
    $lines = New-Object System.Collections.Generic.List[string]
    foreach ($entry in $Entries) {
        [void]$lines.Add(
            ([string]$entry.path) + ' ' +
            ([string]$entry.mode) + ' ' +
            ([string]$entry.type) + ' ' +
            ([string]$entry.sha)
        )
    }
    $ordered = [string[]]$lines.ToArray()
    [Array]::Sort($ordered, [System.StringComparer]::Ordinal)
    $text = if ($ordered.Count -gt 0) {
        ([string]::Join("`n", $ordered)) + "`n"
    } else {
        ''
    }
    return Get-Sha256Bytes ([System.Text.UTF8Encoding]::new($false).GetBytes($text))
}

function New-MaterializationDescriptor {
    param(
        [Parameter(Mandatory = $true)][string] $DescriptorFile,
        [Parameter(Mandatory = $true)][string] $MaterializationRoot,
        [Parameter(Mandatory = $true)][object[]] $Files,
        [Parameter(Mandatory = $true)] $Authority,
        [Parameter(Mandatory = $true)] $Identities
    )
    $root = New-FreshDirectory $MaterializationRoot
    $ownedDirectories = [System.Collections.Generic.HashSet[string]]::new(
        [System.StringComparer]::OrdinalIgnoreCase
    )
    [void]$ownedDirectories.Add($root)
    $records = New-Object System.Collections.Generic.List[object]
    foreach ($file in $Files) {
        $path = Write-MaterializedFile `
            $root `
            ([string]$file.relative_path) `
            ([byte[]]$file.bytes) `
            $ownedDirectories
        [void]$records.Add([ordered]@{
            relative_path = ([string]$file.relative_path).Replace('\', '/')
            path = $path
            sha256 = Get-Sha256Bytes ([byte[]]$file.bytes)
            git_blob_sha = [string]$file.git_blob_sha
            role = [string]$file.role
        })
    }

    $inventory = [ordered]@{
        schema_version = 1
        inputs = $records.ToArray()
    }
    $inventoryRelative = 'materialization-manifest.json'
    $inventoryPath = Get-CanonicalPath (Join-Path $root $inventoryRelative)
    Write-JsonCreateNew $inventoryPath $inventory 8 2097152
    $inventorySha256 = Get-Sha256File $inventoryPath

    foreach ($entry in Get-ChildItem -LiteralPath $root -File -Recurse -Force) {
        Set-FileReadOnly $entry.FullName
    }

    $propertyPaths = @{}
    $propertyDigests = @{}
    foreach ($property in $script:AcceptedInputPaths.Keys) {
        $relative = ('accepted-dependencies/' + $script:AcceptedInputPaths[$property])
        $match = @($records | Where-Object {
            [string]$_.relative_path -ceq $relative
        })
        if ($match.Count -ne 1) {
            throw 'accepted_input_record_missing'
        }
        $propertyPaths[$property] = [string]$match[0].path
        $propertyDigests[$property.Replace('Path', 'Sha256')] = [string]$match[0].sha256
    }

    $descriptor = [ordered]@{
        schema_version = 2
        mode = 'delivery'
        created_at_utc = [datetime]::UtcNow.ToString('o')
        materialization_root = $root
        reviewedSourceRoot = Get-CanonicalPath (Join-Path $root 'reviewed-source')
        inventory_path = $inventoryPath
        inventory_sha256 = $inventorySha256
        authority = $Authority
        identities = $Identities
    }
    foreach ($property in $script:AcceptedInputPaths.Keys) {
        $descriptor[$property] = $propertyPaths[$property]
        $descriptor[$property.Replace('Path', 'Sha256')] =
            $propertyDigests[$property.Replace('Path', 'Sha256')]
    }

    Write-JsonCreateNew $DescriptorFile $descriptor 8 65536
    Set-FileReadOnly $DescriptorFile
    Assert-MaterializedInputs $DescriptorFile | Out-Null
    return [pscustomobject]$descriptor
}

function Assert-DeliveryDescriptorShape {
    param($Descriptor)
    if ($null -eq $Descriptor -or
        [int]$Descriptor.schema_version -ne 2 -or
        [string]$Descriptor.mode -cne 'delivery') {
        throw 'descriptor_schema_invalid'
    }
    if (-not (Test-DeliveryAuthority $Descriptor.authority)) {
        throw 'delivery_authority_invalid'
    }
    $created = [datetime]::MinValue
    if (-not [datetime]::TryParse(
        [string]$Descriptor.created_at_utc,
        [ref]$created
    )) {
        throw 'descriptor_timestamp_invalid'
    }
    $createdUtc = $created.ToUniversalTime()
    $now = [datetime]::UtcNow
    if ($createdUtc -gt $now) {
        throw 'descriptor_timestamp_future'
    }
    if ($now - $createdUtc -gt [timespan]::FromMinutes(15)) {
        throw 'descriptor_stale'
    }
}

function Assert-MaterializedInputs {
    param([Parameter(Mandatory = $true)][string] $DescriptorFile)
    $descriptorPath = Get-CanonicalPath $DescriptorFile
    if (-not (Test-Path -LiteralPath $descriptorPath -PathType Leaf)) {
        throw 'descriptor_missing'
    }
    Assert-NoReparseChain $descriptorPath
    $descriptorInfo = Get-Item -LiteralPath $descriptorPath -Force
    if (-not $descriptorInfo.IsReadOnly -or $descriptorInfo.Length -gt 65536) {
        throw 'descriptor_not_sealed'
    }
    $descriptor = Get-Content -LiteralPath $descriptorPath -Raw | ConvertFrom-Json
    Assert-DeliveryDescriptorShape $descriptor

    $root = Get-CanonicalPath $descriptor.materialization_root
    if (-not (Test-Path -LiteralPath $root -PathType Container)) {
        throw 'materialization_root_missing'
    }
    Assert-NoReparseChain $root
    $sourceRoot = Get-CanonicalPath $descriptor.reviewedSourceRoot
    if (-not (Test-PathInside $sourceRoot $root) -or
        -not (Test-Path -LiteralPath $sourceRoot -PathType Container)) {
        throw 'reviewed_source_root_invalid'
    }
    Assert-NoReparseChain $sourceRoot

    $inventoryPath = Get-CanonicalPath $descriptor.inventory_path
    if (-not (Test-PathInside $inventoryPath $root) -or
        -not (Test-Path -LiteralPath $inventoryPath -PathType Leaf)) {
        throw 'materialization_inventory_missing'
    }
    Assert-NoReparseChain $inventoryPath
    $inventoryInfo = Get-Item -LiteralPath $inventoryPath -Force
    if (-not $inventoryInfo.IsReadOnly -or $inventoryInfo.Length -gt 2097152 -or
        (Get-Sha256File $inventoryPath) -cne [string]$descriptor.inventory_sha256) {
        throw 'materialization_inventory_invalid'
    }
    $inventory = Get-Content -LiteralPath $inventoryPath -Raw | ConvertFrom-Json
    if ([int]$inventory.schema_version -ne 1 -or
        @($inventory.inputs).Count -gt 10000) {
        throw 'materialization_inventory_invalid'
    }

    $expected = [System.Collections.Generic.HashSet[string]]::new(
        [System.StringComparer]::OrdinalIgnoreCase
    )
    [void]$expected.Add($inventoryPath)
    $inputByPath = @{}
    foreach ($input in @($inventory.inputs)) {
        $relative = [string]$input.relative_path
        Assert-SafeRelativePath $relative
        $expectedPath = Get-CanonicalPath (Join-Path $root $relative)
        $declaredPath = Get-CanonicalPath $input.path
        if ($declaredPath -cne $expectedPath -or
            -not (Test-PathInside $declaredPath $root) -or
            -not $expected.Add($declaredPath)) {
            throw 'materialization_inventory_path_invalid'
        }
        if (-not (Test-Path -LiteralPath $declaredPath -PathType Leaf)) {
            throw 'materialized_input_missing'
        }
        Assert-NoReparseChain $declaredPath
        $info = Get-Item -LiteralPath $declaredPath -Force
        if (-not $info.IsReadOnly -or
            (Get-Sha256File $declaredPath) -cne [string]$input.sha256) {
            throw 'materialized_input_digest_mismatch'
        }
        $inputByPath[$declaredPath] = $input
    }

    $queue = New-Object System.Collections.Generic.Queue[string]
    $queue.Enqueue($root)
    $actual = [System.Collections.Generic.HashSet[string]]::new(
        [System.StringComparer]::OrdinalIgnoreCase
    )
    while ($queue.Count -gt 0) {
        $directory = $queue.Dequeue()
        foreach ($entry in Get-ChildItem -LiteralPath $directory -Force) {
            if (($entry.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) {
                throw 'linked_materialization_entry'
            }
            if ($entry.PSIsContainer) {
                $queue.Enqueue($entry.FullName)
            } else {
                [void]$actual.Add((Get-CanonicalPath $entry.FullName))
            }
        }
    }
    if (-not $actual.SetEquals($expected)) {
        throw 'unexpected_materialization_entry'
    }

    foreach ($property in $script:AcceptedInputPaths.Keys) {
        $path = Get-CanonicalPath $descriptor.$property
        $expectedRelative = (
            'accepted-dependencies/' + $script:AcceptedInputPaths[$property]
        ).Replace('\', '/')
        if (-not $inputByPath.ContainsKey($path) -or
            [string]$inputByPath[$path].relative_path -cne $expectedRelative -or
            [string]$inputByPath[$path].role -cne 'accepted-dependency' -or
            [string]$inputByPath[$path].sha256 -cne
                [string]$descriptor.($property.Replace('Path', 'Sha256'))) {
            throw 'accepted_input_descriptor_mismatch'
        }
    }
    return $descriptor
}

function Remove-SyntheticMaterialization {
    param([string] $BasePath)
    if (-not (Test-Path -LiteralPath $BasePath)) {
        return
    }
    foreach ($file in Get-ChildItem -LiteralPath $BasePath -File -Recurse -Force) {
        $file.IsReadOnly = $false
    }
    Remove-Item -LiteralPath $BasePath -Recurse -Force
}

function New-SyntheticMaterialization {
    $base = Join-Path (
        [System.IO.Path]::GetTempPath()
    ) ('loopplane-verifier-' + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $base | Out-Null
    $descriptorPath = Join-Path $base 'descriptor.json'
    $root = Join-Path $base 'accepted-inputs'
    $files = New-Object System.Collections.Generic.List[object]
    $sourceBytes = [System.Text.UTF8Encoding]::new($false).GetBytes('source')
    [void]$files.Add([pscustomobject]@{
        relative_path = 'reviewed-source/apps/desktop/source.txt'
        bytes = $sourceBytes
        git_blob_sha = Get-GitBlobSha $sourceBytes
        role = 'reviewed-source'
    })
    [void]$files.Add([pscustomobject]@{
        relative_path = 'reviewed-source/apps/desktop/empty.txt'
        bytes = [byte[]]@()
        git_blob_sha = 'e69de29bb2d1d6434b8b29ae775ad8c2e48c5391'
        role = 'reviewed-source'
    })
    foreach ($property in $script:AcceptedInputPaths.Keys) {
        $relative = $script:AcceptedInputPaths[$property]
        $bytes = [System.Text.UTF8Encoding]::new($false).GetBytes(
            'accepted:' + $relative
        )
        [void]$files.Add([pscustomobject]@{
            relative_path = 'accepted-dependencies/' + $relative
            bytes = $bytes
            git_blob_sha = Get-GitBlobSha $bytes
            role = 'accepted-dependency'
        })
    }
    $authority = New-DeliveryAuthority '1' ('a' * 40) ('b' * 40)
    $identities = [ordered]@{
        delivery_bundle_sha256 = ('0' * 64)
    }
    $descriptor = New-MaterializationDescriptor `
        $descriptorPath $root $files.ToArray() $authority $identities
    return [pscustomobject]@{
        base = $base
        root = $root
        descriptor_path = $descriptorPath
        descriptor = $descriptor
    }
}

function New-SyntheticReview {
    return [pscustomobject]@{
        state = 'APPROVED'
        submitted_at = '2026-01-01T00:00:00Z'
        commit_id = ('a' * 40)
        author_association = 'COLLABORATOR'
        user = [pscustomobject]@{ login = 'reviewer'; type = 'User' }
    }
}

function New-SyntheticDependencyTree {
    $entries = @(
        foreach ($path in $script:AcceptedInputPaths.Values) {
            [pscustomobject]@{
                path = $path
                mode = '100644'
                type = 'blob'
                sha = ('c' * 40)
            }
        }
    )
    return [pscustomobject]@{ truncated = $false; tree = $entries }
}

function Get-ApprovalOutcome {
    # Runs the approval check of the live run on made-up GitHub answers.
    param(
        $Review = (New-SyntheticReview),
        [string] $PrAuthor = 'author',
        [string] $AllowSelfApprovalRaw,
        [bool] $Truncated = $false
    )
    function Invoke-GitHubJson {
        param([string] $Uri, [string] $Token)
        $base = 'https://api.github.com/repos/o/r'
        switch -CaseSensitive ($Uri) {
            "$base/pulls/7" {
                return [pscustomobject]@{ user = [pscustomobject]@{ login = $PrAuthor } }
            }
            "$base/pulls/7/reviews/11" { return $Review }
            "$base/git/commits/$('a' * 40)" {
                return [pscustomobject]@{ tree = [pscustomobject]@{ sha = ('b' * 40) } }
            }
            "$base/git/trees/$('b' * 40)?recursive=1" {
                return [pscustomobject]@{ truncated = $Truncated; tree = @() }
            }
        }
        throw 'unexpected_github_request'
    }
    $locators = @{
        Owner = 'o'; Repository = 'r'; PullNumber = '7'; ExpectedApprover = 'reviewer'
        DeliveryReviewId = '11'; DeliveryCommitSha = ('a' * 40)
    }
    try {
        $approved = Get-ApprovedDelivery $locators 'synthetic' $AllowSelfApprovalRaw
        return 'accepted:' + $approved.TreeSha
    } catch {
        return $_.Exception.Message
    }
}

function Get-DependencyOutcome {
    # A refusal has to come before any Git object is read.
    param($Tree)
    $descriptorFile = Join-Path (
        [System.IO.Path]::GetTempPath()
    ) ('loopplane-descriptor-' + [guid]::NewGuid().ToString('N') + '.json')
    try {
        New-DeliveryMaterialization $descriptorFile $Tree ([ordered]@{}) | Out-Null
        return 'accepted'
    } catch {
        return $_.Exception.Message
    }
}

function Get-TokenWithEnvironment {
    param([hashtable] $Tokens)
    foreach ($name in $script:ForbiddenChildTokens) {
        [Environment]::SetEnvironmentVariable($name, $Tokens[$name])
    }
    return Get-StageBToken
}

function Invoke-SelfTest {
    param([string] $Case)

    [Environment]::SetEnvironmentVariable($script:C2Env, $null)
    $ok = $false
    $review = New-SyntheticReview
    $accepted = 'accepted:' + ('b' * 40)
    switch ($Case) {
        'delivery-locators-required' {
            $full = @{
                Owner = 'o'; Repository = 'r'; PullNumber = '1'; ExpectedApprover = 'a'
                DeliveryReviewId = '1'; DeliveryCommitSha = 'abc'
            }
            $ok = Test-LocatorsPresent $full
            foreach ($name in @($full.Keys)) {
                $partial = $full.Clone()
                $partial.Remove($name)
                $ok = $ok -and -not (Test-LocatorsPresent $partial)
            }
        }
        'reject-missing-token' {
            $ok = $null -eq (Get-TokenWithEnvironment @{})
        }
        'reject-empty-token' {
            $ok = $null -eq (Get-TokenWithEnvironment @{ LOOPPLANE_STAGE_B_GITHUB_TOKEN = ' ' })
        }
        'reject-ambient-gh-token-fallback' {
            $ok = $null -eq (Get-TokenWithEnvironment @{
                    GH_TOKEN = 'TEST_STAGE_B_TOKEN_VALUE_DO_NOT_LEAK'
                })
        }
        'reject-ambient-github-token-fallback' {
            $ok = $null -eq (Get-TokenWithEnvironment @{
                    GITHUB_TOKEN = 'TEST_STAGE_B_TOKEN_VALUE_DO_NOT_LEAK'
                })
        }
        'accept-one-approval' {
            $ok = (Get-ApprovalOutcome) -ceq $accepted
        }
        'reject-comment-as-authority' {
            $review.state = 'COMMENTED'
            $ok = (Get-ApprovalOutcome $review) -ceq 'review_not_approved'
        }
        'reject-pending-review' {
            $review.state = 'PENDING'
            $ok = (Get-ApprovalOutcome $review) -ceq 'review_not_approved'
        }
        'reject-dismissed-review' {
            $review.state = 'DISMISSED'
            $ok = (Get-ApprovalOutcome $review) -ceq 'review_not_approved'
        }
        'reject-review-without-submission-time' {
            $review.submitted_at = $null
            $ok = (Get-ApprovalOutcome $review) -ceq 'review_missing_submitted_at'
        }
        'reject-stale-commit-id' {
            $review.commit_id = ('d' * 40)
            $ok = (Get-ApprovalOutcome $review) -ceq 'review_commit_mismatch'
        }
        'reject-empty-commit-id' {
            $review.commit_id = ''
            try {
                Assert-ReviewAccepted $review '' 'reviewer' 'author' ''
            } catch {
                $ok = $_.Exception.Message -ceq 'review_commit_mismatch'
            }
        }
        'reject-bot-reviewer' {
            $review.user.type = 'Bot'
            $ok = (Get-ApprovalOutcome $review) -ceq 'review_actor_rejected'
        }
        'reject-non-collaborator-association' {
            $review.author_association = 'CONTRIBUTOR'
            $ok = (Get-ApprovalOutcome $review) -ceq 'review_actor_rejected'
        }
        'reject-expected-approver-mismatch' {
            $review.user.login = 'someone-else'
            $ok = (Get-ApprovalOutcome $review) -ceq 'reviewer_login_rejected'
        }
        'reject-self-approval-when-c2-off' {
            $ok = $true
            foreach ($raw in @('', 'false', 'True', '1')) {
                $ok = $ok -and (
                    (Get-ApprovalOutcome -PrAuthor 'Reviewer' -AllowSelfApprovalRaw $raw) -ceq
                    'reviewer_login_rejected'
                )
            }
        }
        'allow-self-approval-when-c2-true' {
            $ok = (Get-ApprovalOutcome -PrAuthor 'reviewer' -AllowSelfApprovalRaw 'true') -ceq $accepted
        }
        'reject-truncated-tree' {
            $ok = (Get-ApprovalOutcome -Truncated $true) -ceq 'truncated_tree'
        }
        'accept-dependency-files-of-approved-tree' {
            $entries = Get-DependencyEntries (New-SyntheticDependencyTree)
            $ok = $entries.Count -eq 8
            foreach ($property in $script:AcceptedInputPaths.Keys) {
                $ok = $ok -and
                    $entries[$property].path -ceq $script:AcceptedInputPaths[$property] -and
                    $entries[$property].sha -ceq ('c' * 40)
            }
        }
        'reject-missing-dependency-file' {
            $ok = $true
            foreach ($path in $script:AcceptedInputPaths.Values) {
                $tree = New-SyntheticDependencyTree
                $tree.tree = @($tree.tree | Where-Object { $_.path -cne $path })
                $ok = $ok -and
                    (Get-DependencyOutcome $tree) -ceq 'accepted_input_missing_from_tree'
            }
        }
        'reject-dependency-file-that-is-not-plain' {
            $ok = $true
            foreach ($path in $script:AcceptedInputPaths.Values) {
                foreach ($kind in @('100755 blob', '120000 blob', '160000 commit', '100644 commit')) {
                    $tree = New-SyntheticDependencyTree
                    $entry = $tree.tree | Where-Object { $_.path -ceq $path }
                    $entry.mode, $entry.type = $kind.Split(' ')
                    $ok = $ok -and
                        (Get-DependencyOutcome $tree) -ceq 'accepted_input_not_plain_file'
                }
            }
        }
        'reject-app-lock-file' {
            $ok = $true
            foreach ($path in @('apps/web/package-lock.json', 'apps/desktop/package-lock.json')) {
                $tree = New-SyntheticDependencyTree
                $tree.tree += [pscustomobject]@{
                    path = $path; mode = '100644'; type = 'blob'; sha = ('c' * 40)
                }
                $ok = $ok -and (Get-DependencyOutcome $tree) -ceq 'app_local_lock_reappeared'
            }
        }
        'delivery-child-env-must-scrub-tokens' {
            foreach ($name in $script:ForbiddenChildTokens) {
                [Environment]::SetEnvironmentVariable($name, 'sentinel')
            }
            $child = (New-GitBatchStartInfo).EnvironmentVariables
            $ok = $child.ContainsKey('PATH')
            foreach ($name in $script:ForbiddenChildTokens) {
                $ok = $ok -and -not $child.ContainsKey($name)
            }
        }
        'delivery-cat-file-binds-git-blob' {
            $git = Get-GitExecutable
            $objectIds = [string[]]@(
                & $git -C $script:RepositoryRoot ls-tree -r HEAD |
                    ForEach-Object {
                        $metadata = ($_ -split "`t", 2)[0] -split ' '
                        if ($metadata[1] -ceq 'blob') {
                            $metadata[2]
                        }
                    } |
                    Select-Object -Unique -First 256
            )
            if ($objectIds.Count -lt 128) {
                $ok = $false
            } else {
                $blobs = Get-GitBlobBatch $objectIds
                $ok = ($blobs.Count -eq $objectIds.Count)
                foreach ($objectId in $objectIds) {
                    $bytes = [byte[]]$blobs[$objectId]
                    $ok = $ok -and ((Get-GitBlobSha $bytes) -ceq $objectId)
                }
            }
        }
        'delivery-entries-remain-flat' {
            $tree = [pscustomobject]@{
                tree = @(
                    [pscustomobject]@{
                        path = 'apps/desktop/src'
                        mode = '040000'
                        type = 'tree'
                        sha = ('0' * 40)
                    },
                    [pscustomobject]@{
                        path = 'apps/desktop/first.ts'
                        mode = '100644'
                        type = 'blob'
                        sha = ('a' * 40)
                    },
                    [pscustomobject]@{
                        path = 'apps/desktop/second.ts'
                        mode = '100644'
                        type = 'blob'
                        sha = ('b' * 40)
                    }
                )
            }
            $entries = @(Get-DeliveryEntries $tree)
            $ok = ($entries.Count -eq 2) -and
                ($entries[0] -isnot [System.Array]) -and
                ($entries[1] -isnot [System.Array]) -and
                ([string]$entries[0].sha -ceq ('a' * 40)) -and
                ([string]$entries[1].sha -ceq ('b' * 40))
        }
        'delivery-descriptor-names-one-approval' {
            $fixture = $null
            try {
                $fixture = New-SyntheticMaterialization
                $written = Get-Content -LiteralPath $fixture.descriptor_path -Raw | ConvertFrom-Json
                $inventory = Get-Content -LiteralPath $written.inventory_path -Raw | ConvertFrom-Json
                $names = @($written.authority.PSObject.Properties | ForEach-Object { $_.Name })
                $ok = ($written.schema_version -eq 2) -and
                    ($inventory.schema_version -eq 1) -and
                    (($names -join ' ') -ceq
                        'delivery_review_id delivery_commit_sha delivery_tree_sha')
            } finally {
                if ($null -ne $fixture) {
                    Remove-SyntheticMaterialization $fixture.base
                }
            }
        }
        'delivery-descriptor-rejects-missing-approval' {
            $ok = $true
            foreach ($authority in @(
                    (New-DeliveryAuthority '' ('a' * 40) ('b' * 40)),
                    (New-DeliveryAuthority '1' '' ('b' * 40)),
                    (New-DeliveryAuthority '1' ('a' * 39) ('b' * 40)),
                    (New-DeliveryAuthority '1' ('a' * 40) ('z' * 40))
                )) {
                $descriptor = [pscustomobject]@{
                    schema_version = 2
                    mode = 'delivery'
                    created_at_utc = [datetime]::UtcNow.ToString('o')
                    authority = $authority
                }
                try { Assert-DeliveryDescriptorShape $descriptor; $ok = $false }
                catch { $ok = $ok -and $_.Exception.Message -ceq 'delivery_authority_invalid' }
            }
        }
        'delivery-materializes-reviewed-snapshots' {
            $fixture = $null
            try {
                $fixture = New-SyntheticMaterialization
                $checked = Assert-MaterializedInputs $fixture.descriptor_path
                $ok = (Test-Path -LiteralPath $checked.reviewedSourceRoot -PathType Container) -and
                    (Test-Path -LiteralPath $checked.rootPackageLockPath -PathType Leaf) -and
                    ((Get-Item -LiteralPath $checked.rootPackageLockPath).IsReadOnly)
            } finally {
                if ($null -ne $fixture) {
                    Remove-SyntheticMaterialization $fixture.base
                }
            }
        }
        'delivery-rejects-preexisting-materialization-root' {
            $base = Join-Path (
                [System.IO.Path]::GetTempPath()
            ) ('loopplane-verifier-' + [guid]::NewGuid().ToString('N'))
            try {
                New-Item -ItemType Directory -Path $base | Out-Null
                $root = Join-Path $base 'accepted-inputs'
                New-Item -ItemType Directory -Path $root | Out-Null
                try { New-FreshDirectory $root; $ok = $false }
                catch { $ok = ($_.Exception.Message -ceq 'materialization_root_exists') }
            } finally {
                Remove-SyntheticMaterialization $base
            }
        }
        'delivery-rejects-linked-materialization-entry' {
            $fixture = $null
            $target = $null
            try {
                $fixture = New-SyntheticMaterialization
                $target = Join-Path (
                    [System.IO.Path]::GetTempPath()
                ) ('loopplane-link-target-' + [guid]::NewGuid().ToString('N'))
                New-Item -ItemType Directory -Path $target | Out-Null
                $link = Join-Path $fixture.root 'linked-entry'
                if ($env:OS -eq 'Windows_NT') {
                    New-Item -ItemType Junction -Path $link -Target $target | Out-Null
                } else {
                    New-Item -ItemType SymbolicLink -Path $link -Target $target | Out-Null
                }
                try { Assert-MaterializedInputs $fixture.descriptor_path; $ok = $false }
                catch { $ok = ($_.Exception.Message -ceq 'linked_materialization_entry') }
            } finally {
                if ($null -ne $fixture) {
                    Remove-SyntheticMaterialization $fixture.base
                }
                if ($null -ne $target -and (Test-Path -LiteralPath $target)) {
                    Remove-Item -LiteralPath $target -Recurse -Force
                }
            }
        }
        'delivery-reassert-rejects-mutated-input' {
            $fixture = $null
            try {
                $fixture = New-SyntheticMaterialization
                $path = [string]$fixture.descriptor.rootPackageJsonPath
                $info = Get-Item -LiteralPath $path -Force
                $info.IsReadOnly = $false
                [System.IO.File]::AppendAllText($path, 'mutated')
                $info = Get-Item -LiteralPath $path -Force
                $info.IsReadOnly = $true
                try { Assert-MaterializedInputs $fixture.descriptor_path; $ok = $false }
                catch { $ok = ($_.Exception.Message -ceq 'materialized_input_digest_mismatch') }
            } finally {
                if ($null -ne $fixture) {
                    Remove-SyntheticMaterialization $fixture.base
                }
            }
        }
        default {
            Write-PublicFail -Code 'unknown_selftest' -Detail $Case
            exit 2
        }
    }

    if ($ok) {
        Write-Output "SELFTEST_OK $Case"
        exit 0
    }
    Write-PublicFail -Code 'selftest_failed' -Detail $Case
    exit 1
}

function Get-StageBToken {
    $token = [Environment]::GetEnvironmentVariable($script:TokenEnv)
    if ([string]::IsNullOrWhiteSpace($token)) {
        return $null
    }
    return $token
}

function New-DeliveryMaterialization {
    param(
        [Parameter(Mandatory = $true)][string] $DescriptorFile,
        $DeliveryTree,
        $Authority
    )
    $descriptorFile = Get-CanonicalPath $DescriptorFile
    if (Test-PathInside $descriptorFile $script:RepositoryRoot) {
        throw 'descriptor_inside_checkout'
    }
    if (Test-Path -LiteralPath $descriptorFile) {
        throw 'descriptor_path_exists'
    }
    $descriptorParent = Split-Path -Parent $descriptorFile
    if (-not (Test-Path -LiteralPath $descriptorParent -PathType Container)) {
        throw 'descriptor_parent_missing'
    }
    Assert-NoReparseChain $descriptorParent

    $acceptedEntries = Get-DependencyEntries $DeliveryTree
    $deliveryEntries = @(Get-DeliveryEntries $DeliveryTree)
    $objectIds = New-Object System.Collections.Generic.List[string]
    foreach ($entry in $deliveryEntries) {
        [void]$objectIds.Add([string]$entry.sha)
    }
    foreach ($property in $script:AcceptedInputPaths.Keys) {
        [void]$objectIds.Add([string]$acceptedEntries[$property].sha)
    }
    $blobs = Get-GitBlobBatch ($objectIds.ToArray())

    $files = New-Object System.Collections.Generic.List[object]
    foreach ($entry in $deliveryEntries) {
        $bytes = [byte[]]$blobs[[string]$entry.sha]
        [void]$files.Add([pscustomobject]@{
            relative_path = 'reviewed-source/' + [string]$entry.path
            bytes = $bytes
            git_blob_sha = [string]$entry.sha
            role = 'reviewed-source'
        })
    }
    foreach ($property in $script:AcceptedInputPaths.Keys) {
        $entry = $acceptedEntries[$property]
        $bytes = [byte[]]$blobs[[string]$entry.sha]
        [void]$files.Add([pscustomobject]@{
            relative_path = 'accepted-dependencies/' + [string]$entry.path
            bytes = $bytes
            git_blob_sha = [string]$entry.sha
            role = 'accepted-dependency'
        })
    }

    $identities = [ordered]@{
        delivery_bundle_sha256 = Get-TreeInventorySha256 $deliveryEntries
        accepted_root_lock_sha256 = Get-Sha256Bytes (
            [byte[]]$blobs[[string]$acceptedEntries['rootPackageLockPath'].sha]
        )
        accepted_pyinstaller_lock_sha256 = Get-Sha256Bytes (
            [byte[]]$blobs[[string]$acceptedEntries['pyinstallerLockPath'].sha]
        )
    }
    $materializationRoot = Join-Path $descriptorParent (
        'accepted-inputs-' + [guid]::NewGuid().ToString('N')
    )
    try {
        return New-MaterializationDescriptor `
            $descriptorFile `
            $materializationRoot `
            $files.ToArray() `
            $Authority `
            $identities
    } catch {
        if (Test-Path -LiteralPath $materializationRoot) {
            Remove-SyntheticMaterialization $materializationRoot
        }
        throw
    }
}

function Invoke-GitHubJson {
    param(
        [string] $Method = 'GET',
        [string] $Uri,
        [string] $Token
    )
    $headers = @{
        Authorization          = "Bearer $Token"
        Accept                 = 'application/vnd.github+json'
        'X-GitHub-Api-Version' = $script:ApiVersion
        'User-Agent'           = 'loopplane-verify-desktop-stage-b'
    }
    try {
        # No redirect following via Invoke-RestMethod default is fine; keep timeout bounded.
        return Invoke-RestMethod -Method $Method -Uri $Uri -Headers $headers -TimeoutSec 15
    } catch {
        # Redact any accidental header echo from exception messages.
        Write-PublicFail -Code 'github_http_error'
        exit 1
    }
}

function Get-ApprovedDelivery {
    param([hashtable] $Locators, [string] $Token, [string] $AllowSelfApprovalRaw)
    $base = "https://api.github.com/repos/$($Locators.Owner)/$($Locators.Repository)"
    $pull = "$base/pulls/$($Locators.PullNumber)"
    $commitSha = [string]$Locators.DeliveryCommitSha

    $pr = Invoke-GitHubJson -Uri $pull -Token $Token
    $review = Invoke-GitHubJson -Uri "$pull/reviews/$($Locators.DeliveryReviewId)" -Token $Token
    Assert-ReviewAccepted -Review $review -ExpectedCommit $commitSha `
        -ExpectedApprover $Locators.ExpectedApprover -PrAuthor ([string]$pr.user.login) `
        -AllowSelfApprovalRaw $AllowSelfApprovalRaw

    $commit = Invoke-GitHubJson -Uri "$base/git/commits/$commitSha" -Token $Token
    $treeSha = [string]$commit.tree.sha
    $tree = Invoke-GitHubJson -Uri "$base/git/trees/${treeSha}?recursive=1" -Token $Token
    Assert-TreeComplete $tree
    return [pscustomobject]@{ TreeSha = $treeSha; Tree = $tree }
}

function Invoke-LiveMode {
    $token = Get-StageBToken
    if ($null -eq $token) {
        Write-PublicFail -Code 'missing_token'
        exit 1
    }

    $locators = @{
        Owner             = $Owner
        Repository        = $Repository
        PullNumber        = [string]$PullNumber
        ExpectedApprover  = $ExpectedApprover
        DeliveryReviewId  = $DeliveryReviewId
        DeliveryCommitSha = $DeliveryCommitSha
    }
    if (-not (Test-LocatorsPresent $locators)) {
        Write-PublicFail -Code 'missing_locators'
        exit 1
    }

    try {
        $approved = Get-ApprovedDelivery $locators $token $AllowSelfApproval
    } catch {
        Write-PublicFail -Code $_.Exception.Message
        exit 1
    }
    $authority = New-DeliveryAuthority $DeliveryReviewId $DeliveryCommitSha $approved.TreeSha

    if ($MaterializeAcceptedInputs) {
        try {
            New-DeliveryMaterialization $DescriptorPath $approved.Tree $authority | Out-Null
            Write-Output (
                'DELIVERY_MATERIALIZED descriptor_sha256=' +
                (Get-Sha256File (Get-CanonicalPath $DescriptorPath))
            )
            exit 0
        } catch {
            Write-PublicFail -Code 'delivery_materialization_failed'
            exit 1
        }
    }

    # Identity-only output is comparison data and cannot authorize a build.
    $descriptor = [ordered]@{
        schema_version = 2
        mode = 'delivery-identity-only'
        authority = $authority
    }
    $descriptor | ConvertTo-Json -Depth 4 -Compress | Write-Output
    exit 0
}

# --- main ---
if ($SelfTest) {
    Invoke-SelfTest -Case $SelfTest
}

if (-not [string]::IsNullOrWhiteSpace($AssertMaterializedInputs)) {
    try {
        Assert-MaterializedInputs $AssertMaterializedInputs | Out-Null
        Write-Output 'MATERIALIZED_INPUTS_OK'
        exit 0
    } catch {
        Write-PublicFail -Code 'materialized_inputs_invalid'
        exit 1
    }
}

if (-not $Mode) {
    Write-PublicFail -Code 'mode_required'
    exit 2
}
if ($MaterializeAcceptedInputs -and [string]::IsNullOrWhiteSpace($DescriptorPath)) {
    Write-PublicFail -Code 'materialization_requires_delivery_descriptor'
    exit 2
}

Invoke-LiveMode
