SET NOCOUNT ON;

BEGIN TRY
BEGIN TRANSACTION;

CREATE TABLE dbo.CowiPipeline
(
    ProjectID int NOT NULL,
    ProjectStart datetime2(6) NOT NULL,
    ProjectEnd datetime2(6) NOT NULL,
    Duration int NOT NULL,
    CowiOwnProduction float NOT NULL,
    Winchance float NOT NULL,
    Department varchar(100) NOT NULL,
    ForecastMonth date NOT NULL
);

INSERT INTO dbo.CowiPipeline
    (ProjectID, ProjectStart, ProjectEnd, Duration,
     CowiOwnProduction, Winchance, Department, ForecastMonth)
-- Vary monthly dummy amounts around the average while preserving each project total.
SELECT
    ProjectID, ProjectStart, ProjectEnd,
    CASE
        WHEN ROUND(DATEDIFF_BIG(SECOND, ProjectStart, ProjectEnd)
                   / 86400.0 / 30.4375, 0) < 1 THEN 1
        ELSE CAST(ROUND(DATEDIFF_BIG(SECOND, ProjectStart, ProjectEnd)
                        / 86400.0 / 30.4375, 0) AS int)
    END,
    ROUND(
        CowiOwnProduction / (DATEDIFF(MONTH, ProjectStart, ProjectEnd) + 1)
        * (1.0 + 0.02 * (2 * m.value - DATEDIFF(MONTH, ProjectStart, ProjectEnd))),
        2),
    Winchance, Department,
    CAST(DATEADD(MONTH, m.value,
                 DATEFROMPARTS(YEAR(ProjectStart), MONTH(ProjectStart), 1)) AS date)
FROM (VALUES
    (1001, CAST('2027-01-01' AS datetime2(6)), CAST('2027-12-31' AS datetime2(6)),
     CAST(1200000 AS float), CAST(80 AS float), 'Engineering'),
    (1002, CAST('2027-01-01' AS datetime2(6)), CAST('2027-12-31' AS datetime2(6)),
     1200000, 80, 'Finance'),
    (1003, CAST('2027-02-01' AS datetime2(6)), CAST('2027-05-31' AS datetime2(6)),
     400000, 50, 'Engineering'),
    (1004, CAST('2027-03-15' AS datetime2(6)), CAST('2027-08-14' AS datetime2(6)),
     600000, 25, 'Finance'),
    (1005, CAST('2027-01-01' AS datetime2(6)), CAST('2027-01-10' AS datetime2(6)),
     50000, 100, 'Sales'),
    (1006, CAST('2027-05-01' AS datetime2(6)), CAST('2027-06-30' AS datetime2(6)),
     200000, 0, 'Finance'),
    (1007, CAST('2027-01-01' AS datetime2(6)), CAST('2027-07-31' AS datetime2(6)),
     700000, 60, 'Engineering'),
    (1008, CAST('2027-04-01' AS datetime2(6)), CAST('2027-04-30' AS datetime2(6)),
     90000, 40, 'Engineering')
) AS d(ProjectID, ProjectStart, ProjectEnd, CowiOwnProduction, Winchance, Department)
CROSS APPLY GENERATE_SERIES(0, DATEDIFF(MONTH, ProjectStart, ProjectEnd)) AS m;

COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
