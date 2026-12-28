# Installs or updates Thimbleby from a downloaded package file, then tells you how to start.
# Usage: powershell -ExecutionPolicy Bypass -File install.ps1 thimbleby-<version>-py3-none-any.whl [constraints.txt]
# Needs uv (the Python package tool). Running it again with a newer file updates the app; workspaces are untouched
# except that an update first copies the records and, if it fails, puts the version and the records back.
# The libraries are the exact versions the release was tested with, from the constraints file that comes with it
# (by default the one beside the package file).
param([Parameter(Mandatory = $true)][string]$Package, [string]$Constraints = "")
$ErrorActionPreference = "Stop"
if (-not (Test-Path $Package -PathType Leaf)) {
    Write-Error "Usage: install.ps1 <the downloaded .whl file> [the downloaded constraints.txt]"
    exit 2
}
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    Write-Error "This needs uv, the Python package tool. Install it from its documentation, open a new terminal, and run this again."
    exit 1
}
if (-not $Constraints) { $Constraints = Join-Path (Split-Path -Parent (Resolve-Path $Package)) "constraints.txt" }
if (-not (Test-Path $Constraints -PathType Leaf)) {
    Write-Error "The constraints file that comes with this release isn't beside the package file. Download constraints.txt from the same release, put it next to the package file, and run this again."
    exit 2
}
# The packages already installed are kept here, so a failed update can put the one before back.
# The same choice as engine/legacy_names.py: the environment's folder (THIMBLEBY_PACKAGES, else the earlier name
# COCKPIT_PACKAGES), else the per-person folder, or the one an earlier version made when there is no new one.
$Store = if ($env:THIMBLEBY_PACKAGES) { $env:THIMBLEBY_PACKAGES } elseif ($env:COCKPIT_PACKAGES) { $env:COCKPIT_PACKAGES } else { Join-Path $HOME ".thimbleby\packages" }
$OldStore = Join-Path $HOME ".pm-cockpit\packages"
if (-not $env:THIMBLEBY_PACKAGES -and -not $env:COCKPIT_PACKAGES -and (Test-Path $OldStore) -and -not (Test-Path $Store)) { $Store = $OldStore }
New-Item -ItemType Directory -Force -Path $Store | Out-Null
$Current = Join-Path $Store "current"
$Before = ""
if (Test-Path -LiteralPath $Current -PathType Leaf) {
    try { $Before = "$(Get-Content -LiteralPath $Current -Raw)".Trim() } catch { $Before = "" }
}
# The program already installed, which makes the copy of the records first: `thimbleby`, or `cockpit` for a version from
# before the rename. Checking and putting the records back are done by the new program, once it is installed.
$Installed = if (Get-Command thimbleby -ErrorAction SilentlyContinue) { "thimbleby" } elseif (Get-Command cockpit -ErrorAction SilentlyContinue) { "cockpit" } else { "" }
$HadCockpit = [bool]$Installed
$Name = Split-Path -Leaf $Package
# Whether the version before can be put back: its package and its constraints file are both kept, and can be read.
function Test-Whole($Path) {
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) { return $false }
    try {
        $Read = [System.IO.File]::OpenRead((Get-Item -LiteralPath $Path -Force).FullName)
        try { return $Read.ReadByte() -ge 0 } finally { $Read.Dispose() }
    } catch { return $false }
}
function Test-WayBack { $Before -and (Test-Whole (Join-Path $Store $Before)) -and (Test-Whole (Join-Path $Store "$Before.constraints.txt")) }
if ($HadCockpit -and -not $Before -and (Get-ChildItem -LiteralPath $Store -ErrorAction SilentlyContinue | Where-Object { $_.Name -like "*.whl" -or $_.Name -like "*.whl.constraints.txt" })) {
    # Packages, or what is left of one, are kept here, but which one is installed isn't noted any more. The same
    # version's own package may be installed over it: that writes the note again.
    $Has = (uv tool list 2>$null | Where-Object { $_ -match '^(thimbleby|pm-cockpit) ' } | ForEach-Object { ($_ -split ' ')[1] } | Select-Object -First 1)
    $Has = "$Has" -replace '^v', ''
    if (-not $Has -or -not $Name.Contains("-$Has-")) {
        $Which = if ($Has) { $Has } else { "thimbleby --version shows it" }
        [Console]::Error.WriteLine("Nothing was changed: $Store doesn't say any more which version you have, so a failed update couldn't be undone. Download the package file and the constraints.txt of the version you have ($Which) from its release and run this with them first, then run it again with the newer file.")
        exit 1
    }
}
if ($HadCockpit -and $Before -and ($Before -ne $Name) -and -not (Test-WayBack)) {
    [Console]::Error.WriteLine("Nothing was changed: the files of the version you have ($Before) aren't kept any more or can't be read, so a failed update couldn't be undone. Download $Before and its constraints.txt from that version's release and run this with them first, then run it again with the newer file.")
    exit 1
}

