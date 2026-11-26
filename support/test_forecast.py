import ast
import json
import math
import re
import unittest
from datetime import date, datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

NOTEBOOK_SOURCE = Path(__file__).resolve().parent.parent / "PipelineCalculation.ipynb"


def read_notebook_source():
    notebook = json.loads(NOTEBOOK_SOURCE.read_text(encoding="utf-8"))
    sections = []
    for cell in notebook["cells"]:
        source = cell["source"]
        source = source if isinstance(source, str) else "".join(source)
        if cell["cell_type"] == "markdown":
            sections.append("# %% [markdown]\n" + "\n".join("# " + line for line in source.splitlines()))
        else:
            marker = "# %% [parameters]" if "parameters" in cell.get("metadata", {}).get("tags", []) else "# %%"
            sections.append(marker + "\n" + source)
    return "\n".join(sections)


class NumericType:
    pass


class IntegralType(NumericType):
    def __init__(self, name):
        self.name = name

    def typeName(self):
        return self.name


def load_helpers():
    source = read_notebook_source()
    tree = ast.parse(source)
    functions = [node for node in tree.body if isinstance(node, ast.FunctionDef)]
    namespace = {"json": json, "math": math, "re": re, "IntegralType": IntegralType}
    exec(compile(ast.Module(body=functions, type_ignores=[]), "PipelineCalculation.ipynb", "exec"), namespace)
    return namespace


class RuleInputTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        helpers = load_helpers()
        cls.parse_rules = staticmethod(helpers["parse_rules"])
        cls.validate_implementations = staticmethod(helpers["validate_implementations"])
        cls.validate_s_curve_params = staticmethod(helpers["validate_s_curve_params"])
        cls.convert_scope_value = staticmethod(helpers["convert_scope_value"])

    def rule(self, **overrides):
        rule = {
            "RuleID": 1, "RuleType": "Pipeline Type", "RuleName": "Linear Distribution",
            "RuleVersion": 1, "Param": "{}", "Scope": "{}", "Priority": 0, "IsActive": True,
        }
        return {**rule, **overrides}

    def test_scope_and_cohort_parameters_preserve_input(self):
        params = {"cohort1": 2, "cohort2": 7, "cohort3": 13, "cohort4": 3}
        rules = [
            self.rule(),
            self.rule(
                RuleID=2, RuleName="S-Curve Distribution", Priority=100,
                Scope='{"Department":"Engineering"}', Param=json.dumps(params),
            ),
        ]
        result = self.parse_rules(rules, "Pipeline Type")
        self.assertEqual(result[0]["Scope"], {})
        self.assertEqual(result[1]["Scope"], {"Department": "Engineering"})
        self.assertEqual(result[1]["Param"], params)
        self.validate_s_curve_params(result[1]["Param"])

    def test_inactive_high_priority_rule_is_excluded(self):
        rules = [
            self.rule(),
            self.rule(RuleID=6, RuleName="S-Curve Distribution", Priority=1000, IsActive=False),
        ]
        result = self.parse_rules(rules, "Pipeline Type")
        self.assertEqual([rule["RuleID"] for rule in result], [1])

    def test_integer_scope_strings_are_converted_without_affecting_other_types(self):
        integer = IntegralType("integer")
        for value, expected in (("1001", 1001), (" +001 ", 1), ("-2147483648", -2147483648), (1001, 1001)):
            with self.subTest(value=value):
                self.assertEqual(self.convert_scope_value(value, integer, "ProjectID", 4), expected)
        self.assertEqual(self.convert_scope_value("001", object(), "Department", 4), "001")
        self.assertIsNone(self.convert_scope_value(None, integer, "ProjectID", 4))

    def test_invalid_integer_scope_strings_are_rejected(self):
        for value in ("", "1.5", "1e3", "abc", "2147483648", "-2147483649", "9" * 5000):
            with self.subTest(value=value[:25]), self.assertRaisesRegex(ValueError, "Rule 4 scope value for ProjectID"):
                self.convert_scope_value(value, IntegralType("integer"), "ProjectID", 4)

    def test_multiple_scope_fields_filter_with_and(self):
        source = read_notebook_source()
        selection = source.split("candidates = []", 1)[1].split("matches = ", 1)[0]
        selection = "candidates = []" + selection

        class Expr:
            def __init__(self, value):
                self.value = value

            def eqNullSafe(self, other):
                return Expr(lambda row: self.value(row) == other.value(row))

            def __and__(self, other):
                return Expr(lambda row: self.value(row) and other.value(row))

        class Frame:
            def __init__(self, rows):
                self.rows = rows

            def filter(self, condition):
                return Frame([row for row in self.rows if condition.value(row)])

            def withColumn(self, name, value):
                return self

        class StringType:
            pass

        class OtherType:
            pass

        functions = SimpleNamespace(
            lit=lambda value: Expr(lambda row: value),
            col=lambda name: Expr(lambda row: row[name.strip("`")]),
        )
        rows = [
            {"ProjectID": 1001, "Department": "Engineering", "Duration": 12},
            {"ProjectID": 1001, "Department": "Finance", "Duration": 12},
            {"ProjectID": 1002, "Department": "Engineering", "Duration": 12},
            {"ProjectID": 1001, "Department": "Engineering", "Duration": 6},
        ]
        rule = self.parse_rules([self.rule(Scope='{"ProjectID":"1001","Department":"Engineering","Duration":12}')],
                                "Pipeline Type")[0]
        namespace = {
            "F": functions, "projects": Frame(rows), "rules": [rule],
            "source_types": {"ProjectID": IntegralType("integer"), "Department": StringType(),
                             "Duration": IntegralType("integer")},
            "StringType": StringType, "NumericType": NumericType,
            "BooleanType": OtherType, "DateType": OtherType, "TimestampType": OtherType,
            "convert_scope_value": self.convert_scope_value,
        }
        exec(compile(selection, "PipelineCalculation.ipynb", "exec"), namespace)
        self.assertEqual(namespace["candidates"][0].rows, [rows[0]])

    def test_rejects_invalid_shared_rule_configuration(self):
        cases = [
            [],
            [self.rule(RuleVersion=None)],
            [self.rule(), self.rule()],
            [self.rule(Scope='{"Department":["Engineering"]}')],
            [self.rule(Param=None)],
            [self.rule(RuleName="")],
            [self.rule(RuleType="Another Type")],
            [self.rule(IsActive=False)],
        ]
        for records in cases:
            with self.subTest(records=records), self.assertRaises(ValueError):
                self.parse_rules(records, "Pipeline Type")

    def test_rule_cells_must_register_each_active_implementation(self):
        implemented = {("Linear Distribution", 1), ("S-Curve Distribution", 1)}
        self.validate_implementations(self.parse_rules([self.rule()], "Pipeline Type"), implemented)
        for rule in (self.rule(RuleVersion=2), self.rule(RuleName="Unsupported")):
            rules = self.parse_rules([self.rule(), {**rule, "RuleID": 2}], "Pipeline Type")
            with self.subTest(rule=rule), self.assertRaisesRegex(ValueError, "Unsupported calculation"):
                self.validate_implementations(rules, implemented)

    def test_s_curve_cell_rejects_invalid_parameters(self):
        valid = {"cohort1": 10, "cohort2": 35, "cohort3": 111, "cohort4": 20}
        cases = [
            {"cohort1": 10},
            {**valid, "extra": 1},
            *({**valid, "cohort1": value} for value in (True, "10", None, -1, float("nan"))),
        ]
        for params in cases:
            with self.subTest(params=params), self.assertRaises(ValueError):
                self.validate_s_curve_params(params)


