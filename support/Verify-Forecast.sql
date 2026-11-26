-- Run after a forecast using the monthly source. Historical snapshots are not recalculated.
SET NOCOUNT ON;

DECLARE @RunID varchar(100) = (
    SELECT TOP (1) RunID
    FROM Forecast_Lakehouse.dbo.fct_cowipipeline
    GROUP BY RunID
    ORDER BY MAX(Rundatetime) DESC, RunID DESC
);

IF TRY_CONVERT(datetime2(6), @RunID, 127) IS NULL OR @RunID NOT LIKE '%T%Z'
    THROW 51007, 'Expected a UTC initiation timestamp as the latest RunID.', 1;

IF (SELECT COUNT(*) FROM Forecast_Lakehouse.dbo.fct_cowipipeline WHERE RunID = @RunID)
    <> (SELECT COUNT(*) FROM dbo.CowiPipeline)
    THROW 51000, 'Expected one forecast row per monthly source row.', 1;

IF EXISTS (
    SELECT ProjectID, ForecastMonth, RunID
    FROM Forecast_Lakehouse.dbo.fct_cowipipeline
    GROUP BY ProjectID, ForecastMonth, RunID
    HAVING COUNT(*) <> 1
)
    THROW 51002, 'Duplicate project-month-run fact keys.', 1;

IF EXISTS (
    SELECT 1
    FROM Forecast_Lakehouse.dbo.fct_cowipipeline
    WHERE RunID = @RunID AND (
          RuleID <> CASE WHEN ProjectID = 1005 THEN 4
                         WHEN ProjectID = 1001 AND Department = 'Engineering' THEN 5
                         WHEN Department = 'Engineering' THEN 2 ELSE 1 END
       OR [Rule] <> CASE WHEN ProjectID = 1005 OR Department = 'Engineering'
                        THEN 'S-Curve Distribution_V1'
                        ELSE 'Linear Distribution_V1' END
       OR RuleVersion <> 1)
)
    THROW 51003, 'A project used the wrong winning rule.', 1;

IF EXISTS (
    SELECT 1
    FROM Forecast_Lakehouse.dbo.fct_cowipipeline AS f
    INNER JOIN RuleDatabase.dbo.Rules AS r ON f.RuleID = r.RuleID
    WHERE f.RunID = @RunID AND ABS(f.Weighted_Pipeline -
        CASE WHEN f.RuleName = 'Linear Distribution'
             THEN f.CowiOwnProduction * (f.Winchance / 100.0)
             ELSE f.CowiOwnProduction
                  * CAST(JSON_VALUE(r.Param, CONCAT('$.cohort', f.Cohort)) AS float)
        END) > 0.000001
)
    THROW 51004, 'A forecast value differs from the selected rule inputs.', 1;

IF EXISTS (
    SELECT 1
    FROM dbo.CowiPipeline AS p
    LEFT JOIN (
        SELECT ProjectID, ForecastMonth, CowiOwnProduction, Winchance
        FROM Forecast_Lakehouse.dbo.fct_cowipipeline
        WHERE RunID = @RunID
    ) AS f ON p.ProjectID = f.ProjectID AND p.ForecastMonth = f.ForecastMonth
    WHERE f.ProjectID IS NULL
       OR ABS(f.CowiOwnProduction - p.CowiOwnProduction) > 0.000001
       OR f.Winchance <> p.Winchance
)
    THROW 51005, 'Monthly source rows or amounts differ from the forecast snapshot.', 1;

IF EXISTS (
    SELECT 1
    FROM Forecast_Lakehouse.dbo.fct_cowipipeline
    WHERE RunID = @RunID AND (
          (RuleName = 'Linear Distribution' AND Cohort IS NOT NULL)
       OR (RuleName = 'S-Curve Distribution' AND
           (Cohort IS NULL OR Cohort <> 1 + FLOOR((MonthNumber - 1) * 4.0
                              / (DATEDIFF(MONTH, ProjectStart, ProjectEnd) + 1))))
       OR ForecastMonth <> DATEADD(MONTH, MonthNumber - 1,
                                   DATEFROMPARTS(YEAR(ProjectStart), MONTH(ProjectStart), 1))
       OR MonthNumber NOT BETWEEN 1 AND DATEDIFF(MONTH, ProjectStart, ProjectEnd) + 1
       OR Rundatetime IS NULL OR RunID IS NULL)
)
    THROW 51006, 'Invalid monthly bucket, cohort or run metadata.', 1;

SELECT
    COUNT(*) AS ForecastRows,
    COUNT(DISTINCT ProjectID) AS Projects,
    COUNT(DISTINCT RunID) AS RetainedRuns,
    @RunID AS LatestRunID,
    'PASS' AS Validation
FROM Forecast_Lakehouse.dbo.fct_cowipipeline;