if ($HadCockpit) {
    $Version = (uv tool list 2>$null | Where-Object { $_ -match '^(thimbleby|pm-cockpit) ' } | ForEach-Object { ($_ -split ' ')[1] } | Select-Object -First 1)
    if (-not $Version) { $Version = "unknown" }
    & $Installed update-step backup --version $Version
    if ($LASTEXITCODE -ne 0) {
        Write-Error "Nothing was changed: the copy of your records made first couldn't be made, or the app is open. Close it, then run this again."
        exit 1
    }
}

# The new package is copied before it is installed: without it, the next update would have no way back to it. It takes its
# place among the kept ones only once it works, so the one kept before stays whole, also under the same name.
$New = Join-Path $Store $Name
$NewConstraints = "$New.constraints.txt"
function Clear-Copied {
    foreach ($Copied in "$New.part", "$NewConstraints.part", "$Current.part") {
        if (Test-Path -LiteralPath $Copied) { Remove-Item -LiteralPath $Copied -Force -ErrorAction SilentlyContinue }
    }
}
try {
    Copy-Item -LiteralPath $Package -Destination "$New.part" -Force
    Copy-Item -LiteralPath $Constraints -Destination "$NewConstraints.part" -Force
} catch {
    Clear-Copied
    [Console]::Error.WriteLine("Nothing was changed: the package file couldn't be copied to $Store. Make room there, or see that you may write to it, then run this again.")
    exit 1
}

$Checked = $false
$Worked = $false
uv tool install --force --python 3.12 --constraints $Constraints $Package
if ($LASTEXITCODE -eq 0) {
    if ($HadCockpit) {
        $Checked = $true
        thimbleby update-step check
        $Worked = ($LASTEXITCODE -eq 0)
    } else {
        $Worked = $true
    }
}
if ($Worked) {
    try {
        Set-Content -LiteralPath "$Current.part" -Value $Name
        Move-Item -LiteralPath "$New.part" -Destination $New -Force
        Move-Item -LiteralPath "$NewConstraints.part" -Destination $NewConstraints -Force
        Move-Item -LiteralPath "$Current.part" -Destination $Current -Force
    } catch {
        [Console]::Error.WriteLine("The new version is installed and works, but its files couldn't be kept in $Store, so the next update can't go back to it. Run this again once you may write there.")
        exit 1
    }
    # A copy installed before the package was renamed is a second tool with the same commands. Its folder is removed
    # here directly, because `uv tool uninstall` would also remove the commands the new copy now owns.
    $ToolDir = (uv tool dir 2>$null)
    if ($ToolDir -and (Test-Path (Join-Path $ToolDir "pm-cockpit"))) { Remove-Item -Recurse -Force (Join-Path $ToolDir "pm-cockpit") }
} else {
    Write-Host "The update didn't work, so it was not kept."
    if ($Checked) {
        thimbleby update-step restore
        if ($LASTEXITCODE -eq 0) { Write-Host "Put back the copy of your records made before updating." }
        elseif ($LASTEXITCODE -ne 3) { Write-Host "The copy of your records was NOT put back; the line above says why. It is kept." }
    }
    if ($HadCockpit) {
        if (Test-WayBack) {
            $Kept = Join-Path $Store $Before
            Write-Host "Putting back the version you had ($Before)."
            uv tool install --force --python 3.12 --constraints "$Kept.constraints.txt" $Kept | Out-Null
            if ($LASTEXITCODE -eq 0) { Write-Host "The version you had is back." }
            else { Write-Host "The version you had was NOT put back. Its files are kept: run this script with $Kept $Kept.constraints.txt" }
        } else {
            Write-Host "The version you had was NOT put back: its package file was never kept. Download it from its release and run this with it."
        }
    }
    Clear-Copied
    exit 1
}
uv tool update-shell | Out-Null
Write-Host ""
Write-Host "Installed. Open a new terminal, then:"
Write-Host "  thimbleby                            start your workspace (made the first time) and open it"
Write-Host "To update later, run this script again with the newer file."
