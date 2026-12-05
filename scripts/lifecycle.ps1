$ErrorActionPreference = "Stop"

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

if ($AsJson) {
    $delProtStr = if ($DeletionProtection) { "true" } else { "false" }
    $dryRunStr = if ($DryRun) { "true" } else { "false" }
    $jsonOut = "{`"verb`":`"$Verb`",`"env`":`"$EnvName`",`"project_slug`":`"$ProjectSlug`",`"teardown_label`":`"$TeardownLabel`",`"deletion_protection`":$delProtStr,`"budget_cap_usd`":$BudgetCapUsd,`"dry_run`":$dryRunStr,`"status`":`"ok`"}"
    Write-Output $jsonOut
} else {
    $delProtStr = if ($DeletionProtection) { "true" } else { "false" }
    $dryRunStr = if ($DryRun) { "true" } else { "false" }
    Write-Output "verb=$Verb env=$EnvName project_slug=$ProjectSlug teardown_label=$TeardownLabel deletion_protection=$delProtStr budget_cap_usd=$BudgetCapUsd dry_run=$dryRunStr status=ok"
}
