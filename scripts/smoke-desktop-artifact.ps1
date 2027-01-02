#Requires -Version 5.1
<#
.SYNOPSIS
  對已複製到 checkout 外的 Windows Desktop artifact 執行 UI Automation smoke。

.DESCRIPTION
  只使用 Windows 內建 UIAutomationClient/UIAutomationTypes，並以固定的
  Name/ControlType 配對操作一般可見控制項。T090 前不得對真實 artifact 執行。
#>
[CmdletBinding()]
param(
    [string] $AppExecutable,
    [string] $ScratchRoot,
    [string] $EvidencePath,

    [ValidateSet(
        'happy',
        'missing-sidecar',
        'corrupt-sidecar',
        'incompatible-sidecar',
        'all'
    )]
    [string] $Scenario = 'happy',

    [string] $SelfTest
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$script:CheckoutRoot = [System.IO.Path]::GetFullPath(
    (Join-Path $PSScriptRoot '..')
).TrimEnd([char[]]@('\', '/'))
$script:ForbiddenEnvironment = @(
    'PYTHONPATH',
    'NODE_PATH',
    'LOOPPLANE_STAGE_B_GITHUB_TOKEN',
    'GH_TOKEN',
    'GITHUB_TOKEN'
)
$script:SupportedScenarios = @(
    'happy',
    'missing-sidecar',
    'corrupt-sidecar',
    'incompatible-sidecar'
)
$script:LeftoverProcessNames = @()
$script:SmokePrompt = 'loopplane packaged smoke'
# What a packaged sidecar has to be able to load (078).
$script:ExpectedProviders = @(
    'anthropic',
    'openai',
    'gemini',
    'openrouter',
    'ollama'
)

Add-Type -TypeDefinition @'
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;

public static class LoopPlaneSmokeWindow
{
    [DllImport("user32.dll")]
    public static extern bool SetForegroundWindow(IntPtr window);
}

// Observation runs inside the fixed acceptance deadline, so it must cost
// microseconds: Win32_Process/Get-NetTCPConnection each cost ~1-3s per sample
// on a loaded desktop and would measure the harness instead of the artifact.
public static class LoopPlaneSmokeProcessTable
{
    private const uint TH32CS_SNAPPROCESS = 0x00000002;

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Ansi)]
    private struct PROCESSENTRY32
    {
        public uint dwSize;
        public uint cntUsage;
        public uint th32ProcessID;
        public IntPtr th32DefaultHeapID;
        public uint th32ModuleID;
        public uint cntThreads;
        public uint th32ParentProcessID;
        public int pcPriClassBase;
        public uint dwFlags;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 260)]
        public string szExeFile;
    }

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern IntPtr CreateToolhelp32Snapshot(uint flags, uint processId);

    [DllImport("kernel32.dll", SetLastError = true, CharSet = CharSet.Ansi)]
    private static extern bool Process32First(IntPtr snapshot, ref PROCESSENTRY32 entry);

    [DllImport("kernel32.dll", SetLastError = true, CharSet = CharSet.Ansi)]
    private static extern bool Process32Next(IntPtr snapshot, ref PROCESSENTRY32 entry);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool CloseHandle(IntPtr handle);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern IntPtr OpenProcess(uint access, bool inherit, uint processId);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool GetProcessTimes(
        IntPtr process, out long created, out long exited, out long kernel, out long user);

    /// <summary>When the process started, or 0 when that cannot be read.</summary>
    public static long StartTime(int processId)
    {
        IntPtr process = OpenProcess(0x1000, false, (uint)processId);
        if (process == IntPtr.Zero)
        {
            return 0;
        }
        try
        {
            long created, exited, kernel, user;
            return GetProcessTimes(process, out created, out exited, out kernel, out user)
                ? created
                : 0;
        }
        finally
        {
            CloseHandle(process);
        }
    }

    /// <summary>Flat [childPid, parentPid, ...] pairs for every visible process.</summary>
    public static int[] ParentPairs()
    {
        List<int> pairs = new List<int>();
        IntPtr snapshot = CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0);
        if (snapshot == IntPtr.Zero || snapshot == new IntPtr(-1))
        {
            throw new InvalidOperationException("process_snapshot_failed");
        }
        try
        {
            PROCESSENTRY32 entry = new PROCESSENTRY32();
            entry.dwSize = (uint)Marshal.SizeOf(typeof(PROCESSENTRY32));
            if (Process32First(snapshot, ref entry))
            {
                do
                {
                    pairs.Add((int)entry.th32ProcessID);
                    pairs.Add((int)entry.th32ParentProcessID);
                }
                while (Process32Next(snapshot, ref entry));
            }
        }
        finally
        {
            CloseHandle(snapshot);
        }
        return pairs.ToArray();
    }
}

public static class LoopPlaneSmokeTcpTable
{
    private const int AF_INET = 2;
    private const int AF_INET6 = 23;
    private const int TCP_TABLE_OWNER_PID_LISTENER = 3;
    private const uint NO_ERROR = 0;
    private const uint ERROR_NOT_SUPPORTED = 50;
    private const uint ERROR_INSUFFICIENT_BUFFER = 122;
    private const int IPV4_ROW_BYTES = 24;
    private const int IPV4_PID_OFFSET = 20;
    private const int IPV6_ROW_BYTES = 56;
    private const int IPV6_PID_OFFSET = 52;

    [DllImport("iphlpapi.dll", SetLastError = true)]
    private static extern uint GetExtendedTcpTable(
        IntPtr table,
        ref int size,
        bool order,
        int addressFamily,
        int tableClass,
        int reserved);

    /// <summary>Owning process IDs of every local TCP listener (IPv4 and IPv6).</summary>
    public static int[] ListenerProcessIds()
    {
        List<int> owners = new List<int>();
        Collect(AF_INET, IPV4_ROW_BYTES, IPV4_PID_OFFSET, owners);
        Collect(AF_INET6, IPV6_ROW_BYTES, IPV6_PID_OFFSET, owners);
        return owners.ToArray();
    }

    private static void Collect(int family, int rowBytes, int pidOffset, List<int> owners)
    {
        // The listener table can grow between sizing and reading; bound the retries.
        for (int attempt = 0; attempt < 4; attempt += 1)
        {
            int size = 0;
            uint status = GetExtendedTcpTable(
                IntPtr.Zero, ref size, false, family, TCP_TABLE_OWNER_PID_LISTENER, 0);
            if (status == ERROR_NOT_SUPPORTED)
            {
                return;
            }
            if (status != NO_ERROR && status != ERROR_INSUFFICIENT_BUFFER)
            {
                throw new InvalidOperationException("tcp_listener_table_failed");
            }
            if (size <= 0)
            {
                return;
            }
            IntPtr buffer = Marshal.AllocHGlobal(size);
            try
            {
                status = GetExtendedTcpTable(
                    buffer, ref size, false, family, TCP_TABLE_OWNER_PID_LISTENER, 0);
                if (status == ERROR_NOT_SUPPORTED)
                {
                    return;
                }
                if (status == ERROR_INSUFFICIENT_BUFFER)
                {
                    continue;
                }
                if (status != NO_ERROR)
                {
                    throw new InvalidOperationException("tcp_listener_table_failed");
                }
                int count = Marshal.ReadInt32(buffer);
                for (int index = 0; index < count; index += 1)
                {
                    IntPtr row = new IntPtr(buffer.ToInt64() + 4 + ((long)index * rowBytes));
                    owners.Add(Marshal.ReadInt32(row, pidOffset));
                }
                return;
            }
            finally
            {
                Marshal.FreeHGlobal(buffer);
            }
        }
        throw new InvalidOperationException("tcp_listener_table_failed");
    }
}
'@