class RunMetadataTests(unittest.TestCase):
    def test_parameter_cell_defaults_to_current_utc_timestamp(self):
        source = read_notebook_source()
        parameter_cell = source.split("# %% [parameters]", 1)[1].split("# %%", 1)[0]
        tree = ast.parse(parameter_cell)
        default = next(
            node for node in tree.body
            if isinstance(node, ast.Assign)
            and any(isinstance(target, ast.Name) and target.id == "run_id" for target in node.targets)
        )
        clock = Mock()
        clock.now.return_value = datetime(2026, 11, 26, 11, 25, 39, 654321, tzinfo=timezone.utc)
        namespace = {"datetime": clock, "timezone": timezone}
        exec(compile(ast.Module(body=[default], type_ignores=[]), "PipelineCalculation.ipynb", "exec"), namespace)
        self.assertEqual(namespace["run_id"], "2026-11-26T11:25:39.654321Z")
        clock.now.assert_called_once_with(timezone.utc)

    def metadata(self, run_id):
        source = read_notebook_source()
        tree = ast.parse(source)
        assignments = [
            node for node in tree.body
            if isinstance(node, ast.Assign)
            and any(
                isinstance(target, ast.Name) and target.id in {"run_id", "run_datetime"}
                for target in node.targets
            )
        ][-2:]
        clock = Mock()
        clock.now.return_value = datetime(2026, 11, 26, 10, 40, 12, 123456, tzinfo=timezone.utc)
        namespace = {"run_id": run_id, "datetime": clock, "timezone": timezone}
        exec(compile(ast.Module(body=assignments, type_ignores=[]), "PipelineCalculation.ipynb", "exec"), namespace)
        clock.now.assert_called_once_with(timezone.utc)
        return namespace

    def test_direct_run_uses_utc_initialization_timestamp(self):
        for value in ("", None):
            with self.subTest(run_id=value):
                result = self.metadata(value)
                self.assertEqual(result["run_id"], "2026-11-26T10:40:12.123456Z")
                self.assertEqual(result["run_datetime"], datetime(2026, 11, 26, 10, 40, 12, 123456))

    def test_explicit_run_id_is_not_replaced_by_notebook_start(self):
        initiated_at = "2026-11-26T10:38:00.7654321Z"
        result = self.metadata(initiated_at)
        self.assertEqual(result["run_id"], initiated_at)
        self.assertGreater(
            result["run_datetime"].replace(tzinfo=timezone.utc),
            datetime.fromisoformat(result["run_id"]),
        )


class MonthlyAmountTests(unittest.TestCase):
    def expression(self, section, column, values):
        source = read_notebook_source()
        cell = source.split(f"# ## {section}", 1)[1].split("# %% [markdown]", 1)[0]
        tree = ast.parse(cell)
        expression = next(
            node.args[1] for node in ast.walk(tree)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
            and node.func.attr == "withColumn" and len(node.args) >= 2
            and isinstance(node.args[0], ast.Constant) and node.args[0].value == column
        )

        class ScalarCasts(ast.NodeTransformer):
            def visit_Call(self, node):
                node = self.generic_visit(node)
                if isinstance(node.func, ast.Attribute) and node.func.attr == "cast":
                    return node.func.value
                return node

        functions = SimpleNamespace(
            col=lambda name: values[name],
            lit=lambda value: value,
            floor=math.floor,
            element_at=lambda items, index: items[index - 1],
            trunc=lambda name, unit: values[name].replace(day=1),
            months_between=lambda end, start: (end.year - start.year) * 12 + end.month - start.month,
        )
        expression = ast.fix_missing_locations(ast.Expression(ScalarCasts().visit(expression)))
        return eval(compile(expression, "PipelineCalculation.ipynb", "eval"), {
            "F": functions, "multipliers": [10, 35, 111, 20],
        })

    def test_linear_uses_monthly_amount_without_dividing_again(self):
        for winchance, expected in ((80, 80000), (0, 0), (100, 100000)):
            with self.subTest(winchance=winchance):
                result = self.expression("Linear Distribution V1", "Weighted_Pipeline", {
                    "CowiOwnProduction": 100000, "Winchance": winchance, "Duration": 12,
                })
                self.assertEqual(result, expected)

    def test_s_curve_multiplies_the_monthly_amount_directly(self):
        result = self.expression("S-Curve Distribution V1", "Weighted_Pipeline", {
            "CowiOwnProduction": 100000, "Cohort": 2, "Duration": 12,
        })
        self.assertEqual(result, 3500000)

    def test_partial_final_month_uses_calendar_position_not_rounded_duration(self):
        position = self.expression("Prepare monthly fact rows", "MonthNumber", {
            "ForecastMonth": date(2027, 8, 1), "ProjectStart": date(2027, 3, 15),
            "Duration": 5,
        })
        self.assertEqual(position, 6)
        cohorts = [
            self.expression("S-Curve Distribution V1", "Cohort", {
                "MonthNumber": month, "_ProjectMonthCount": 6, "Duration": 5,
            })
            for month in range(1, 7)
        ]
        self.assertEqual(cohorts, [1, 1, 2, 3, 3, 4])

    def test_linear_has_no_cohort(self):
        self.assertIsNone(self.expression("Linear Distribution V1", "Cohort", {}))


