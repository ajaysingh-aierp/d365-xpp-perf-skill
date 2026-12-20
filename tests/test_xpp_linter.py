"""Unit and hook-protocol tests for D365 F&O X++ select performance analyzer."""

from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path

from scripts.check_xpp_select_perf import (
    analyze_file,
    analyze_xpp_source,
    load_table_indexes,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT_PATH = REPO_ROOT / "scripts" / "check_xpp_select_perf.py"
EXAMPLES_DIR = REPO_ROOT / "examples"


class TestXppSelectPerfAnalyzer(unittest.TestCase):
    def test_bad_axclass_xml_catches_all_expected_rules(self) -> None:
        bad_xml = EXAMPLES_DIR / "AxClass" / "BadSalesOrderProcessor.xml"
        table_indexes = load_table_indexes(EXAMPLES_DIR / "AxTable")
        findings = analyze_file(bad_xml, table_indexes=table_indexes)
        rule_ids = {f.rule_id for f in findings}

        expected_rules = {
            "XPP-PERF-001",  # select *
            "XPP-PERF-002",  # N+1 CustTable::find + nested select inside while select
            "XPP-PERF-003",  # row-by-row .update() inside while select
            "XPP-PERF-004",  # forUpdate without ttsBegin
            "XPP-PERF-005",  # non-loop select missing firstOnly
            "XPP-PERF-006",  # count(RecId) existence check
            "XPP-PERF-007",  # leading wildcard like '*urgent*'
            "XPP-PERF-008",  # index hint
            "XPP-PERF-009",  # unscoped crossCompany
            "XPP-PERF-010",  # unfiltered select on SalesLine
            "XPP-PERF-011",  # where SalesName does not match leading index column on SalesTable
        }
        self.assertTrue(
            expected_rules.issubset(rule_ids),
            f"Missing expected rules: {expected_rules - rule_ids}. Found: {sorted(rule_ids)}",
        )

    def test_good_axclass_xml_has_zero_false_positives(self) -> None:
        good_xml = EXAMPLES_DIR / "AxClass" / "GoodSalesOrderProcessor.xml"
        table_indexes = load_table_indexes(EXAMPLES_DIR / "AxTable")
        findings = analyze_file(good_xml, table_indexes=table_indexes)
        self.assertEqual(
            findings,
            [],
            f"Expected 0 findings on optimized GoodSalesOrderProcessor.xml, got: {findings}",
        )

    def test_omitted_field_list_without_star_is_caught(self) -> None:
        code = """
        CustTable custTable;
        select firstOnly custTable where custTable.AccountNum == 'US-001';
        """
        findings = analyze_xpp_source("InlineTest.xpp", code)
        self.assertIn("XPP-PERF-001", {f.rule_id for f in findings})

    def test_claude_code_hook_blocks_bad_edit_with_exit_code_2(self) -> None:
        payload = {
            "tool_name": "Write",
            "tool_input": {
                "file_path": "AxClass/NewSalesQuery.xpp",
                "content": "SalesTable salesTable;\nwhile select * from salesTable where salesTable.SalesId == 'SO-1' { CustTable::find(salesTable.CustAccount); }",
            },
        }
        proc = subprocess.run(
            [sys.executable, str(SCRIPT_PATH), "--hook", "claude"],
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 2, f"Expected exit code 2, got {proc.returncode}: {proc.stderr}")
        self.assertIn("XPP-PERF-001", proc.stderr)
        self.assertIn("XPP-PERF-002", proc.stderr)

    def test_claude_code_hook_allows_clean_edit_with_exit_code_0(self) -> None:
        payload = {
            "tool_name": "Write",
            "tool_input": {
                "file_path": "AxClass/CleanSalesQuery.xpp",
                "content": "SalesTable salesTable;\nselect firstOnly SalesId, CustAccount from salesTable where salesTable.SalesId == 'SO-1';",
            },
        }
        proc = subprocess.run(
            [sys.executable, str(SCRIPT_PATH), "--hook", "claude"],
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, f"Unexpected non-zero exit: {proc.stderr}")

    def test_github_copilot_hook_denies_bad_edit_with_json_decision(self) -> None:
        payload = {
            "toolName": "edit",
            "toolArgs": {
                "path": "AxClass/SalesOrderHelper.xml",
                "new_str": "while select * from salesTable where salesTable.SalesId == 'SO-1' { salesTable.update(); }",
            },
        }
        proc = subprocess.run(
            [sys.executable, str(SCRIPT_PATH), "--hook", "copilot"],
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0)
        decision = json.loads(proc.stdout)
        self.assertEqual(decision["permissionDecision"], "deny")
        self.assertIn("XPP-PERF-001", decision["permissionDecisionReason"])
        self.assertIn("XPP-PERF-003", decision["permissionDecisionReason"])

    def test_github_copilot_hook_allows_clean_edit_with_json_decision(self) -> None:
        payload = {
            "toolName": "edit",
            "toolArgs": {
                "path": "AxClass/SalesOrderHelper.xml",
                "new_str": "select firstOnly SalesId from salesTable where salesTable.SalesId == 'SO-1';",
            },
        }
        proc = subprocess.run(
            [sys.executable, str(SCRIPT_PATH), "--hook", "copilot"],
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0)
        decision = json.loads(proc.stdout)
        self.assertEqual(decision["permissionDecision"], "allow")


if __name__ == "__main__":
    unittest.main()
