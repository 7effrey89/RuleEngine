SET NOCOUNT ON;
SET XACT_ABORT ON;

BEGIN TRANSACTION;

CREATE TABLE dbo.Rules
(
    RuleID int NOT NULL CONSTRAINT PK_Rules PRIMARY KEY,
    RuleType varchar(100) NOT NULL,
    RuleName varchar(100) NOT NULL,
    RuleVersion int NULL,
    Param nvarchar(max) NULL,
    Scope nvarchar(max) NULL,
    Priority int NOT NULL,
    IsActive bit NOT NULL CONSTRAINT DF_Rules_IsActive DEFAULT (1),
    Description nvarchar(max) NULL,
    CONSTRAINT CK_Rules_Param_ISJSON CHECK (ISJSON(Param) = 1),
    CONSTRAINT CK_Rules_Scope_ISJSON CHECK (ISJSON(Scope) = 1)
);

INSERT INTO dbo.Rules
    (RuleID, RuleType, RuleName, RuleVersion, Param, Scope, Priority, IsActive, Description)
VALUES
    (1, 'Pipeline Type', 'Linear Distribution', 1,
     N'{}', N'{}', 0, 1,
     N'Global default: weights each monthly production amount by Winchance / 100.'),
    (2, 'Pipeline Type', 'S-Curve Distribution', 1,
     N'{"cohort1":10,"cohort2":35,"cohort3":111,"cohort4":20}',
     N'{"Department":"Engineering"}', 100, 1,
     N'Engineering override: multiplies monthly production by the configured S-Curve cohort multiplier.'),
    (3, 'Other', 'Example Adjustment', 1,
     N'{"factor":1.1}', N'{}', 0, 1,
     N'Global example adjustment with factor 1.1; no calculation is implemented yet.'),
    (4, 'Pipeline Type', 'S-Curve Distribution', 1,
     N'{"cohort1":100,"cohort2":200,"cohort3":300,"cohort4":400}',
     N'{"ProjectID":"1005"}', 300, 1,
     N'Project 1005 override: multiplies monthly production by the configured S-Curve cohort multiplier.'),
    (5, 'Pipeline Type', 'S-Curve Distribution', 1,
     N'{"cohort1":1,"cohort2":2,"cohort3":3,"cohort4":4}',
     N'{"ProjectID":"1001","Department":"Engineering"}', 200, 1,
     N'Project 1001 in Engineering override: multiplies monthly production by the configured S-Curve cohort multiplier.'),
    (6, 'Pipeline Type', 'S-Curve Distribution', 1,
     N'{"cohort1":5,"cohort2":6,"cohort3":7,"cohort4":8}',
     N'{"ProjectID":"1001","Department":"Engineering"}', 1000, 0,
     N'Disabled high-priority S-Curve test for project 1001 in Engineering.');

COMMIT TRANSACTION;