class PreviewTests(unittest.TestCase):
    def test_rule_cells_display_results_and_keep_compatible_columns(self):
        source = read_notebook_source()
        functions = MagicMock()
        functions.col.return_value = MagicMock()
        for section in ("Linear Distribution V1", "S-Curve Distribution V1"):
            with self.subTest(section=section):
                cell = source.split(f"# ## {section}", 1)[1].split("# %% [markdown]", 1)[0]
                frame = MagicMock()
                frame.filter.return_value = frame
                frame.withColumn.return_value = frame
                frame.drop.return_value = frame
                display = Mock()
                namespace = {
                    "F": functions, "monthly": frame, "calculated": [],
                    "implemented_rules": set(), "expected_months": MagicMock(),
                    "rules": [{"RuleID": 2, "RuleName": "S-Curve Distribution", "RuleVersion": 1,
                               "Param": {"cohort1": 10, "cohort2": 35, "cohort3": 111, "cohort4": 20}}],
                    "math": math, "display": display,
                }
                exec(compile(cell, "PipelineCalculation.ipynb", "exec"), namespace)
                self.assertEqual(namespace["calculated"], [frame])
                self.assertIn((section.removesuffix(" V1"), 1), namespace["implemented_rules"])
                frame.orderBy.assert_called_once_with("ProjectID", "ForecastMonth")
                frame.orderBy.return_value.limit.assert_called_once_with(100)
                display.assert_called_once_with(frame.orderBy.return_value.limit.return_value)
                if section == "S-Curve Distribution V1":
                    frame.drop.assert_called_once_with("_ProjectMonthCount")

    def test_multiple_s_curve_rules_share_implementation(self):
        source = read_notebook_source()
        cell = source.split("# ## S-Curve Distribution V1", 1)[1].split("# %% [markdown]", 1)[0]
        frame, functions = MagicMock(), MagicMock()
        frame.filter.return_value = frame
        frame.withColumn.return_value = frame
        frame.drop.return_value = frame
        namespace = {
            "F": functions, "monthly": frame, "calculated": [], "implemented_rules": set(),
            "expected_months": MagicMock(), "display": Mock(), "math": math,
            "rules": [
                {"RuleID": rule_id, "RuleName": "S-Curve Distribution", "RuleVersion": 1,
                 "Param": {"cohort1": 1, "cohort2": 2, "cohort3": 3, "cohort4": 4}}
                for rule_id in (2, 5)
            ],
        }
        exec(compile(cell, "PipelineCalculation.ipynb", "exec"), namespace)
        self.assertEqual(namespace["implemented_rules"], {("S-Curve Distribution", 1)})
        self.assertEqual(namespace["calculated"], [frame, frame])
        self.assertEqual(namespace["display"].call_count, 2)

    def test_saved_preview_only_after_successful_readback(self):
        source = read_notebook_source()
        code = source.split('forecast.write.format("delta")', 1)[1].split("summary = {", 1)[0]
        code = 'forecast.write.format("delta")' + code
        for count in (2, 1):
            with self.subTest(persisted_count=count):
                forecast, spark, functions = MagicMock(), MagicMock(), MagicMock()
                persisted = spark.table.return_value.filter.return_value
                persisted.count.return_value = count
                display = Mock()
                namespace = {
                    "forecast": forecast, "spark": spark, "F": functions,
                    "output_table": "dbo.fct_cowipipeline", "run_id": "run",
                    "row_count": 2, "display": display,
                }
                if count == 2:
                    exec(compile(code, "PipelineCalculation.ipynb", "exec"), namespace)
                    display.assert_called_once_with(persisted.orderBy.return_value.limit.return_value)
                    persisted.orderBy.assert_called_once_with("ProjectID", "ForecastMonth")
                    persisted.orderBy.return_value.limit.assert_called_once_with(100)
                else:
                    with self.assertRaisesRegex(RuntimeError, "readback verification"):
                        exec(compile(code, "PipelineCalculation.ipynb", "exec"), namespace)
                    display.assert_not_called()
                forecast.write.format.return_value.mode.return_value.saveAsTable.assert_called_once()


if __name__ == "__main__":
    unittest.main()
