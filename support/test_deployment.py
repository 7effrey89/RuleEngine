import base64
import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
PWSH = shutil.which("pwsh")


@unittest.skipUnless(PWSH, "PowerShell 7 is required to test the deployment script")
class DeploymentTests(unittest.TestCase):
    def test_shareable_notebook_has_no_outputs_or_workspace_bindings(self):
        notebook = json.loads((ROOT / "PipelineCalculation.ipynb").read_text(encoding="utf-8"))
        self.assertNotIn("lakehouse", notebook["metadata"].get("dependencies", {}))
        params = next(cell for cell in notebook["cells"] if "parameters" in cell["metadata"].get("tags", []))
        source = "".join(params["source"])
        self.assertIn('rules_server = ""', source)
        self.assertIn('rules_database = ""', source)
        for cell in notebook["cells"]:
            self.assertFalse(cell.get("outputs"))
            self.assertIsNone(cell.get("execution_count"))

    def deploy_with_mock_fabric(
        self, existing="", server="friend.example.database.fabric.microsoft.com,1433",
        database="RuleDatabase-friend", allow_overwrite=False,
    ):
        script = r"""
$ErrorActionPreference = 'Stop'
$tokens = $null; $errors = $null
$ast = [Management.Automation.Language.Parser]::ParseFile(
    (Join-Path $env:PROJECT_DIR 'Deploy-Forecast.ps1'), [ref]$tokens, [ref]$errors)
if ($errors.Count) { throw ($errors | Out-String) }
foreach ($definition in $ast.EndBlock.Statements |
    Where-Object { $_ -is [Management.Automation.Language.FunctionDefinitionAst] }) {
    . ([scriptblock]::Create($definition.Extent.Text))
}
$WorkspaceId = '11111111-1111-1111-1111-111111111111'
$AllowOverwrite = $env:ALLOW_OVERWRITE -eq '1'
$script:posts = [Collections.Generic.List[object]]::new()
$script:updates = [Collections.Generic.List[object]]::new()
function Invoke-Fabric {
    param([string]$Method, [string]$Path, $Body, [string]$Skill = 'spark-cli')
    if ($Method -eq 'GET' -and $Path -eq "workspaces/$WorkspaceId") {
        return @{ capacityId = 'capacity' }
    }
    if ($Method -eq 'GET' -and $Path -eq "workspaces/$WorkspaceId/items") {
        $items = @(
            @{ id = 'lakehouse-id'; displayName = 'Forecast_Lakehouse'; type = 'Lakehouse' },
            @{ id = 'warehouse-id'; displayName = 'CowiWarehouse'; type = 'Warehouse' },
            @{ id = 'database-id'; displayName = 'RuleDatabase'; type = 'SQLDatabase' }
        )
        if ($env:EXISTING -eq 'notebook') {
            $items += @{ id = 'old-notebook'; displayName = 'PipelineCalculation'; type = 'Notebook' }
        }
        return @{ value = $items }
    }
    if ($Method -eq 'GET' -and $Path -eq "workspaces/$WorkspaceId/sqlDatabases/database-id") {
        return @{ properties = @{
            serverFqdn = $env:SERVER_FQDN
            databaseName = $env:DATABASE_NAME
        } }
    }
    if ($Method -eq 'POST' -and $Path -eq "workspaces/$WorkspaceId/items") {
        $script:posts.Add($Body)
        if ($Body.type -eq 'Notebook') { return @{ id = 'new-notebook-id' } }
    }
    if ($Method -eq 'POST' -and $Path -match '/items/old-notebook/updateDefinition$') {
        $script:updates.Add(@{ path = $Path; body = $Body })
        return
    }
    throw "Unexpected mock Fabric request: $Method $Path"
}
$statements = $ast.EndBlock.Statements
$start = -1
for ($i = 0; $i -lt $statements.Count; $i++) {
    if ($statements[$i].Extent.Text -match '^\$workspace\s*=') { $start = $i; break }
}
if ($start -lt 0) { throw 'Deployment entry point not found.' }
$body = ($statements[$start..($statements.Count - 1)] | ForEach-Object { $_.Extent.Text }) -join "`n"
$body = $body.Replace('$PSScriptRoot', '$env:PROJECT_DIR')
$failure = $null
try { & ([scriptblock]::Create($body)) | Out-Null } catch { $failure = $_.Exception.Message }
@{ error = $failure; posts = $script:posts.ToArray(); updates = $script:updates.ToArray() } | ConvertTo-Json -Depth 100 -Compress
"""
        env = {
            **os.environ, "PROJECT_DIR": str(ROOT), "EXISTING": existing,
            "SERVER_FQDN": server, "DATABASE_NAME": database,
            "ALLOW_OVERWRITE": "1" if allow_overwrite else "0",
        }
        result = subprocess.run(
            [PWSH, "-NoProfile", "-NonInteractive", "-Command", script],
            env=env, capture_output=True, text=True, check=True,
        )
        return json.loads(result.stdout.strip().splitlines()[-1])

    def test_deploy_binds_the_destination_workspace_and_sql_database(self):
        result = self.deploy_with_mock_fabric()
        self.assertIsNone(result["error"])
        self.assertEqual(len(result["posts"]), 1)
        self.assertEqual(result["posts"][0]["type"], "Notebook")
        self.assertEqual(result["posts"][0]["displayName"], "PipelineCalculation")
        notebook = json.loads(base64.b64decode(result["posts"][0]["definition"]["parts"][0]["payload"]))
        params = next(cell for cell in notebook["cells"] if "parameters" in cell["metadata"].get("tags", []))
        source = "".join(params["source"])
        self.assertIn('rules_server = "friend.example.database.fabric.microsoft.com"', source)
        self.assertIn('rules_database = "RuleDatabase-friend"', source)
        lakehouse = notebook["metadata"]["dependencies"]["lakehouse"]
        self.assertEqual(lakehouse["default_lakehouse"], "lakehouse-id")
        self.assertEqual(lakehouse["default_lakehouse_workspace_id"], "11111111-1111-1111-1111-111111111111")

    def test_existing_notebook_stops_before_any_write(self):
        result = self.deploy_with_mock_fabric(existing="notebook")
        self.assertIn("already exists", result["error"])
        self.assertEqual(result["posts"], [])
        self.assertEqual(result["updates"], [])

    def test_explicit_overwrite_updates_existing_notebook(self):
        result = self.deploy_with_mock_fabric(existing="notebook", allow_overwrite=True)
        self.assertIsNone(result["error"])
        self.assertEqual(result["posts"], [])
        self.assertEqual(len(result["updates"]), 1)
        self.assertIn("/old-notebook/updateDefinition", result["updates"][0]["path"])

    def test_invalid_or_missing_connection_stops_before_any_write(self):
        for server, database in (
            ("", "RuleDatabase-friend"),
            ("bad-host;other=value", "RuleDatabase-friend"),
            ("friend.example", ""),
            ("friend.example", 'bad"name'),
        ):
            with self.subTest(server=server, database=database):
                result = self.deploy_with_mock_fabric(server=server, database=database)
                self.assertIn("invalid SQL server or database name", result["error"])
                self.assertEqual(result["posts"], [])
                self.assertEqual(result["updates"], [])


if __name__ == "__main__":
    unittest.main()
