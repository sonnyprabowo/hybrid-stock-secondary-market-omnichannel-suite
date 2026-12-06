$ErrorActionPreference = "Stop"

$RepoRoot = Split-Path -Parent $PSScriptRoot
$Verb = ""
$EnvName = ""
$DryRun = $false
$AsJson = $false

$i = 0
while ($i -lt $args.Count) {
    $arg = [string]$args[$i]
    switch -Regex ($arg) {
        "^(preview|create|change|destroy)$" {
            if ($Verb -ne "") {
                [Console]::Error.WriteLine("Multiple verbs specified")
                exit 2
            }
            $Verb = $arg
            $i++
            break
        }
        "^(-Verb|--verb)$" {
            if ($i + 1 -ge $args.Count) {
                [Console]::Error.WriteLine("Missing value for $arg")
                exit 2
            }
            $Verb = [string]$args[$i + 1]
            $i += 2
            break
        }
        "^(-Env|--env)$" {
            if ($i + 1 -ge $args.Count) {
                [Console]::Error.WriteLine("Missing value for $arg")
                exit 2
            }
            $EnvName = [string]$args[$i + 1]
            $i += 2
            break
        }
        "^--env=(.+)$" {
            $EnvName = $Matches[1]
            $i++
            break
        }
        "^(-DryRun|--dry-run)$" {
            $DryRun = $true
            $i++
            break
        }
        "^(-Json|--json)$" {
            $AsJson = $true
            $i++
            break
        }
        "^(-h|--help|-Help)$" {
            Write-Output "Usage: lifecycle.ps1 <preview|create|change|destroy> --env <dev|prod> [--dry-run] [--json]"
            exit 0
        }
        default {
            if ($Verb -eq "" -and -not $arg.StartsWith("-")) {
                $Verb = $arg
                $i++
            } else {
                [Console]::Error.WriteLine("Unknown argument: $arg")
                exit 2
            }
        }
    }
}

if ($Verb -notin @("preview", "create", "change", "destroy")) {
    [Console]::Error.WriteLine("Invalid or missing verb: $Verb")
    exit 2
}

if ($EnvName -notin @("dev", "prod")) {
    [Console]::Error.WriteLine("Invalid or missing env: $EnvName")
    exit 2
}

$ProjectSlug = "hybrid-stock-omnichannel-suite"
$TeardownLabel = "app=hybrid-stock-omnichannel-suite"
$BudgetCapUsd = 50
$DeletionProtection = ($EnvName -eq "prod")

if (-not $DryRun) {
    if ($env:ENABLE_LIVE_INFRA -ne "1") {
        [Console]::Error.WriteLine("Refusing live infrastructure action '$Verb' for env '$EnvName': pass --dry-run for offline preview or set ENABLE_LIVE_INFRA=1 with OpenTofu installed.")
        exit 1
    }
    if ($Verb -eq "destroy" -and $DeletionProtection) {
        [Console]::Error.WriteLine("Refusing live destroy on '$EnvName': deletion protection is enabled.")
        exit 1
    }
    $tofuCmd = Get-Command tofu -ErrorAction SilentlyContinue
    if (-not $tofuCmd) {
        [Console]::Error.WriteLine("Refusing live infrastructure action '$Verb': 'tofu' binary is not installed on PATH.")
        exit 1
    }
    foreach ($dir in @("infra/gcp", "infra/aws", "infra/atlas")) {
        $targetDir = Join-Path $RepoRoot $dir
        & $tofuCmd.Source "-chdir=$targetDir" init -input=false
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
        switch ($Verb) {
            "preview" { & $tofuCmd.Source "-chdir=$targetDir" plan -input=false }
            "create"  { & $tofuCmd.Source "-chdir=$targetDir" apply -input=false -auto-approve }
            "change"  { & $tofuCmd.Source "-chdir=$targetDir" apply -input=false -auto-approve }
            "destroy" { & $tofuCmd.Source "-chdir=$targetDir" destroy -input=false -auto-approve }
        }
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    }
}

$delProtStr = if ($DeletionProtection) { "true" } else { "false" }
$dryRunStr = if ($DryRun) { "true" } else { "false" }
if ($AsJson) {
    $jsonOut = "{`"verb`":`"$Verb`",`"env`":`"$EnvName`",`"project_slug`":`"$ProjectSlug`",`"teardown_label`":`"$TeardownLabel`",`"deletion_protection`":$delProtStr,`"budget_cap_usd`":$BudgetCapUsd,`"dry_run`":$dryRunStr,`"status`":`"ok`"}"
    Write-Output $jsonOut
} else {
    Write-Output "verb=$Verb env=$EnvName project_slug=$ProjectSlug teardown_label=$TeardownLabel deletion_protection=$delProtStr budget_cap_usd=$BudgetCapUsd dry_run=$dryRunStr status=ok"
}
