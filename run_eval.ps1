param(
    [ValidateSet("self-check", "run", "resume", "export-calibration", "calibrate", "show-policy", "compare", "summarize-failures", "promote-regressions", "sync-datasets")]
    [string]$Command = "self-check",
    [int]$Runs = 3,
    [string]$Baseline = "",
    [string]$Candidate = "latest",
    [ValidateSet("model_a", "model_b")][string]$ModelKey = "model_a",
    [string]$RunDir = "latest"
)
$ErrorActionPreference = "Stop"
$Python = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $Python)) { throw "Virtual environment not found. Run Install-PromptEvalHarness.ps1 first." }
Push-Location $PSScriptRoot
try {
    if ($Command -eq "run") { & $Python -m harness.cli run --runs $Runs }
    elseif ($Command -eq "resume") { & $Python -m harness.cli resume --run-dir $RunDir }
    elseif ($Command -eq "export-calibration") { & $Python -m harness.cli export-calibration }
    elseif ($Command -eq "compare") {
        if ([string]::IsNullOrWhiteSpace($Baseline)) { throw "Supply -Baseline with a previous run folder path." }
        & $Python -m harness.cli compare --baseline $Baseline --candidate $Candidate --model-key $ModelKey
    }
    elseif ($Command -eq "summarize-failures") { & $Python -m harness.cli summarize-failures --run-dir $RunDir }
    elseif ($Command -eq "promote-regressions") { & $Python -m harness.cli promote-regressions --run-dir $RunDir }
    else { & $Python -m harness.cli $Command }
    if ($LASTEXITCODE -ne 0) { throw "Harness command failed with exit code $LASTEXITCODE" }
} finally { Pop-Location }