function Get-CanonicalPath {
    param([Parameter(Mandatory = $true)][string] $Path)

    if ([string]::IsNullOrWhiteSpace($Path)) {
        throw 'path_required'
    }
    return [System.IO.Path]::GetFullPath($Path).TrimEnd([char[]]@('\', '/'))
}

function Get-Sha256File {
    param([Parameter(Mandatory = $true)][string] $Path)

    # Hash with .NET rather than Get-FileHash, which has to be resolved from
    # Microsoft.PowerShell.Utility at call time and is not available on every runner.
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
    $rootPrefix = $rootPath + [System.IO.Path]::DirectorySeparatorChar
    return $candidatePath.StartsWith($rootPrefix, $comparison)
}

function Assert-NoReparseChain {
    param([Parameter(Mandatory = $true)][string] $Path)

    $current = Get-CanonicalPath $Path
    while ($true) {
        if (Test-Path -LiteralPath $current) {
            $item = Get-Item -LiteralPath $current -Force
            if (($item.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) {
                throw 'linked_layout_entry'
            }
        }
        $parent = Split-Path -Parent $current
        if ([string]::IsNullOrEmpty($parent) -or $parent -eq $current) {
            break
        }
        $current = $parent
    }
}

function Assert-ExternalLayout {
    param(
        [Parameter(Mandatory = $true)][string] $Executable,
        [Parameter(Mandatory = $true)][string] $Scratch,
        [Parameter(Mandatory = $true)][string] $Evidence,
        [Parameter(Mandatory = $true)][string] $GeneratedProfile,
        [Parameter(Mandatory = $true)][string] $CurrentDirectory
    )

    foreach ($candidate in @(
        $Executable,
        $Scratch,
        $Evidence,
        $GeneratedProfile,
        $CurrentDirectory
    )) {
        Assert-NoReparseChain $candidate
    }
    foreach ($candidate in @($Executable, $Scratch, $Evidence, $GeneratedProfile)) {
        if (Test-PathInside -Candidate $candidate -Root $script:CheckoutRoot) {
            throw 'checkout_path_forbidden'
        }
    }
    if (Test-PathInside -Candidate $CurrentDirectory -Root $script:CheckoutRoot) {
        throw 'checkout_cwd_forbidden'
    }
}

function Clear-AmbientBuildEnvironment {
    foreach ($name in $script:ForbiddenEnvironment) {
        [Environment]::SetEnvironmentVariable($name, $null, 'Process')
        Remove-Item -LiteralPath ("Env:" + $name) -ErrorAction SilentlyContinue
    }
}

function Assert-FailsWith {
    param(
        [Parameter(Mandatory = $true)][scriptblock] $Action,
        [Parameter(Mandatory = $true)][string] $Code
    )

    try {
        & $Action
        throw 'selftest_expected_failure'
    } catch {
        if ($_.Exception.Message -cne $Code) {
            throw
        }
    }
}

function Get-ScenarioProfile {
    param(
        [Parameter(Mandatory = $true)][string] $Root,
        [Parameter(Mandatory = $true)][string] $SmokeScenario
    )

    if ($script:SupportedScenarios -cnotcontains $SmokeScenario) {
        throw 'scenario_invalid'
    }
    return Get-CanonicalPath (Join-Path $Root ('profile-' + $SmokeScenario))
}

function Restore-CopiedSidecar {
    param(
        [Parameter(Mandatory = $true)][string] $SidecarPath,
        [Parameter(Mandatory = $true)][string] $BackupPath
    )

    if (-not (Test-Path -LiteralPath $BackupPath -PathType Leaf)) {
        throw 'sidecar_backup_missing'
    }
    if (Test-Path -LiteralPath $SidecarPath) {
        Remove-Item -LiteralPath $SidecarPath -Force
    }
    Move-Item -LiteralPath $BackupPath -Destination $SidecarPath
    if (-not (Test-Path -LiteralPath $SidecarPath -PathType Leaf)) {
        throw 'sidecar_restore_failed'
    }
}

function Get-ProfileInventory {
    param([Parameter(Mandatory = $true)][string] $Root)

    $canonicalRoot = Get-CanonicalPath $Root
    if (-not (Test-Path -LiteralPath $canonicalRoot -PathType Container)) {
        throw 'profile_inventory_root_missing'
    }
    $entries = New-Object System.Collections.Generic.List[string]
    foreach ($item in Get-ChildItem -LiteralPath $canonicalRoot -Force -Recurse) {
        $relative = $item.FullName.Substring($canonicalRoot.Length).TrimStart('\', '/')
        $kind = if ($item.PSIsContainer) { 'd' } else { 'f' }
        $digest = if ($item.PSIsContainer) {
            '-'
        } else {
            Get-Sha256File $item.FullName
        }
        $entries.Add($kind + ':' + $relative.Replace('\', '/') + ':' + $digest)
    }
    return [string[]]($entries | Sort-Object)
}

function Test-InventoryEqual {
    param(
        [AllowEmptyCollection()][string[]] $Before = @(),
        [AllowEmptyCollection()][string[]] $After = @()
    )

    $beforeValues = [System.Collections.Generic.List[string]]::new()
    foreach ($value in @($Before)) {
        $beforeValues.Add([string]$value)
    }
    $afterValues = [System.Collections.Generic.List[string]]::new()
    foreach ($value in @($After)) {
        $afterValues.Add([string]$value)
    }
    if ($beforeValues.Count -ne $afterValues.Count) {
        return $false
    }
    return [System.Linq.Enumerable]::SequenceEqual($beforeValues, $afterValues)
}

# 0 means unknown: the process has ended, refuses the question, or this is not Windows.
function Get-ProcessStartTime {
    param([Parameter(Mandatory = $true)][int] $ProcessId)

    try {
        return [LoopPlaneSmokeProcessTable]::StartTime($ProcessId)
    } catch {
        return [long]0
    }
}

# Windows gives the id of an ended process to a new one, and a process keeps the id of its
# parent after that parent ended. So an id alone can name a process that is not the app's.
# An unknown time never clears a process.
function Test-StartedBefore {
    param([long] $ChildStart, [long] $ParentStart)

    return $ChildStart -ne 0 -and $ParentStart -ne 0 -and $ChildStart -lt $ParentStart
}

function Get-DescendantProcessIds {
    param(
        [Parameter(Mandatory = $true)][int] $RootProcessId,
        [long] $RootStartTime = 0
    )

    $descendants = New-Object System.Collections.Generic.HashSet[int]
    $pending = New-Object System.Collections.Generic.Queue[int]
    [void]$pending.Enqueue($RootProcessId)
    $startTimes = @{ $RootProcessId = $RootStartTime }
    $pairs = [LoopPlaneSmokeProcessTable]::ParentPairs()
    while ($pending.Count -gt 0) {
        $parentId = $pending.Dequeue()
        for ($index = 0; $index -lt $pairs.Length; $index += 2) {
            if ([int]$pairs[$index + 1] -ne $parentId) {
                continue
            }
            $childId = [int]$pairs[$index]
            $childStart = Get-ProcessStartTime $childId
            if (Test-StartedBefore -ChildStart $childStart -ParentStart $startTimes[$parentId]) {
                continue
            }
            if ($descendants.Add($childId)) {
                $startTimes[$childId] = $childStart
                $pending.Enqueue($childId)
            }
        }
    }
    return [int[]]$descendants
}

# The names of the observed processes that still run. With a known start time, an id that now
# belongs to a later process does not count.
function Get-LeftoverProcessNames {
    param(
        [AllowEmptyCollection()][int[]] $ObservedProcessIds = @(),
        [hashtable] $StartTimes = @{}
    )

    foreach ($processId in $ObservedProcessIds) {
        $process = Get-Process -Id $processId -ErrorAction SilentlyContinue
        if ($null -eq $process) {
            continue
        }
        $observedStart = [long]$StartTimes[$processId]
        $currentStart = Get-ProcessStartTime $processId
        if (
            $observedStart -ne 0 -and
            $currentStart -ne 0 -and
            $observedStart -ne $currentStart
        ) {
            continue
        }
        $name = [string]$process.ProcessName
        if ($name -cmatch '\A[A-Za-z0-9._-]{1,64}\z') { $name } else { 'unnamed' }
    }
}

function Test-LoopPlaneOrphanProcess {
    param(
        [AllowEmptyCollection()][int[]] $ObservedProcessIds = @(),
        [hashtable] $StartTimes = @{}
    )

    return @(
        Get-LeftoverProcessNames `
            -ObservedProcessIds $ObservedProcessIds `
            -StartTimes $StartTimes
    ).Count -gt 0
}

function Test-LocalTcpListener {
    param([AllowEmptyCollection()][int[]] $ObservedProcessIds = @())

    $ids = @($ObservedProcessIds | Select-Object -Unique)
    if ($ids.Count -eq 0) {
        return $false
    }
    foreach ($owner in [LoopPlaneSmokeTcpTable]::ListenerProcessIds()) {
        if ($ids -contains [int]$owner) {
            return $true
        }
    }
    return $false
}

function Start-ProcessNetworkObservation {
    param(
        [Parameter(Mandatory = $true)][System.Diagnostics.Process] $Process,
        [Parameter(Mandatory = $true)] $ObservedProcessIds,
        [scriptblock] $DiscoverDescendants,
        [scriptblock] $DetectListener,
        [scriptblock] $DetectOrphan
    )

    $observation = [pscustomobject]@{
        RootProcessId = [int]$Process.Id
        ObservedProcessIds = $ObservedProcessIds
        StartTimes = @{ [int]$Process.Id = (Get-ProcessStartTime $Process.Id) }
        ListenerObserved = $false
        Samples = 0
        DiscoverDescendants = $DiscoverDescendants
        DetectListener = $DetectListener
        DetectOrphan = $DetectOrphan
    }
    Update-ProcessNetworkObservation -Observation $observation
    return $observation
}

function Update-ProcessNetworkObservation {
    param([Parameter(Mandatory = $true)] $Observation)

    $rootId = [int]$Observation.RootProcessId
    $currentIds = @($rootId)
    try {
        if ($null -ne $Observation.DiscoverDescendants) {
            $currentIds += @(& $Observation.DiscoverDescendants $rootId)
        } else {
            $currentIds += @(
                Get-DescendantProcessIds `
                    -RootProcessId $rootId `
                    -RootStartTime $Observation.StartTimes[$rootId]
            )
        }
    } catch {
        # Process exit races are resolved by the accumulated ID set below.
    }
    foreach ($processId in $currentIds) {
        [void]$Observation.ObservedProcessIds.Add([int]$processId)
        if ([int]$processId -ne $rootId) {
            # An id seen again as a descendant is a new process when the old one has ended.
            $startTime = Get-ProcessStartTime $processId
            if ($startTime -ne 0) {
                $Observation.StartTimes[[int]$processId] = $startTime
            }
        }
    }
    $listenerDetected = if ($null -ne $Observation.DetectListener) {
        & $Observation.DetectListener ([int[]]$Observation.ObservedProcessIds)
    } else {
        Test-LocalTcpListener -ObservedProcessIds ([int[]]$Observation.ObservedProcessIds)
    }
    if ($listenerDetected) {
        $Observation.ListenerObserved = $true
    }
    $Observation.Samples = [int]$Observation.Samples + 1
}

# Observes for a moment after the close, then gives processes that are still ending until
# $LeftoverMilliseconds. What runs after that is left over. With 0, for a run that failed while
# the app was open, nothing is waited for or named.
function Stop-ProcessNetworkObservation {
    param(
        [Parameter(Mandatory = $true)] $Observation,
        [int] $PostCloseMilliseconds = 500,
        [int] $LeftoverMilliseconds = 5000
    )

    $closed = [datetime]::UtcNow
    $deadline = $closed.AddMilliseconds($PostCloseMilliseconds)
    do {
        Update-ProcessNetworkObservation -Observation $Observation
        if ([datetime]::UtcNow -lt $deadline) {
            Start-Sleep -Milliseconds 50
        }
    } while ([datetime]::UtcNow -lt $deadline)

    $leftoverDeadline = $closed.AddMilliseconds($LeftoverMilliseconds)
    while ($true) {
        $orphanDetected = if ($null -ne $Observation.DetectOrphan) {
            & $Observation.DetectOrphan ([int[]]$Observation.ObservedProcessIds)
        } else {
            $leftover = @(
                Get-LeftoverProcessNames `
                    -ObservedProcessIds ([int[]]$Observation.ObservedProcessIds) `
                    -StartTimes $Observation.StartTimes
            )
            $leftover.Count -gt 0
        }
        if (-not $orphanDetected -or [datetime]::UtcNow -ge $leftoverDeadline) {
            break
        }
        Start-Sleep -Milliseconds 50
        Update-ProcessNetworkObservation -Observation $Observation
    }
    if ($orphanDetected -and $LeftoverMilliseconds -gt 0 -and $null -eq $Observation.DetectOrphan) {
        $script:LeftoverProcessNames += $leftover
    }
    return [ordered]@{
        samples = [int]$Observation.Samples
        listener = [bool]$Observation.ListenerObserved
        orphan = [bool]$orphanDetected
        exit_wait_ms = [int]([datetime]::UtcNow - $closed).TotalMilliseconds
    }
}

function Wait-ObservedProcessExit {
    param(
        [Parameter(Mandatory = $true)][System.Diagnostics.Process] $Process,
        [Parameter(Mandatory = $true)] $Observation,
        [Parameter(Mandatory = $true)][datetime] $Deadline
    )

    while ([datetime]::UtcNow -lt $Deadline) {
        Update-ProcessNetworkObservation -Observation $Observation
        if ($Process.HasExited) {
            return $true
        }
        Start-Sleep -Milliseconds 50
    }
    Update-ProcessNetworkObservation -Observation $Observation
    return $Process.HasExited
}

function Test-SidecarRestoreSelfTest {
    param([Parameter(Mandatory = $true)][string] $Variant)

    $root = Join-Path `
        ([System.IO.Path]::GetTempPath()) `
        ('loopplane-078-sidecar-selftest-' + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $root | Out-Null
    $sidecar = Join-Path $root 'loopplane-sidecar.exe'
    $backup = Join-Path $root 'loopplane-sidecar.accepted.exe'
    $accepted = [byte[]](1, 2, 3, 4, 5)
    try {
        [System.IO.File]::WriteAllBytes($sidecar, $accepted)
        Move-Item -LiteralPath $sidecar -Destination $backup
        if ($Variant -eq 'corrupt-sidecar') {
            [System.IO.File]::WriteAllBytes($sidecar, [byte[]](9, 8, 7))
        } elseif ($Variant -eq 'incompatible-sidecar') {
            New-IncompatibleSidecar -Path $sidecar
        }
        Restore-CopiedSidecar -SidecarPath $sidecar -BackupPath $backup
        $restored = [System.IO.File]::ReadAllBytes($sidecar)
        if ([System.Convert]::ToBase64String($restored) -cne `
            [System.Convert]::ToBase64String($accepted)) {
            throw 'sidecar_restore_bytes_changed'
        }
    } finally {
        Remove-Item -LiteralPath $root -Recurse -Force -ErrorAction SilentlyContinue
    }
}

function Test-DiagnosticEvidenceBounded {
    $sample = [ordered]@{
        scenario = 'missing-sidecar'
        state = 'diagnosed'
        elapsed_ms = 9999
        orphan = (Test-LoopPlaneOrphanProcess -ObservedProcessIds @())
        listener = (Test-LocalTcpListener -ObservedProcessIds @())
    }
    $json = $sample | ConvertTo-Json -Compress
    if ([System.Text.Encoding]::UTF8.GetByteCount($json) -gt 65536) {
        throw 'diagnostic_evidence_too_large'
    }
    if ($json -match '(?i)(exception|path|message)') {
        throw 'diagnostic_evidence_disclosure'
    }
}

function Test-RuntimeDiagnosticText {
    param([string] $Text)

    return (
        -not [string]::IsNullOrWhiteSpace($Text) -and
        $Text -notmatch '(?i)^no runtime diagnostic\.?$'
    )
}

# The list has to hold the conversation of the first start, which is named after its first
# message. Any other text, such as "Loading conversations", is no history.
function Test-RestartHistoryText {
    param([string] $Text)

    return $Text -cmatch [regex]::Escape($script:SmokePrompt)
}

# Says why a run failed in what may be printed: this script's own code, or only the type
# of any other error, whose message can hold a private path. The line numbers tell which
# call failed, innermost first.
function Get-SmokeFailureReason {
    param([Parameter(Mandatory = $true)] $ErrorRecord)

    $thrown = $ErrorRecord.TargetObject
    $reason = if ($thrown -is [string] -and $thrown -cmatch '^[a-z][a-z0-9_]*$') {
        $thrown
    } else {
        $ErrorRecord.Exception.GetBaseException().GetType().Name
    }
    $lines = @(
        $ErrorRecord.ScriptStackTrace -split "`n" |
            ForEach-Object { if ($_ -match '(\d+)\s*$') { $Matches[1] } }
    )
    # Also for another reason: a leftover process can cause one, such as a locked file.
    $processes = if ($script:LeftoverProcessNames) {
        ' processes=' + (($script:LeftoverProcessNames | Sort-Object -Unique) -join ',')
    }
    return 'reason=' + $reason + $processes + ' lines=' + ($lines -join ',')
}

function Assert-SmokeFailureReason {
    param(
        [Parameter(Mandatory = $true)][scriptblock] $Action,
        [Parameter(Mandatory = $true)][string] $Expected
    )

    $said = ''
    try {
        & $Action
    } catch {
        $said = Get-SmokeFailureReason $_
    }
    if ($said -cnotmatch ('^reason=' + $Expected + ' lines=\d+(,\d+)+$')) {
        throw 'failure_reason_wrong'
    }
}

function Assert-ProviderSdkRefusal {
    param(
        [Parameter(Mandatory = $true)] $Run,
        [Parameter(Mandatory = $true)][AllowEmptyString()][string] $Expected
    )

    if ((Get-ProviderSdkRefusal $Run) -cne $Expected) {
        throw 'provider_sdk_judgement_wrong'
    }
}

function New-ProviderSdkSelfTestRun {
    param(
        [string] $Output = '',
        [int] $ExitCode = 0,
        [bool] $TimedOut = $false
    )

    return [pscustomobject]@{
        TimedOut = $TimedOut
        ExitCode = $ExitCode
        Output = $Output
    }
}

function Invoke-ProviderSdkSelfTestProgram {
    param(
        [Parameter(Mandatory = $true)][string] $Command,
        [Parameter(Mandatory = $true)][int] $TimeoutMilliseconds
    )

    # This PowerShell itself: harmless, on every platform, and with no child.
    $startInfo = New-Object System.Diagnostics.ProcessStartInfo
    $startInfo.FileName = (Get-Process -Id $PID).Path
    $startInfo.Arguments = '-NoProfile -NonInteractive -Command "' + $Command + '"'
    return Invoke-BoundedProcess `
        -StartInfo $startInfo `
        -TimeoutMilliseconds $TimeoutMilliseconds
}

function Invoke-PathSelfTest {
    param([Parameter(Mandatory = $true)][string] $Case)

    $externalRoot = Get-CanonicalPath ([System.IO.Path]::GetTempPath())
    $externalExecutable = Join-Path $externalRoot 'LoopPlane-selftest.exe'
    $externalScratch = Join-Path $externalRoot 'loopplane-smoke-selftest-scratch'
    $externalEvidence = Join-Path $externalRoot 'loopplane-smoke-selftest.json'
    $externalProfile = Join-Path $externalScratch 'profile-happy'
    $externalCwd = [System.IO.Directory]::GetCurrentDirectory()

    switch ($Case) {
        'external-cwd-accepted' {
            Assert-ExternalLayout `
                -Executable $externalExecutable `
                -Scratch $externalScratch `
                -Evidence $externalEvidence `
                -GeneratedProfile $externalProfile `
                -CurrentDirectory $externalCwd
        }
        'reject-checkout-executable' {
            Assert-FailsWith -Code 'checkout_path_forbidden' -Action {
                Assert-ExternalLayout `
                    -Executable (Join-Path $script:CheckoutRoot 'LoopPlane.exe') `
                    -Scratch $externalScratch `
                    -Evidence $externalEvidence `
                    -GeneratedProfile $externalProfile `
                    -CurrentDirectory $externalCwd
            }
        }
        'reject-checkout-scratch' {
            Assert-FailsWith -Code 'checkout_path_forbidden' -Action {
                Assert-ExternalLayout `
                    -Executable $externalExecutable `
                    -Scratch (Join-Path $script:CheckoutRoot 'scratch') `
                    -Evidence $externalEvidence `
                    -GeneratedProfile $externalProfile `
                    -CurrentDirectory $externalCwd
            }
        }
        'reject-checkout-evidence' {
            Assert-FailsWith -Code 'checkout_path_forbidden' -Action {
                Assert-ExternalLayout `
                    -Executable $externalExecutable `
                    -Scratch $externalScratch `
                    -Evidence (Join-Path $script:CheckoutRoot 'evidence.json') `
                    -GeneratedProfile $externalProfile `
                    -CurrentDirectory $externalCwd
            }
        }
        'reject-checkout-profile' {
            Assert-FailsWith -Code 'checkout_path_forbidden' -Action {
                Assert-ExternalLayout `
                    -Executable $externalExecutable `
                    -Scratch $externalScratch `
                    -Evidence $externalEvidence `
                    -GeneratedProfile (Join-Path $script:CheckoutRoot 'profile') `
                    -CurrentDirectory $externalCwd
            }
        }
        'reject-checkout-cwd' {
            Assert-FailsWith -Code 'checkout_cwd_forbidden' -Action {
                Assert-ExternalLayout `
                    -Executable $externalExecutable `
                    -Scratch $externalScratch `
                    -Evidence $externalEvidence `
                    -GeneratedProfile $externalProfile `
                    -CurrentDirectory $script:CheckoutRoot
            }
        }
        'reject-reparse-layout' {
            $reparseRoot = Join-Path `
                $externalRoot `
                ('loopplane-078-reparse-' + [guid]::NewGuid().ToString('N'))
            New-Item -ItemType Directory -Path $reparseRoot | Out-Null
            try {
                $linkedScratch = Join-Path $reparseRoot 'linked-scratch'
                New-Item `
                    -ItemType Junction `
                    -Path $linkedScratch `
                    -Target $externalRoot | Out-Null
                Assert-FailsWith -Code 'linked_layout_entry' -Action {
                    Assert-ExternalLayout `
                        -Executable $externalExecutable `
                        -Scratch $linkedScratch `
                        -Evidence $externalEvidence `
                        -GeneratedProfile (Join-Path $linkedScratch 'profile-happy') `
                        -CurrentDirectory $externalCwd
                }
            } finally {
                Remove-Item `
                    -LiteralPath $reparseRoot `
                    -Recurse `
                    -Force `
                    -ErrorAction SilentlyContinue
            }
        }
        'python-node-path-cleared' {
            Clear-AmbientBuildEnvironment
            if ($null -ne [Environment]::GetEnvironmentVariable('PYTHONPATH')) {
                throw 'pythonpath_not_cleared'
            }
            if ($null -ne [Environment]::GetEnvironmentVariable('NODE_PATH')) {
                throw 'node_path_not_cleared'
            }
        }
        'scenario-set-declared' {
            if (($script:SupportedScenarios -join ',') -cne `
                'happy,missing-sidecar,corrupt-sidecar,incompatible-sidecar') {
                throw 'scenario_set_invalid'
            }
        }
        'missing-sidecar-restored' {
            Test-SidecarRestoreSelfTest 'missing-sidecar'
        }
        'corrupt-sidecar-restored' {
            Test-SidecarRestoreSelfTest 'corrupt-sidecar'
        }
        'incompatible-sidecar-restored' {
            Test-SidecarRestoreSelfTest 'incompatible-sidecar'
        }
        'all-scenarios-use-fresh-profiles' {
            $profiles = @(
                $script:SupportedScenarios |
                    ForEach-Object { Get-ScenarioProfile $externalScratch $_ }
            )
            if (($profiles | Select-Object -Unique).Count -ne 4) {
                throw 'scenario_profiles_not_unique'
            }
            foreach ($profile in $profiles) {
                if (-not (Test-PathInside -Candidate $profile -Root $externalScratch)) {
                    throw 'scenario_profile_outside_scratch'
                }
            }
        }
        'diagnostic-evidence-bounded' {
            Test-DiagnosticEvidenceBounded
        }
        'runtime-diagnostic-placeholder-rejected' {
            if (Test-RuntimeDiagnosticText 'No runtime diagnostic.') {
                throw 'runtime_diagnostic_placeholder_accepted'
            }
        }
        'runtime-diagnostic-failure-accepted' {
            if (-not (Test-RuntimeDiagnosticText 'The local runtime is unavailable.')) {
                throw 'runtime_diagnostic_failure_rejected'
            }
        }
        'restart-history-placeholder-rejected' {
            foreach ($placeholder in @('', 'Loading conversations', 'No conversations yet')) {
                if (Test-RestartHistoryText $placeholder) {
                    throw 'restart_history_placeholder_accepted'
                }
            }
        }
        'restart-history-session-accepted' {
            if (-not (Test-RestartHistoryText "Today`nloopplane packaged smoke")) {
                throw 'restart_history_session_rejected'
            }
        }
        'failure-reason-names-own-code' {
            Assert-SmokeFailureReason -Expected 'path_required' -Action {
                throw 'path_required'
            }
        }
        'failure-reason-hides-other-messages' {
            Assert-SmokeFailureReason -Expected 'FileNotFoundException' -Action {
                [void][System.IO.File]::ReadAllText(
                    (Join-Path $externalRoot 'loopplane-smoke-missing.txt')
                )
            }
            Assert-SmokeFailureReason -Expected 'RuntimeException' -Action {
                throw 'refused: C:\private\folder'
            }
        }
        'profile-inventory-detects-mutation' {
            $profile = Join-Path `
                $externalRoot `
                ('loopplane-078-profile-inventory-' + [guid]::NewGuid().ToString('N'))
            New-Item -ItemType Directory -Path $profile | Out-Null
            try {
                $before = Get-ProfileInventory $profile
                [System.IO.File]::WriteAllText((Join-Path $profile 'changed.txt'), 'changed')
                $after = Get-ProfileInventory $profile
                if (Test-InventoryEqual -Before $before -After $after) {
                    throw 'profile_inventory_mutation_missed'
                }
            } finally {
                Remove-Item -LiteralPath $profile -Recurse -Force -ErrorAction SilentlyContinue
            }
        }
        'orphan-observation-detects-process' {
            $currentId = [int]$PID
            if (-not (Test-LoopPlaneOrphanProcess -ObservedProcessIds @($currentId))) {
                throw 'orphan_process_observation_missed'
            }
        }
        'orphan-observation-names-a-leftover-process' {
            $program = Start-Process -FilePath 'powershell.exe' -WindowStyle Hidden -PassThru `
                -ArgumentList '-NoProfile', '-Command', 'Start-Sleep 60'
            try {
                $observation = Start-ProcessNetworkObservation `
                    -Process $program `
                    -ObservedProcessIds (
                        New-Object System.Collections.Generic.HashSet[int]
                    )
                $null = Stop-ProcessNetworkObservation `
                    -Observation $observation `
                    -PostCloseMilliseconds 0 `
                    -LeftoverMilliseconds 0
                if ($script:LeftoverProcessNames) {
                    throw 'open_app_named'
                }
                $result = Stop-ProcessNetworkObservation `
                    -Observation $observation `
                    -PostCloseMilliseconds 0 `
                    -LeftoverMilliseconds 300
                if (-not $result.orphan) {
                    throw 'leftover_process_missed'
                }
            } finally {
                $program.Kill()
                $program.Dispose()
            }
            $said = ''
            try {
                throw 'orphan_process_detected'
            } catch {
                $said = Get-SmokeFailureReason $_
            }
            if ($said -notmatch (
                '^reason=orphan_process_detected processes=([a-z]+,)*powershell lines=\d'
            )) {
                throw 'leftover_process_not_named'
            }
        }
        'orphan-observation-ignores-a-reused-id' {
            $currentId = [int]$PID
            $start = Get-ProcessStartTime $currentId
            if ($start -eq 0) {
                throw 'start_time_unknown'
            }
            foreach ($judged in @(
                @{ Start = $start; Left = $true },
                @{ Start = $start - 1; Left = $false },
                @{ Start = [long]0; Left = $true }
            )) {
                $left = Test-LoopPlaneOrphanProcess `
                    -ObservedProcessIds @($currentId) `
                    -StartTimes @{ $currentId = $judged.Start }
                if ($left -ne $judged.Left) {
                    throw 'reused_id_judged_wrong'
                }
            }
        }
        'descendants-leave-out-older-processes' {
            if (
                -not (Test-StartedBefore -ChildStart 1 -ParentStart 2) -or
                (Test-StartedBefore -ChildStart 0 -ParentStart 2)
            ) {
                throw 'unknown_start_time_judged_wrong'
            }
            $program = Start-Process -FilePath 'powershell.exe' -WindowStyle Hidden -PassThru `
                -ArgumentList '-NoProfile', '-Command', 'Start-Sleep 60'
            try {
                $childStart = Get-ProcessStartTime $program.Id
                foreach ($judged in @(
                    @{ Start = (Get-ProcessStartTime $PID); Found = $true },
                    @{ Start = $childStart + 1; Found = $false },
                    @{ Start = [long]0; Found = $true }
                )) {
                    $ids = @(Get-DescendantProcessIds -RootProcessId $PID -RootStartTime $judged.Start)
                    if (($ids -contains $program.Id) -ne $judged.Found) {
                        throw 'descendants_judged_wrong'
                    }
                }
            } finally {
                $program.Kill()
                $program.Dispose()
            }
        }
        'orphan-observation-waits-for-a-slow-end' {
            $script:sample = 0
            $observation = Start-ProcessNetworkObservation `
                -Process (Get-Process -Id $PID) `
                -ObservedProcessIds (
                    New-Object System.Collections.Generic.HashSet[int]
                ) `
                -DiscoverDescendants { @() } `
                -DetectListener { $false } `
                -DetectOrphan {
                    $script:sample += 1
                    return $script:sample -lt 3
                }
            $result = Stop-ProcessNetworkObservation `
                -Observation $observation `
                -PostCloseMilliseconds 0
            if ($result.orphan -or $script:sample -ne 3) {
                throw 'slow_end_judged_wrong'
            }
        }
        'listener-observation-detects-listener' {
            $listener = [System.Net.Sockets.TcpListener]::new(
                [System.Net.IPAddress]::Loopback,
                0
            )
            $listener.Start()
            try {
                if (-not (Test-LocalTcpListener -ObservedProcessIds @([int]$PID))) {
                    throw 'listener_observation_missed'
                }
            } finally {
                $listener.Stop()
            }
        }
        'continuous-observation-detects-transient-listener' {
            $script:sample = 0
            $observation = Start-ProcessNetworkObservation `
                -Process (Get-Process -Id $PID) `
                -ObservedProcessIds (
                    New-Object System.Collections.Generic.HashSet[int]
                ) `
                -DiscoverDescendants { @() } `
                -DetectListener {
                    param([int[]] $ids)
                    $null = $ids
                    $script:sample += 1
                    return $script:sample -eq 2
                } `
                -DetectOrphan { $false }
            Update-ProcessNetworkObservation -Observation $observation
            Update-ProcessNetworkObservation -Observation $observation
            if (-not $observation.ListenerObserved) {
                throw 'transient_listener_observation_missed'
            }
        }
        'continuous-observation-detects-late-descendant' {
            $script:sample = 0
            $lateId = 24680
            $observation = Start-ProcessNetworkObservation `
                -Process (Get-Process -Id $PID) `
                -ObservedProcessIds (
                    New-Object System.Collections.Generic.HashSet[int]
                ) `
                -DiscoverDescendants {
                    param([int] $rootId)
                    $null = $rootId
                    $script:sample += 1
                    if ($script:sample -ge 2) { return @($lateId) }
                    return @()
                } `
                -DetectListener { $false } `
                -DetectOrphan { $false }
            Update-ProcessNetworkObservation -Observation $observation
            if (-not $observation.ObservedProcessIds.Contains($lateId)) {
                throw 'late_descendant_observation_missed'
            }
        }
        'continuous-observation-detects-post-close-orphan' {
            $observation = Start-ProcessNetworkObservation `
                -Process (Get-Process -Id $PID) `
                -ObservedProcessIds (
                    New-Object System.Collections.Generic.HashSet[int]
                ) `
                -DiscoverDescendants { @() } `
                -DetectListener { $false } `
                -DetectOrphan { $true }
            $result = Stop-ProcessNetworkObservation `
                -Observation $observation `
                -PostCloseMilliseconds 0 `
                -LeftoverMilliseconds 300
            if (-not $result.orphan) {
                throw 'post_close_orphan_observation_missed'
            }
        }
        'continuous-observation-survives-root-dispose' {
            $root = Get-Process -Id $PID
            $observation = Start-ProcessNetworkObservation `
                -Process $root `
                -ObservedProcessIds (
                    New-Object System.Collections.Generic.HashSet[int]
                ) `
                -DiscoverDescendants { @() } `
                -DetectListener { $false } `
                -DetectOrphan { $false }
            $root.Dispose()
            $result = Stop-ProcessNetworkObservation `
                -Observation $observation `
                -PostCloseMilliseconds 0
            if ($result.samples -lt 2) {
                throw 'disposed_root_observation_stopped'
            }
        }
        'provider-sdks-complete-answer-accepted' {
            Assert-ProviderSdkRefusal -Expected '' -Run (New-ProviderSdkSelfTestRun `
                -Output ('{"loaded": ["anthropic", "openai", "gemini", ' +
                    '"openrouter", "ollama"], "failed": {}}' + "`r`n"))
        }
        'provider-sdks-missing-provider-refused' {
            Assert-ProviderSdkRefusal -Expected 'openai:ImportError,ollama' `
                -Run (New-ProviderSdkSelfTestRun -ExitCode 1 -Output (
                    '{"loaded": ["anthropic", "gemini", "openrouter"], ' +
                    '"failed": {"openai": "ImportError", "ollama": "a private/text"}}'))
            # Left out of both lists, with a successful exit code.
            Assert-ProviderSdkRefusal -Expected 'gemini' `
                -Run (New-ProviderSdkSelfTestRun -Output (
                    '{"loaded": ["anthropic", "openai", "openrouter", "ollama"], ' +
                    '"failed": {}}'))
        }
        'provider-sdks-nonzero-exit-refused' {
            Assert-ProviderSdkRefusal -Expected 'no_answer' `
                -Run (New-ProviderSdkSelfTestRun -ExitCode 1 -Output (
                    '{"loaded": ["anthropic", "openai", "gemini", "openrouter", ' +
                    '"ollama"], "failed": {}}'))
        }
        'provider-sdks-no-answer-refused' {
            # An older sidecar ignores the argument and says nothing.
            foreach ($output in @('', 'not json', '{}', '5')) {
                Assert-ProviderSdkRefusal -Expected 'no_answer' `
                    -Run (New-ProviderSdkSelfTestRun -Output $output)
            }
        }
        'provider-sdks-timeout-refused' {
            Assert-ProviderSdkRefusal -Expected 'timeout' `
                -Run (New-ProviderSdkSelfTestRun -TimedOut $true)
        }
        'provider-sdks-silent-program-refused' {
            $run = Invoke-ProviderSdkSelfTestProgram `
                -Command 'exit 0' `
                -TimeoutMilliseconds 30000
            if ($run.TimedOut -or $run.ExitCode -ne 0) {
                throw 'bounded_process_result_wrong'
            }
            Assert-ProviderSdkRefusal -Expected 'no_answer' -Run $run
        }
        'provider-sdks-slow-program-times-out' {
            $started = [datetime]::UtcNow
            $run = Invoke-ProviderSdkSelfTestProgram `
                -Command 'Start-Sleep -Seconds 60' `
                -TimeoutMilliseconds 1000
            if (([datetime]::UtcNow - $started).TotalSeconds -ge 30) {
                throw 'bounded_process_not_stopped'
            }
            Assert-ProviderSdkRefusal -Expected 'timeout' -Run $run
        }
        default {
            throw 'unknown_selftest'
        }
    }

    [Console]::Out.WriteLine("PASS " + $Case)
}

function Get-RequiredLocators {
    return @(
        [ordered]@{
            Name = 'LoopPlane smoke runtime status'
            ControlType = [System.Windows.Automation.ControlType]::Group
        },
        [ordered]@{
            Name = 'LoopPlane smoke new session'
            ControlType = [System.Windows.Automation.ControlType]::Button
        },
        [ordered]@{
            Name = 'LoopPlane smoke prompt'
            ControlType = [System.Windows.Automation.ControlType]::Edit
        },
        [ordered]@{
            Name = 'LoopPlane smoke submit'
            ControlType = [System.Windows.Automation.ControlType]::Button
        },
        [ordered]@{
            Name = 'LoopPlane smoke latest outcome'
            ControlType = [System.Windows.Automation.ControlType]::Group
        },
        [ordered]@{
            Name = 'LoopPlane smoke session list'
            ControlType = [System.Windows.Automation.ControlType]::List
        },
        [ordered]@{
            Name = 'LoopPlane smoke runtime diagnostic'
            ControlType = [System.Windows.Automation.ControlType]::Group
        }
    )
}

function Find-UniqueElement {
    param(
        [Parameter(Mandatory = $true)] $Root,
        [Parameter(Mandatory = $true)][string] $Name,
        [Parameter(Mandatory = $true)] $ControlType
    )

    $nameCondition = [System.Windows.Automation.PropertyCondition]::new(
        [System.Windows.Automation.AutomationElement]::NameProperty,
        $Name
    )
    $typeCondition = [System.Windows.Automation.PropertyCondition]::new(
        [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
        $ControlType
    )
    $condition = [System.Windows.Automation.AndCondition]::new(
        [System.Windows.Automation.Condition[]]@($nameCondition, $typeCondition)
    )
    $matches = $Root.FindAll(
        [System.Windows.Automation.TreeScope]::Descendants,
        $condition
    )
    if ($matches.Count -ne 1) {
        throw 'uia_locator_cardinality_invalid'
    }
    return $matches.Item(0)
}

function Wait-TopLevelWindow {
    param(
        [Parameter(Mandatory = $true)][System.Diagnostics.Process] $Process,
        [Parameter(Mandatory = $true)][datetime] $Deadline,
        $Observation
    )

    $condition = [System.Windows.Automation.PropertyCondition]::new(
        [System.Windows.Automation.AutomationElement]::ProcessIdProperty,
        $Process.Id
    )
    while ([datetime]::UtcNow -lt $Deadline) {
        if ($null -ne $Observation) {
            Update-ProcessNetworkObservation -Observation $Observation
        }
        $window = [System.Windows.Automation.AutomationElement]::RootElement.FindFirst(
            [System.Windows.Automation.TreeScope]::Children,
            $condition
        )
        if ($null -ne $window) {
            return $window
        }
        if ($Process.HasExited) {
            throw 'packaged_process_exited_early'
        }
        Start-Sleep -Milliseconds 100
    }
    throw 'packaged_window_timeout'
}

function Activate-PackagedRendererAccessibility {
    param(
        [Parameter(Mandatory = $true)][System.Diagnostics.Process] $Process,
        [Parameter(Mandatory = $true)] $Window
    )

    [void][LoopPlaneSmokeWindow]::SetForegroundWindow($Process.MainWindowHandle)
    Add-Type -AssemblyName System.Windows.Forms
    [System.Windows.Forms.SendKeys]::SendWait('{TAB}')
}

function Wait-RequiredElements {
    param(
        [Parameter(Mandatory = $true)][System.Diagnostics.Process] $Process,
        [Parameter(Mandatory = $true)] $Window,
        [Parameter(Mandatory = $true)][datetime] $Deadline,
        $Observation
    )

    Activate-PackagedRendererAccessibility -Process $Process -Window $Window
    while ([datetime]::UtcNow -lt $Deadline) {
        if ($null -ne $Observation) {
            Update-ProcessNetworkObservation -Observation $Observation
        }
        try {
            $found = [ordered]@{}
            foreach ($locator in Get-RequiredLocators) {
                $found[$locator.Name] = Find-UniqueElement `
                    -Root $Window `
                    -Name $locator.Name `
                    -ControlType $locator.ControlType
            }
            return $found
        } catch {
            if ($_.Exception.Message -cne 'uia_locator_cardinality_invalid') {
                throw
            }
        }
        Start-Sleep -Milliseconds 100
    }
    throw 'uia_locator_timeout'
}

function Read-ContainerText {
    param([Parameter(Mandatory = $true)] $Container)

    $descendants = $Container.FindAll(
        [System.Windows.Automation.TreeScope]::Descendants,
        [System.Windows.Automation.Condition]::TrueCondition
    )
    $values = New-Object System.Collections.Generic.List[string]
    for ($index = 0; $index -lt $descendants.Count; $index += 1) {
        $name = $descendants.Item($index).Current.Name
        if (-not [string]::IsNullOrWhiteSpace($name)) {
            $values.Add($name)
        }
    }
    return ($values -join "`n")
}

function Wait-RuntimeUsable {
    param(
        [Parameter(Mandatory = $true)] $Container,
        [Parameter(Mandatory = $true)][datetime] $Deadline,
        $Observation
    )

    while ([datetime]::UtcNow -lt $Deadline) {
        if ($null -ne $Observation) {
            Update-ProcessNetworkObservation -Observation $Observation
        }
        $status = Read-ContainerText $Container
        if ($status -match '(?i)usable') {
            return $status
        }
        Start-Sleep -Milliseconds 100
    }
    throw 'runtime_not_usable'
}

function Start-PackagedProcess {
    param(
        [Parameter(Mandatory = $true)][string] $Executable,
        [Parameter(Mandatory = $true)][string] $Profile,
        [Parameter(Mandatory = $true)][string] $SmokeScenario,
        [Parameter(Mandatory = $true)][string] $WorkingDirectory
    )

    $startInfo = New-Object System.Diagnostics.ProcessStartInfo
    $startInfo.FileName = $Executable
    $startInfo.Arguments = "--loopplane-packaged-smoke=" + $SmokeScenario
    $startInfo.WorkingDirectory = $WorkingDirectory
    $startInfo.UseShellExecute = $false
    $startInfo.EnvironmentVariables['LOOPPLANE_PACKAGED_SMOKE_PROFILE'] = $Profile
    foreach ($name in $script:ForbiddenEnvironment) {
        $startInfo.EnvironmentVariables.Remove($name)
    }
    $process = New-Object System.Diagnostics.Process
    $process.StartInfo = $startInfo
    if (-not $process.Start()) {
        throw 'packaged_process_start_failed'
    }
    return $process
}

function Close-NormalWindow {
    param([Parameter(Mandatory = $true)] $Window)

    $pattern = $Window.GetCurrentPattern(
        [System.Windows.Automation.WindowPattern]::Pattern
    )
    $pattern.Close()
}

function Stop-PackagedProcess {
    param($Process)

    if ($null -eq $Process) {
        return
    }
    try {
        if (-not $Process.HasExited) {
            $Process.Kill()
            $Process.WaitForExit(5000) | Out-Null
        }
    } catch {
        # 清理由固定公開結果承擔，不輸出私有路徑或例外內容。
    }
    $Process.Dispose()
}

function Get-CopiedSidecarPath {
    param([Parameter(Mandatory = $true)][string] $Executable)

    $artifactRoot = Split-Path -Parent $Executable
    return Join-Path $artifactRoot 'resources/sidecar/loopplane-sidecar.exe'
}

function New-IncompatibleSidecar {
    param([Parameter(Mandatory = $true)][string] $Path)

    $source = @'
using System;
using System.Text.RegularExpressions;
using System.Threading;

public static class LoopPlaneIncompatibleSidecar
{
    public static void Main()
    {
        var request = Console.ReadLine() ?? String.Empty;
        var match = Regex.Match(request, @"""id""\s*:\s*""(?<id>[^""]+)""");
        var id = match.Success ? match.Groups["id"].Value : "incompatible";
        Console.WriteLine("{\"jsonrpc\":\"2.0\",\"id\":\"" + id + "\",\"result\":{\"protocol\":\"loopplane.desktop.stdio\",\"version\":999,\"methods\":[],\"capabilities\":{}}}");
        Console.Out.Flush();
        // Longer than a scenario takes, so that only the app can end it in time.
        Thread.Sleep(60000);
    }
}
'@
    Add-Type `
        -TypeDefinition $source `
        -Language CSharp `
        -OutputAssembly $Path `
        -OutputType ConsoleApplication
}

function Set-CopiedSidecarVariant {
    param(
        [Parameter(Mandatory = $true)][string] $SidecarPath,
        [Parameter(Mandatory = $true)][string] $Variant
    )

    if ($script:SupportedScenarios -cnotcontains $Variant -or $Variant -eq 'happy') {
        throw 'sidecar_variant_invalid'
    }
    if (-not (Test-Path -LiteralPath $SidecarPath -PathType Leaf)) {
        throw 'copied_sidecar_missing_before_variant'
    }
    if (Test-PathInside -Candidate $SidecarPath -Root $script:CheckoutRoot) {
        throw 'checkout_path_forbidden'
    }

    $backupPath = $SidecarPath + '.accepted-' + [guid]::NewGuid().ToString('N')
    Move-Item -LiteralPath $SidecarPath -Destination $backupPath
    try {
        switch ($Variant) {
            'missing-sidecar' {
                # 保留缺檔狀態直到可見診斷完成。
            }
            'corrupt-sidecar' {
                [System.IO.File]::WriteAllBytes(
                    $SidecarPath,
                    [byte[]](0, 1, 2, 3, 4, 5, 6, 7)
                )
            }
            'incompatible-sidecar' {
                New-IncompatibleSidecar -Path $SidecarPath
            }
        }
        return $backupPath
    } catch {
        Restore-CopiedSidecar `
            -SidecarPath $SidecarPath `
            -BackupPath $backupPath
        throw
    }
}

function Invoke-SmokeScenario {
    param(
        [Parameter(Mandatory = $true)][string] $Executable,
        [Parameter(Mandatory = $true)][string] $Scratch,
        [Parameter(Mandatory = $true)][string] $SmokeScenario,
        [Parameter(Mandatory = $true)][string] $WorkingDirectory
    )

    $profilePath = Get-ScenarioProfile $Scratch $SmokeScenario
    if (Test-Path -LiteralPath $profilePath) {
        throw 'scenario_profile_exists'
    }
    New-Item -ItemType Directory -Path $profilePath | Out-Null
    $profileBefore = Get-ProfileInventory $profilePath

    $sidecarPath = Get-CopiedSidecarPath $Executable
    $backupPath = $null
    $process = $null
    $relaunch = $null
    $observations = New-Object System.Collections.Generic.List[object]
    $observationSamples = 0
    $listenerObserved = $false
    $orphanObserved = $false
    $exitWait = 0
    $started = [datetime]::UtcNow
    try {
        if ($SmokeScenario -ne 'happy') {
            $backupPath = Set-CopiedSidecarVariant `
                -SidecarPath $sidecarPath `
                -Variant $SmokeScenario
        }

        $deadline = [datetime]::UtcNow.AddSeconds(10)
        $process = Start-PackagedProcess `
            -Executable $Executable `
            -Profile $profilePath `
            -SmokeScenario $SmokeScenario `
            -WorkingDirectory $WorkingDirectory
        $processObservation = Start-ProcessNetworkObservation `
            -Process $process `
            -ObservedProcessIds (
                New-Object System.Collections.Generic.HashSet[int]
            )
        $observations.Add($processObservation)
        $window = Wait-TopLevelWindow `
            -Process $process `
            -Deadline $deadline `
            -Observation $processObservation
        $elements = Wait-RequiredElements `
            -Process $process `
            -Window $window `
            -Deadline $deadline `
            -Observation $processObservation
        Update-ProcessNetworkObservation -Observation $processObservation

        if ($SmokeScenario -eq 'happy') {
            [void](Wait-RuntimeUsable `
                -Container $elements['LoopPlane smoke runtime status'] `
                -Deadline $deadline `
                -Observation $processObservation)
            $newSession = $elements['LoopPlane smoke new session'].GetCurrentPattern(
                [System.Windows.Automation.InvokePattern]::Pattern
            )
            $newSession.Invoke()
            $prompt = $elements['LoopPlane smoke prompt'].GetCurrentPattern(
                [System.Windows.Automation.ValuePattern]::Pattern
            )
            $prompt.SetValue($script:SmokePrompt)
            $submit = $elements['LoopPlane smoke submit'].GetCurrentPattern(
                [System.Windows.Automation.InvokePattern]::Pattern
            )
            $submit.Invoke()

            $outcome = ''
            $terminalDeadline = [datetime]::UtcNow.AddSeconds(10)
            while ([datetime]::UtcNow -lt $terminalDeadline) {
                Update-ProcessNetworkObservation -Observation $processObservation
                $outcomeElement = Find-UniqueElement `
                    -Root $window `
                    -Name 'LoopPlane smoke latest outcome' `
                    -ControlType ([System.Windows.Automation.ControlType]::Group)
                $outcome = Read-ContainerText $outcomeElement
                if ($outcome -match 'loopplane-packaged-smoke-ok') {
                    break
                }
                Start-Sleep -Milliseconds 100
            }
            if ($outcome -notmatch 'loopplane-packaged-smoke-ok') {
                throw 'terminal_marker_timeout'
            }

            Close-NormalWindow $window
            if (-not (Wait-ObservedProcessExit `
                -Process $process `
                -Observation $processObservation `
                -Deadline ([datetime]::UtcNow.AddSeconds(5)))) {
                throw 'packaged_process_exit_timeout'
            }
            $processResult = Stop-ProcessNetworkObservation `
                -Observation $processObservation
            $observationSamples += [int]$processResult.samples
            $listenerObserved = $listenerObserved -or [bool]$processResult.listener
            $orphanObserved = $orphanObserved -or [bool]$processResult.orphan
            $exitWait = [Math]::Max($exitWait, [int]$processResult.exit_wait_ms)
            [void]$observations.Remove($processObservation)
            $process.Dispose()
            $process = $null

            $relaunchDeadline = [datetime]::UtcNow.AddSeconds(10)
            $relaunch = Start-PackagedProcess `
                -Executable $Executable `
                -Profile $profilePath `
                -SmokeScenario $SmokeScenario `
                -WorkingDirectory $WorkingDirectory
            $relaunchObservation = Start-ProcessNetworkObservation `
                -Process $relaunch `
                -ObservedProcessIds (
                    New-Object System.Collections.Generic.HashSet[int]
                )
            $observations.Add($relaunchObservation)
            $relaunchWindow = Wait-TopLevelWindow `
                -Process $relaunch `
                -Deadline $relaunchDeadline `
                -Observation $relaunchObservation
            $relaunchElements = Wait-RequiredElements `
                -Process $relaunch `
                -Window $relaunchWindow `
                -Deadline $relaunchDeadline `
                -Observation $relaunchObservation
            Update-ProcessNetworkObservation -Observation $relaunchObservation
            $sessions = ''
            while ([datetime]::UtcNow -lt $relaunchDeadline) {
                Update-ProcessNetworkObservation -Observation $relaunchObservation
                $sessionList = Find-UniqueElement `
                    -Root $relaunchWindow `
                    -Name 'LoopPlane smoke session list' `
                    -ControlType ([System.Windows.Automation.ControlType]::List)
                $sessions = Read-ContainerText $sessionList
                if (Test-RestartHistoryText $sessions) {
                    break
                }
                Start-Sleep -Milliseconds 100
            }
            if (-not (Test-RestartHistoryText $sessions)) {
                throw 'restart_history_missing'
            }
            Close-NormalWindow $relaunchWindow
            if (-not (Wait-ObservedProcessExit `
                -Process $relaunch `
                -Observation $relaunchObservation `
                -Deadline ([datetime]::UtcNow.AddSeconds(5)))) {
                throw 'packaged_relaunch_exit_timeout'
            }
            $relaunchResult = Stop-ProcessNetworkObservation `
                -Observation $relaunchObservation
            $observationSamples += [int]$relaunchResult.samples
            $listenerObserved = $listenerObserved -or [bool]$relaunchResult.listener
            $orphanObserved = $orphanObserved -or [bool]$relaunchResult.orphan
            $exitWait = [Math]::Max($exitWait, [int]$relaunchResult.exit_wait_ms)
            [void]$observations.Remove($relaunchObservation)
            $relaunch.Dispose()
            $relaunch = $null
            $state = 'passed'
        } else {
            $diagnostic = ''
            while ([datetime]::UtcNow -lt $deadline) {
                Update-ProcessNetworkObservation -Observation $processObservation
                $diagnostic = Read-ContainerText `
                    $elements['LoopPlane smoke runtime diagnostic']
                if (Test-RuntimeDiagnosticText $diagnostic) {
                    break
                }
                Start-Sleep -Milliseconds 100
            }
            if (-not (Test-RuntimeDiagnosticText $diagnostic)) {
                throw 'runtime_diagnostic_timeout'
            }
            foreach ($privateValue in @($Executable, $Scratch, $profilePath)) {
                if ($diagnostic.IndexOf(
                    $privateValue,
                    [System.StringComparison]::OrdinalIgnoreCase
                ) -ge 0) {
                    throw 'runtime_diagnostic_disclosure'
                }
            }
            Close-NormalWindow $window
            if (-not (Wait-ObservedProcessExit `
                -Process $process `
                -Observation $processObservation `
                -Deadline ([datetime]::UtcNow.AddSeconds(5)))) {
                throw 'packaged_process_exit_timeout'
            }
            $processResult = Stop-ProcessNetworkObservation `
                -Observation $processObservation
            $observationSamples += [int]$processResult.samples
            $listenerObserved = $listenerObserved -or [bool]$processResult.listener
            $orphanObserved = $orphanObserved -or [bool]$processResult.orphan
            $exitWait = [Math]::Max($exitWait, [int]$processResult.exit_wait_ms)
            [void]$observations.Remove($processObservation)
            $process.Dispose()
            $process = $null
            $state = 'diagnosed'
        }

        if (-not (Test-Path -LiteralPath $profilePath -PathType Container)) {
            throw 'scenario_profile_not_preserved'
        }
        $profileAfter = Get-ProfileInventory $profilePath
        $failureProfileUnchanged = if ($SmokeScenario -eq 'happy') {
            $null
        } else {
            Test-InventoryEqual -Before $profileBefore -After $profileAfter
        }
        if ($SmokeScenario -ne 'happy' -and -not $failureProfileUnchanged) {
            throw 'failure_profile_mutated'
        }
        if ($orphanObserved) {
            throw 'orphan_process_detected'
        }
        if ($listenerObserved) {
            throw 'local_listener_detected'
        }
        $observed = @()
        foreach ($locator in Get-RequiredLocators) {
            $observed += [ordered]@{
                name = $locator.Name
                control_type = $locator.ControlType.ProgrammaticName
            }
        }
        return [ordered]@{
            scenario = $SmokeScenario
            state = $state
            observed_pairs = $observed
            elapsed_ms = [int]([datetime]::UtcNow - $started).TotalMilliseconds
            profile_preserved = $true
            failure_profile_unchanged = $failureProfileUnchanged
            orphan = $orphanObserved
            listener = $listenerObserved
            observation_samples = $observationSamples
            exit_wait_ms = $exitWait
            copied_sidecar_restored = ($SmokeScenario -eq 'happy')
        }
    } finally {
        foreach ($observation in $observations.ToArray()) {
            $observationResult = Stop-ProcessNetworkObservation `
                -Observation $observation `
                -LeftoverMilliseconds 0
            $observationSamples += [int]$observationResult.samples
            $listenerObserved = $listenerObserved -or [bool]$observationResult.listener
            $orphanObserved = $orphanObserved -or [bool]$observationResult.orphan
        }
        Stop-PackagedProcess $process
        Stop-PackagedProcess $relaunch
        if ($null -ne $backupPath) {
            Restore-CopiedSidecar `
                -SidecarPath $sidecarPath `
                -BackupPath $backupPath
        }
    }
}

# Judges the answer of the sidecar's --check-provider-sdks. Returns '' when it is
# accepted, else what may be printed: names from the expected list, each with the type of its error,
# or a fixed word.
function Get-ProviderSdkRefusal {
    param([Parameter(Mandatory = $true)] $Run)

    if ($Run.TimedOut) {
        return 'timeout'
    }
    $lines = @(
        $Run.Output -split "`n" |
            ForEach-Object { $_.Trim() } |
            Where-Object { $_ }
    )
    if ($lines.Count -ne 1) {
        return 'no_answer'
    }
    try {
        $answer = $lines[0] | ConvertFrom-Json
        $loaded = @($answer.loaded)
        $failed = @($answer.failed.PSObject.Properties | ForEach-Object { $_.Name })
    } catch {
        return 'no_answer'
    }
    $refused = @(
        $script:ExpectedProviders |
            Where-Object { $loaded -cnotcontains $_ -or $failed -ccontains $_ }
    )
    if ($refused.Count -gt 0) {
        return @(
            foreach ($name in $refused) {
                $type = if ($failed -ccontains $name) { [string]$answer.failed.$name }
                if ($type -cmatch '\A[A-Za-z_]{1,64}\z') { $name + ':' + $type } else { $name }
            }
        ) -join ','
    }
    if (
        $Run.ExitCode -ne 0 -or
        $failed.Count -ne 0 -or
        $loaded.Count -ne $script:ExpectedProviders.Count
    ) {
        return 'no_answer'
    }
    return ''
}

# Runs a program with no window and no input, and stops it at the time limit.
function Invoke-BoundedProcess {
    param(
        [Parameter(Mandatory = $true)][System.Diagnostics.ProcessStartInfo] $StartInfo,
        [Parameter(Mandatory = $true)][int] $TimeoutMilliseconds
    )

    $StartInfo.UseShellExecute = $false
    $StartInfo.CreateNoWindow = $true
    $StartInfo.RedirectStandardInput = $true
    $StartInfo.RedirectStandardOutput = $true
    $StartInfo.RedirectStandardError = $true
    $process = New-Object System.Diagnostics.Process
    $process.StartInfo = $StartInfo
    if (-not $process.Start()) {
        throw 'bounded_process_start_failed'
    }
    try {
        $process.StandardInput.Close()
        # Both are read while it runs: a full pipe would stop the process.
        $output = $process.StandardOutput.ReadToEndAsync()
        $errors = $process.StandardError.ReadToEndAsync()
        $finished = $process.WaitForExit($TimeoutMilliseconds) -and
            [System.Threading.Tasks.Task]::WaitAll(
                [System.Threading.Tasks.Task[]]@($output, $errors),
                5000
            )
        if (-not $finished) {
            return [pscustomobject]@{ TimedOut = $true; ExitCode = -1; Output = '' }
        }
        return [pscustomobject]@{
            TimedOut = $false
            ExitCode = $process.ExitCode
            Output = $output.Result
        }
    } finally {
        Stop-PackagedProcess $process
    }
}

function Assert-PackagedProviderSdks {
    param(
        [Parameter(Mandatory = $true)][string] $SidecarPath,
        [Parameter(Mandatory = $true)][string] $WorkingDirectory
    )

    $startInfo = New-Object System.Diagnostics.ProcessStartInfo
    $startInfo.FileName = $SidecarPath
    $startInfo.Arguments = '--check-provider-sdks'
    $startInfo.WorkingDirectory = $WorkingDirectory
    $keys = @($startInfo.EnvironmentVariables.Keys) -match `
        '^(ANTHROPIC|OPENAI|GEMINI|GOOGLE|OPENROUTER)_.*API_KEY$'
    # The certificates have to come from the package too.
    $certificates = @('SSL_CERT_FILE', 'SSL_CERT_DIR')
    foreach ($name in @($script:ForbiddenEnvironment) + $certificates + @($keys)) {
        $startInfo.EnvironmentVariables.Remove($name)
    }
    $refusal = Get-ProviderSdkRefusal (
        Invoke-BoundedProcess -StartInfo $startInfo -TimeoutMilliseconds 180000
    )
    if ($refusal) {
        [Console]::Error.WriteLine('FAIL packaged_provider_sdk ' + $refusal)
        throw 'packaged_provider_sdk_refused'
    }
    [Console]::Out.WriteLine('PROVIDER_SDKS_OK ' + ($script:ExpectedProviders -join ','))
}

function Write-BoundedEvidence {
    param(
        [Parameter(Mandatory = $true)][string] $Path,
        [Parameter(Mandatory = $true)] $Value
    )

    $json = $Value | ConvertTo-Json -Depth 5 -Compress
    if ([System.Text.Encoding]::UTF8.GetByteCount($json) -gt 65536) {
        throw 'evidence_too_large'
    }
    $stream = [System.IO.FileStream]::new(
        $Path,
        [System.IO.FileMode]::CreateNew,
        [System.IO.FileAccess]::Write,
        [System.IO.FileShare]::None
    )
    try {
        $writer = [System.IO.StreamWriter]::new(
            $stream,
            (New-Object System.Text.UTF8Encoding($false)),
            4096,
            $true
        )
        try {
            $writer.Write($json)
            $writer.Flush()
            $stream.Flush($true)
        } finally {
            $writer.Dispose()
        }
    } finally {
        $stream.Dispose()
    }
}

if (-not [string]::IsNullOrWhiteSpace($SelfTest)) {
    try {
        Invoke-PathSelfTest $SelfTest
        exit 0
    } catch {
        [Console]::Error.WriteLine('FAIL smoke_selftest_failed')
        exit 2
    }
}

if ($env:OS -ne 'Windows_NT') {
    [Console]::Error.WriteLine('FAIL windows_required')
    exit 2
}

$running = 'none'
try {
    if (-not (Test-Path -LiteralPath $AppExecutable -PathType Leaf)) {
        throw 'packaged_executable_missing'
    }
    $appPath = (Resolve-Path -LiteralPath $AppExecutable).Path
    $scratchPath = Get-CanonicalPath $ScratchRoot
    $evidenceFile = Get-CanonicalPath $EvidencePath
    $currentDirectory = [System.IO.Directory]::GetCurrentDirectory()
    $scenarios = if ($Scenario -eq 'all') {
        $script:SupportedScenarios
    } else {
        @($Scenario)
    }
    foreach ($smokeScenario in $scenarios) {
        $profilePath = Get-ScenarioProfile $scratchPath $smokeScenario
        Assert-ExternalLayout `
            -Executable $appPath `
            -Scratch $scratchPath `
            -Evidence $evidenceFile `
            -GeneratedProfile $profilePath `
            -CurrentDirectory $currentDirectory
    }
    if (Test-Path -LiteralPath $evidenceFile) {
        throw 'evidence_path_exists'
    }

    Clear-AmbientBuildEnvironment
    New-Item -ItemType Directory -Path $scratchPath -ErrorAction Stop | Out-Null
    Add-Type -AssemblyName UIAutomationClient
    Add-Type -AssemblyName UIAutomationTypes

    $started = [datetime]::UtcNow
    $results = @()
    foreach ($smokeScenario in $scenarios) {
        $running = $smokeScenario
        $results += Invoke-SmokeScenario `
            -Executable $appPath `
            -Scratch $scratchPath `
            -SmokeScenario $smokeScenario `
            -WorkingDirectory $currentDirectory
    }
    $running = 'after'
    foreach ($result in $results) {
        $result.copied_sidecar_restored = $true
    }
    # Only after the scenarios: loading these files first would warm the disk cache
    # and hide a slow cold start.
    $providerSdks = @()
    if ($scenarios -ccontains 'happy') {
        Assert-PackagedProviderSdks `
            -SidecarPath (Get-CopiedSidecarPath $appPath) `
            -WorkingDirectory $currentDirectory
        $providerSdks = $script:ExpectedProviders
    }
    $evidence = [ordered]@{
        scenario = $Scenario
        artifact_sha256 = Get-Sha256File $appPath
        results = $results
        state = 'passed'
        elapsed_ms = [int]([datetime]::UtcNow - $started).TotalMilliseconds
        orphan = [bool]($results | Where-Object { $_.orphan } | Select-Object -First 1)
        listener = [bool]($results | Where-Object { $_.listener } | Select-Object -First 1)
        provider_sdks = $providerSdks
    }
    Write-BoundedEvidence -Path $evidenceFile -Value $evidence
    # The run does not keep the evidence file; the log shows when processes end later than before.
    [Console]::Out.WriteLine('EXIT_WAIT_MS ' + (
        @($results | ForEach-Object { $_.scenario + '=' + $_.exit_wait_ms }) -join ' '
    ))
    exit 0
} catch {
    [Console]::Error.WriteLine(
        'FAIL packaged_smoke_failed scenario=' + $running + ' ' +
        (Get-SmokeFailureReason $_)
    )
    exit 2
}
