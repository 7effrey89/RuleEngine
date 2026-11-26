param(
    [Parameter(Mandatory = $true)]
    [guid]$WorkspaceId,
    [switch]$AllowOverwrite
)

$ErrorActionPreference = 'Stop'
$api = 'https://api.fabric.microsoft.com/v1'

function Invoke-Fabric {
    param([string]$Method, [string]$Path, $Body, [string]$Skill = 'spark-cli')
    $token = az account get-access-token --resource https://api.fabric.microsoft.com --query accessToken --output tsv
    if ($LASTEXITCODE -ne 0) { throw 'Could not acquire a Fabric access token.' }
    $headers = @{ Authorization = "Bearer $token"; 'x-ms-fabric-skill' = $Skill }
    $uri = if ($Path.StartsWith('https://')) { $Path } else { "$api/$Path" }
    $request = @{ Method = $Method; Uri = $uri; Headers = $headers; TimeoutSec = 90 }
    if ($null -ne $Body) {
        $request.ContentType = 'application/json'
        $request.Body = [Text.Encoding]::UTF8.GetBytes(($Body | ConvertTo-Json -Depth 100 -Compress))
    }
    $response = Invoke-WebRequest @request
    if ($response.StatusCode -eq 202) {
        $location = [string]($response.Headers.Location | Select-Object -First 1)
        if (-not $location) { throw 'Fabric returned 202 without an operation Location.' }
        $deadline = (Get-Date).AddMinutes(10)
        do {
            if ((Get-Date) -ge $deadline) { throw "Timed out waiting for $location" }
            Start-Sleep -Seconds 5
            $operation = Invoke-RestMethod -Uri $location -Headers $headers -TimeoutSec 90
            if ($operation.status -in @('Failed', 'Cancelled')) {
                throw ($operation | ConvertTo-Json -Depth 20 -Compress)
            }
        } while ($operation.status -ne 'Succeeded')
        if ($Path -match 'updateDefinition') { return }
        return Invoke-RestMethod -Uri "$location/result" -Headers $headers -TimeoutSec 90
    }
    if ($response.Content) { return $response.Content | ConvertFrom-Json }
}

function Get-WorkspaceItems {
    $items = @()
    $path = "workspaces/$WorkspaceId/items"
    do {
        $page = Invoke-Fabric -Method GET -Path $path
        $items += $page.value
        $path = $page.continuationUri
    } while ($path)
    return $items
}

function Get-OneItem {
    param($Items, [string]$Name, [string]$Type)
    $matches = @($Items | Where-Object { $_.displayName -ceq $Name -and $_.type -eq $Type })
    if ($matches.Count -ne 1) { throw "Expected one $Type named $Name, found $($matches.Count)." }
    return $matches[0]
}

function Set-NotebookRulesConnection {
    param($Notebook, [string]$Server, [string]$Database)
    if ($Server -notmatch '^[A-Za-z0-9.-]+$' -or
        $Database -notmatch '^[A-Za-z0-9_.-]+$') {
        throw 'RuleDatabase returned an invalid SQL server or database name.'
    }
    $parameters = @($Notebook.cells | Where-Object { $_.metadata.tags -contains 'parameters' })
    if ($parameters.Count -ne 1) { throw 'Expected exactly one notebook parameter cell.' }
    if ($parameters[0].source -is [string]) {
        $parameters[0].source = @($parameters[0].source -split "(?<=`n)")
    }
    $source = $parameters[0].source
    foreach ($entry in @(
        @{ Name = 'rules_server'; Value = $Server },
        @{ Name = 'rules_database'; Value = $Database }
    )) {
        $matches = @(for ($i = 0; $i -lt $source.Count; $i++) {
            if ($source[$i] -match "^$($entry.Name)\s*=") { $i }
        })
        if ($matches.Count -ne 1) { throw "Expected one $($entry.Name) notebook parameter." }
        $literal = ConvertTo-Json -InputObject $entry.Value -Compress
        $source[$matches[0]] = "$($entry.Name) = $literal`n"
    }
}

function Publish-Definition {
    param([string]$Name, [string]$Type, [string]$PartPath, [string]$Content, [string]$Format)
    $definition = @{ parts = @(@{
        path = $PartPath
        payload = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($Content))
        payloadType = 'InlineBase64'
    }) }
    if ($Format) { $definition.format = $Format }
    $existing = @($script:items | Where-Object { $_.displayName -ceq $Name -and $_.type -eq $Type })
    if ($existing.Count -gt 1) { throw "Multiple $Type items named $Name." }
    if ($existing.Count -eq 1) {
        if (-not $AllowOverwrite) { throw "$Name already exists; use -AllowOverwrite to replace its definition." }
        $item = $existing[0]
        Invoke-Fabric -Method POST -Path "workspaces/$WorkspaceId/items/$($item.id)/updateDefinition" `
            -Body @{ definition = $definition } | Out-Null
    } else {
        $item = Invoke-Fabric -Method POST -Path "workspaces/$WorkspaceId/items" `
            -Body @{ displayName = $Name; type = $Type; definition = $definition }
    }
    if (-not $item.id) { throw "No item ID was returned for $Name." }
    Write-Host "Published $Name ($($item.id))"
    return $item
}

$workspace = Invoke-Fabric -Method GET -Path "workspaces/$WorkspaceId"
if (-not $workspace.capacityId) { throw 'The workspace has no assigned capacity.' }
$script:items = @(Get-WorkspaceItems)
$lakehouse = Get-OneItem -Items $items -Name 'Forecast_Lakehouse' -Type 'Lakehouse'
Get-OneItem -Items $items -Name 'CowiWarehouse' -Type 'Warehouse' | Out-Null
$rulesItem = Get-OneItem -Items $items -Name 'RuleDatabase' -Type 'SQLDatabase'
if (-not $AllowOverwrite) {
    $existing = @($items | Where-Object {
        $_.displayName -ceq 'PipelineCalculation' -and $_.type -eq 'Notebook'
    })
    if ($existing.Count) {
        throw 'PipelineCalculation already exists; use -AllowOverwrite to replace its definition.'
    }
}
$rulesDatabase = Invoke-Fabric -Method GET `
    -Path "workspaces/$WorkspaceId/sqlDatabases/$($rulesItem.id)" -Skill 'sqldb-cli'
$rulesServer = ([string]$rulesDatabase.properties.serverFqdn) -replace ',1433$', ''
$rulesDatabaseName = [string]$rulesDatabase.properties.databaseName

$notebook = Get-Content -Raw "$PSScriptRoot\PipelineCalculation.ipynb" | ConvertFrom-Json -AsHashtable
if (-not $notebook.metadata.dependencies) { $notebook.metadata.dependencies = @{} }
$notebook.metadata.dependencies.lakehouse = @{
    default_lakehouse = $lakehouse.id
    default_lakehouse_name = $lakehouse.displayName
    default_lakehouse_workspace_id = $WorkspaceId
    known_lakehouses = @(@{ id = $lakehouse.id })
}
Set-NotebookRulesConnection -Notebook $notebook -Server $rulesServer -Database $rulesDatabaseName
$content = $notebook | ConvertTo-Json -Depth 100
$calculationNotebook = Publish-Definition -Name 'PipelineCalculation' -Type Notebook `
    -PartPath 'notebook-content.ipynb' -Content $content -Format ipynb

@{
    workspaceId = $WorkspaceId
    lakehouseId = $lakehouse.id
    calculationNotebookId = $calculationNotebook.id
} | ConvertTo-Json
