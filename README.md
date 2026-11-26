# Fabric rule-based forecast

This project deploys a Pipeline Type notebook to an existing
Microsoft Fabric workspace. The notebook reads monthly project rows and active
SQL rules, selects the highest-priority matching rule, and appends the
forecast to a Lakehouse fact table.

## Prerequisites

- A Fabric workspace with an active capacity and permission to create items.
- Access to read and write the SQL database, Warehouse, and Lakehouse.
- PowerShell 7 and Azure CLI, signed in to the correct tenant with `az login`.
- In the workspace, create:
  - a **SQL database** named `RuleDatabase`;
  - a **Warehouse** named `CowiWarehouse`;
  - a schema-enabled **Lakehouse** named `Forecast_Lakehouse`, with a `dbo` schema.

Names are case-sensitive in the deployment script. Use your own workspace:
the project does not include credentials or another workspace's connections.

## Deploy to a new workspace

1. In `RuleDatabase`'s SQL query editor, run [Rules.sql](Rules.sql). This creates
   `dbo.Rules` and its example rules.
2. In `CowiWarehouse`'s SQL query editor, run [CowiPipeline.sql](CowiPipeline.sql).
   This creates `dbo.CowiPipeline` with sample monthly rows.
3. From the project directory, run:

   ```powershell
   az login
   .\Deploy-Forecast.ps1 -WorkspaceId "<your-workspace-guid>"
   ```

   The script discovers `RuleDatabase`'s SQL endpoint, creates the `PipelineCalculation`
   notebook bound to your Lakehouse. It does not execute the forecast.
4. Open `PipelineCalculation` in Fabric to inspect it, then run the notebook.
   The run appends to `Forecast_Lakehouse.dbo.fct_cowipipeline`; each run uses a
   new timestamp RunID.

The SQL scripts create tables and seed data; they are **not** safe to rerun on
existing tables.

By default, deployment stops if the notebook already exists.
To intentionally **replace the existing notebook definition**, use `-AllowOverwrite`;
this can overwrite edits in Fabric. It does not recreate SQL tables or delete
forecast data.

[PipelineCalculation.ipynb](PipelineCalculation.ipynb) is the notebook source and can also be
imported into Fabric manually. When importing it, set `rules_server` and
`rules_database` to your SQL database's connection values and attach the
Lakehouse. Keep workspace bindings, SQL connection values, and execution
outputs out of the copy you share through Git. The old workspace-specific
notebook copy in `support`, local VS Code settings, Python caches, and local
environment files are ignored by Git.

## Verification

Run local regression tests with:

```powershell
python -B -m unittest discover -s support -p "test_*.py" -v
```

These tests do not run Spark or deploy to Fabric. After running a forecast,
[Verify-Forecast.sql](support/Verify-Forecast.sql) checks the example seed configuration
from the Warehouse SQL query editor. Its expected rule IDs apply to the supplied
seed data; update it if you change the rules. The query requires the Lakehouse
and SQL database analytics endpoints to be accessible and synchronized.
