"""Deterministic D365 F&O X++ `select` statement performance analyzer and agent hook.

Zero external dependencies (Python 3.12+ stdlib only) so it runs immediately on any
Windows D365 F&O Dev Box, GitHub Actions CI runner, GitHub Copilot CLI, or Claude Code.

Supports:
- Plain `.xpp` files
- Real Visual Studio D365 F&O XML metadata files (`AxClass/*.xml`, `AxTable/*.xml`, `AxForm/*.xml`)
- Optional offline `AxTable/*.xml` `<Indexes>` leading-column checks (`--tables-dir`)
- Claude Code hooks (`--hook claude`: exit code 2 blocks/remediates on ERROR findings)
- GitHub Copilot CLI hooks (`--hook copilot`: outputs JSON `permissionDecision: deny|allow`)
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

HIGH_VOLUME_TABLES: frozenset[str] = frozenset(
    {
        "salestable",
        "salesline",
        "inventtrans",
        "inventtransorigin",
        "custtrans",
        "vendtrans",
        "generaljournalaccountentry",
        "generaljournalentry",
        "ledgerjournaltrans",
        "purchtable",
        "purchline",
        "whsworkline",
        "inventdim",
    }
)

# Keywords that can appear between `select` and the field list / `from` clause
SELECT_MODIFIERS: frozenset[str] = frozenset(
    {
        "firstonly",
        "firstonly10",
        "firstonly100",
        "firstonly1000",
        "firstfast",
        "forupdate",
        "nofetch",
        "reverse",
        "forceplaceholders",
        "forceliterals",
        "forcenestedloop",
        "forceselectorder",
        "repeatable",
        "pessimisticlock",
        "optimisticlock",
        "generateonly",
        "crosscompany",
        "validtimestate",
    }
)

AGGREGATE_RE = re.compile(r"\b(count|sum|avg|minof|maxof)\s*\(", re.IGNORECASE)
IGNORE_RE = re.compile(r"//\s*xpp-perf-ignore\s*:\s*([A-Z0-9,\-\s]+)", re.IGNORECASE)
SELECT_STMT_RE = re.compile(
    r"(?P<while>\bwhile\s+)?\bselect\b(?P<body>[^;{]+)(?P<end>[;{])",
    re.IGNORECASE | re.DOTALL,
)
FIND_CALL_RE = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]*)\s*::\s*find\w*\s*\(", re.IGNORECASE)
ROW_DML_RE = re.compile(r"\.\s*(update|delete|insert|doUpdate|doDelete|doInsert)\s*\(", re.IGNORECASE)
LEADING_WILDCARD_RE = re.compile(r"\blike\s+['\"]\*", re.IGNORECASE)
INDEX_HINT_RE = re.compile(r"\bindex\s+hint\b", re.IGNORECASE)
UNSCOPED_CROSSCOMPANY_RE = re.compile(r"\bcrosscompany\b(?!\s*:)", re.IGNORECASE)
TTS_BEGIN_RE = re.compile(r"\bttsbegin\b", re.IGNORECASE)
VAR_DECL_RE = re.compile(
    r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s+([A-Za-z_][A-Za-z0-9_]*)\s*;",
    re.MULTILINE,
)


@dataclass(frozen=True)
class Finding:
    rule_id: str
    severity: str  # "ERROR" | "WARN"
    file: str
    line: int
    message: str
    suggestion: str


def strip_comments_preserve_lines(code: str) -> str:
    """Replace // and /* */ comments with spaces while keeping line breaks intact."""
    result: list[str] = []
    i = 0
    n = len(code)
    in_single = False
    in_double = False

    while i < n:
        ch = code[i]
        nxt = code[i + 1] if i + 1 < n else ""

        if not in_single and not in_double:
            if ch == "/" and nxt == "/":
                while i < n and code[i] != "\n":
                    result.append(" ")
                    i += 1
                continue
            if ch == "/" and nxt == "*":
                result.append("  ")
                i += 2
                while i < n and not (code[i] == "*" and i + 1 < n and code[i + 1] == "/"):
                    result.append("\n" if code[i] == "\n" else " ")
                    i += 1
                if i < n:
                    result.append("  ")
                    i += 2
                continue
            if ch == "'":
                in_single = True
            elif ch == '"':
                in_double = True
            result.append(ch)
            i += 1
        else:
            if ch == "\\" and i + 1 < n:
                result.append(ch)
                result.append(code[i + 1])
                i += 2
                continue
            if in_single and ch == "'":
                in_single = False
            elif in_double and ch == '"':
                in_double = False
            result.append(ch)
            i += 1

    return "".join(result)


def mask_string_literals_preserve_lines(code: str) -> str:
    """Replace contents of string literals with spaces (preserving quotes and newlines)."""
    out: list[str] = []
    i = 0
    n = len(code)
    while i < n:
        ch = code[i]
        if ch in ("'", '"'):
            quote = ch
            out.append(quote)
            i += 1
            while i < n:
                c = code[i]
                if c == "\\" and i + 1 < n:
                    out.append("  ")
                    i += 2
                    continue
                if c == quote:
                    out.append(quote)
                    i += 1
                    break
                out.append("\n" if c == "\n" else " ")
                i += 1
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def extract_xpp_blocks(file_path: Path, raw_text: str) -> list[tuple[int, str]]:
    """Return list of (1-based start_line, xpp_source) blocks for .xpp or D365 metadata .xml."""
    suffix = file_path.suffix.lower()
    if suffix == ".xpp":
        return [(1, raw_text)]
    if suffix == ".xml":
        # Check if this XML looks like D365 F&O metadata with <Source> tags
        if "<Source>" not in raw_text:
            return []
        blocks: list[tuple[int, str]] = []
        pattern = re.compile(
            r"<Source>\s*(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?\s*</Source>",
            re.DOTALL,
        )
        for match in pattern.finditer(raw_text):
            start_line = raw_text[: match.start(1)].count("\n") + 1
            blocks.append((start_line, match.group(1)))
        return blocks
    return []


def load_table_indexes(tables_dir: Path | None) -> dict[str, set[str]]:
    """Load leading index column names (lowercased) from D365 AxTable/*.xml files."""
    if tables_dir is None or not tables_dir.exists():
        return {}
    index_map: dict[str, set[str]] = {}
    for xml_file in tables_dir.rglob("*.xml"):
        try:
            tree = ET.parse(xml_file)
            root = tree.getroot()
        except ET.ParseError:
            continue
        name_el = root.find("Name")
        if name_el is None or not name_el.text:
            continue
        table_name = name_el.text.strip().lower()
        leading_fields: set[str] = {"recid"}
        for idx in root.findall(".//Indexes/AxTableIndex"):
            fields = idx.findall("./Fields/AxTableIndexField/DataField")
            if fields and fields[0].text:
                leading_fields.add(fields[0].text.strip().lower())
        index_map[table_name] = leading_fields
    return index_map


def parse_ignored_rules_by_line(raw_code: str) -> dict[int, set[str]]:
    """Collect `// xpp-perf-ignore: XPP-PERF-001` suppressions keyed by 1-based line number."""
    ignored: dict[int, set[str]] = {}
    for idx, line in enumerate(raw_code.splitlines(), start=1):
        match = IGNORE_RE.search(line)
        if match:
            rules = {tok.strip().upper() for tok in match.group(1).split(",") if tok.strip()}
            ignored[idx] = rules
            ignored[idx + 1] = ignored.get(idx + 1, set()) | rules
    return ignored


def _find_matching_brace(code: str, open_brace_pos: int) -> int:
    depth = 0
    for i in range(open_brace_pos, len(code)):
        if code[i] == "{":
            depth += 1
        elif code[i] == "}":
            depth -= 1
            if depth == 0:
                return i
    return len(code) - 1


def _extract_buffer_types(code: str) -> dict[str, str]:
    """Map variable names (lowercased) to declared X++ table types (lowercased)."""
    mapping: dict[str, str] = {}
    for match in VAR_DECL_RE.finditer(code):
        type_name, var_name = match.group(1).lower(), match.group(2).lower()
        mapping[var_name] = type_name
    return mapping


def _check_missing_field_list(body: str) -> tuple[bool, str]:
    """Return (is_violation, detail) if select uses `*` or omits explicit field list."""
    # Split off joins so we inspect the primary select clause first
    primary = re.split(r"\b(?:exists|notexists|outer)?\s*join\b", body, maxsplit=1, flags=re.IGNORECASE)[0]

    # Aggregates (`count(RecId)`, `sum(Amount)`) and `forUpdate` buffers are exempt
    if AGGREGATE_RE.search(primary) or re.search(r"\bforupdate\b", primary, re.IGNORECASE):
        return False, ""

    if re.search(r"\*\s+from\b", primary, re.IGNORECASE):
        return True, "Uses `select *` instead of an explicit field list."

    # Check `select [modifiers] <tableBuffer> [where ...]` (no `from` keyword -> pulls all columns)
    if not re.search(r"\bfrom\b", primary, re.IGNORECASE):
        return True, "Omits field list (`select <tableBuffer>` implicitly fetches all columns)."

    return False, ""


def _extract_primary_table(body: str, buffer_types: dict[str, str]) -> tuple[str | None, str | None]:
    """Return (buffer_name, resolved_table_name) for the primary table in a select statement."""
    primary = re.split(r"\b(?:exists|notexists|outer)?\s*join\b", body, maxsplit=1, flags=re.IGNORECASE)[0]
    from_match = re.search(r"\bfrom\s+([A-Za-z_][A-Za-z0-9_]*)", primary, re.IGNORECASE)
    if from_match:
        buf = from_match.group(1).lower()
        return buf, buffer_types.get(buf, buf)

    # Without `from`, look for first identifier that is not a select modifier
    before_where = re.split(r"\b(?:where|order\s+by|group\s+by|index)\b", primary, maxsplit=1, flags=re.IGNORECASE)[0]
    for token in re.findall(r"\b[A-Za-z_][A-Za-z0-9_]*\b", before_where):
        low = token.lower()
        if low not in SELECT_MODIFIERS:
            return low, buffer_types.get(low, low)
    return None, None


def analyze_xpp_source(
    file_label: str,
    raw_code: str,
    line_offset: int = 1,
    table_indexes: dict[str, set[str]] | None = None,
) -> list[Finding]:
    """Analyze a single X++ source block and return all performance findings."""
    findings: list[Finding] = []
    ignored_by_line = parse_ignored_rules_by_line(raw_code)
    no_comments = strip_comments_preserve_lines(raw_code)
    # Keep string content available for `like '*...'` check before masking strings
    masked = mask_string_literals_preserve_lines(no_comments)
    buffer_types = _extract_buffer_types(masked)
    has_tts_begin = bool(TTS_BEGIN_RE.search(masked))

    def add_finding(rule_id: str, severity: str, local_line: int, message: str, suggestion: str) -> None:
        if rule_id in ignored_by_line.get(local_line, set()):
            return
        findings.append(
            Finding(
                rule_id=rule_id,
                severity=severity,
                file=file_label,
                line=line_offset + local_line - 1,
                message=message,
                suggestion=suggestion,
            )
        )

    # Track spans of `while select { ... }` bodies to detect nested N+1 queries and row-by-row DML
    while_spans: list[tuple[int, int, int]] = []

    for match in SELECT_STMT_RE.finditer(masked):
        is_while = bool(match.group("while"))
        body_masked = match.group("body")
        body_unmasked = no_comments[match.start("body") : match.end("body")]
        end_char = match.group("end")
        local_line = masked[: match.start()].count("\n") + 1

        # XPP-PERF-001: Explicit field list
        missing_fields, detail = _check_missing_field_list(body_masked)
        if missing_fields:
            add_finding(
                "XPP-PERF-001",
                "ERROR",
                local_line,
                detail,
                "List only required fields (e.g., `select firstOnly SalesId, CustAccount from salesTable ...`) to enable Azure SQL covering indexes.",
            )

        # XPP-PERF-004: forUpdate / pessimisticLock without ttsBegin
        if re.search(r"\b(forupdate|pessimisticlock)\b", body_masked, re.IGNORECASE) and not has_tts_begin:
            add_finding(
                "XPP-PERF-004",
                "ERROR",
                local_line,
                "Uses `forUpdate` / `pessimisticLock` without a `ttsBegin`/`ttsCommit` block in this method.",
                "Wrap locking reads/writes in a minimal `ttsBegin;` ... `ttsCommit;` scope to avoid Azure SQL blocking.",
            )

        # XPP-PERF-005: Non-loop select missing firstOnly (excluding aggregates)
        if (
            not is_while
            and not AGGREGATE_RE.search(body_masked)
            and not re.search(r"\bfirstonly(10|100|1000)?\b", body_masked, re.IGNORECASE)
        ):
            add_finding(
                "XPP-PERF-005",
                "WARN",
                local_line,
                "Non-loop `select` is missing `firstOnly`.",
                "Add `firstOnly` so D365 generates `SELECT TOP 1` and avoids buffering extra rows.",
            )

        # XPP-PERF-006: count(RecId) existence check
        if re.search(r"\bcount\s*\(\s*recid\s*\)", body_masked, re.IGNORECASE):
            after_snippet = masked[match.end() : match.end() + 180]
            if re.search(r"\.recid\s*(>|!=)\s*0", after_snippet, re.IGNORECASE):
                add_finding(
                    "XPP-PERF-006",
                    "WARN",
                    local_line,
                    "`select count(RecId)` used purely to test record existence.",
                    "Replace with `select firstOnly RecId from ...` (or `exists join`) so Azure SQL stops at row 1.",
                )

        # XPP-PERF-007: Leading wildcard `like '*...'`
        if LEADING_WILDCARD_RE.search(body_unmasked):
            add_finding(
                "XPP-PERF-007",
                "WARN",
                local_line,
                "Leading wildcard `like '*...'` detected in `where` clause.",
                "Leading wildcards are non-SARGable and force Azure SQL table/index scans; use prefix matching (`like 'abc*'`) or indexed keys.",
            )

        # XPP-PERF-008: index hint
        if INDEX_HINT_RE.search(body_masked):
            add_finding(
                "XPP-PERF-008",
                "WARN",
                local_line,
                "`index hint` hardcodes a SQL query plan.",
                "Remove `index hint`; align `where` predicates with leading index columns and let Azure SQL optimizer select the plan.",
            )

        # XPP-PERF-009: Unscoped crossCompany
        if UNSCOPED_CROSSCOMPANY_RE.search(body_masked):
            add_finding(
                "XPP-PERF-009",
                "WARN",
                local_line,
                "Unscoped `crossCompany` scans across all legal entities.",
                "Scope explicitly using a container: `select crossCompany: companyList ...`.",
            )

        # XPP-PERF-010: Unfiltered query on high-volume transactional table
        buf_name, resolved_table = _extract_primary_table(body_masked, buffer_types)
        has_where = bool(re.search(r"\bwhere\b", body_masked, re.IGNORECASE))
        if resolved_table in HIGH_VOLUME_TABLES and not has_where:
            add_finding(
                "XPP-PERF-010",
                "WARN",
                local_line,
                f"Query on high-volume table `{resolved_table}` has no `where` clause.",
                "Add indexed `where` predicates to prevent full table scans in production.",
            )

        # XPP-PERF-011: Offline AxTable index leading-column check
        if table_indexes and resolved_table in table_indexes and has_where and buf_name:
            where_part = re.split(r"\bwhere\b", body_masked, maxsplit=1, flags=re.IGNORECASE)[1]
            pred_fields = {
                m.group(1).lower()
                for m in re.finditer(rf"\b{re.escape(buf_name)}\.([A-Za-z_][A-Za-z0-9_]*)\b", where_part, re.IGNORECASE)
            }
            leading_cols = table_indexes[resolved_table]
            if pred_fields and not (pred_fields & leading_cols):
                add_finding(
                    "XPP-PERF-011",
                    "WARN",
                    local_line,
                    f"`where` filters on `{sorted(pred_fields)}` do not match any leading index column on `{resolved_table}` ({sorted(leading_cols)}).",
                    "Add a predicate on an indexed leading column or add a supporting non-clustered index in `AxTable`.",
                )

        # Record brace span if this is a `while select ... { ... }`
        if is_while and end_char == "{":
            open_pos = match.end() - 1
            close_pos = _find_matching_brace(masked, open_pos)
            while_spans.append((open_pos, close_pos, local_line))

    # Inspect inside every `while select` body for N+1 queries and row-by-row DML
    for open_pos, close_pos, _while_line in while_spans:
        loop_body = masked[open_pos + 1 : close_pos]
        base_line = masked[: open_pos + 1].count("\n") + 1

        # XPP-PERF-002a: Nested `select` inside `while select`
        for nested in SELECT_STMT_RE.finditer(loop_body):
            n_line = base_line + loop_body[: nested.start()].count("\n")
            add_finding(
                "XPP-PERF-002",
                "ERROR",
                n_line,
                "Nested `select` inside a `while select` loop (N+1 database round-trips).",
                "Combine into a single `join` / `exists join` on the outer query or pre-fetch lookup data into a `Map`.",
            )

        # XPP-PERF-002b: Table::find() inside `while select`
        for find_match in FIND_CALL_RE.finditer(loop_body):
            f_line = base_line + loop_body[: find_match.start()].count("\n")
            add_finding(
                "XPP-PERF-002",
                "ERROR",
                f_line,
                f"N+1 lookup `{find_match.group(1)}::find*()` called inside `while select` loop.",
                "Replace with a `join` on the outer `while select` or cache lookups in a `Map`.",
            )

        # XPP-PERF-003: Row-by-row DML inside `while select`
        for dml_match in ROW_DML_RE.finditer(loop_body):
            d_line = base_line + loop_body[: dml_match.start()].count("\n")
            op = dml_match.group(1)
            add_finding(
                "XPP-PERF-003",
                "ERROR",
                d_line,
                f"Row-by-row `.{op}()` inside a `while select` loop.",
                "Use set-based `update_recordset` / `delete_from` / `RecordInsertList`, or add `// xpp-perf-ignore: XPP-PERF-003` if table overrides are required.",
            )

    return sorted(findings, key=lambda f: (f.line, f.rule_id))


def analyze_file(file_path: Path, table_indexes: dict[str, set[str]] | None = None) -> list[Finding]:
    """Analyze a single .xpp or D365 metadata .xml file from disk."""
    if not file_path.exists() or not file_path.is_file():
        return []
    raw_text = file_path.read_text(encoding="utf-8", errors="replace")
    return analyze_content(file_path, raw_text, table_indexes=table_indexes)


def analyze_content(
    file_path: Path,
    raw_text: str,
    table_indexes: dict[str, set[str]] | None = None,
) -> list[Finding]:
    """Analyze raw file contents (used by PreToolUse hooks before file is written to disk)."""
    blocks = extract_xpp_blocks(file_path, raw_text)
    all_findings: list[Finding] = []
    for start_line, source in blocks:
        all_findings.extend(
            analyze_xpp_source(
                file_label=str(file_path),
                raw_code=source,
                line_offset=start_line,
                table_indexes=table_indexes,
            )
        )
    return all_findings


def _extract_hook_target(payload: dict[str, Any]) -> tuple[Path | None, str | None]:
    """Extract target file path and optional inline content from Claude Code or Copilot hook JSON."""
    tool_input = payload.get("tool_input") or payload.get("toolArgs") or payload.get("input") or {}
    if isinstance(tool_input, str):
        try:
            tool_input = json.loads(tool_input)
        except json.JSONDecodeError:
            tool_input = {}
    if not isinstance(tool_input, dict):
        return None, None

    raw_path = (
        tool_input.get("file_path")
        or tool_input.get("path")
        or tool_input.get("filePath")
        or tool_input.get("target_file")
    )
    if not raw_path:
        return None, None

    file_path = Path(str(raw_path))
    inline_content = (
        tool_input.get("content")
        or tool_input.get("new_string")
        or tool_input.get("new_str")
        or tool_input.get("file_text")
    )
    return file_path, str(inline_content) if inline_content is not None else None


def format_findings_text(findings: list[Finding]) -> str:
    lines: list[str] = []
    for f in findings:
        lines.append(f"[{f.severity}] {f.rule_id} ({f.file}:{f.line}): {f.message}")
        lines.append(f"  Fix: {f.suggestion}")
    return "\n".join(lines)


def run_hook(mode: str, table_indexes: dict[str, set[str]] | None = None) -> int:
    raw_stdin = sys.stdin.read().strip()
    if not raw_stdin:
        if mode == "copilot":
            print(json.dumps({"permissionDecision": "allow"}))
        return 0

    try:
        payload = json.loads(raw_stdin)
    except json.JSONDecodeError:
        if mode == "copilot":
            print(json.dumps({"permissionDecision": "allow"}))
        return 0

    file_path, inline_content = _extract_hook_target(payload)
    if file_path is None or file_path.suffix.lower() not in {".xpp", ".xml"}:
        if mode == "copilot":
            print(json.dumps({"permissionDecision": "allow"}))
        return 0

    if inline_content is not None:
        # If editing a snippet inside an XML file without <Source> wrapper, treat snippet as X++
        if file_path.suffix.lower() == ".xml" and "<Source>" not in inline_content:
            findings = analyze_xpp_source(str(file_path), inline_content, table_indexes=table_indexes)
        else:
            findings = analyze_content(file_path, inline_content, table_indexes=table_indexes)
    else:
        findings = analyze_file(file_path, table_indexes=table_indexes)

    errors = [f for f in findings if f.severity == "ERROR"]

    if mode == "claude":
        if errors:
            sys.stderr.write("X++ select performance hook blocked/flagged issues:\n")
            sys.stderr.write(format_findings_text(findings) + "\n")
            return 2
        if findings:
            sys.stderr.write("X++ select performance warnings:\n")
            sys.stderr.write(format_findings_text(findings) + "\n")
        return 0

    if mode == "copilot":
        if errors:
            reason = "X++ select performance guard detected blocking issues:\n" + format_findings_text(findings)
            print(json.dumps({"permissionDecision": "deny", "permissionDecisionReason": reason}))
            return 0
        print(json.dumps({"permissionDecision": "allow"}))
        return 0

    return 0


def collect_targets(paths: list[str]) -> list[Path]:
    files: list[Path] = []
    for raw in paths:
        p = Path(raw)
        if p.is_file():
            files.append(p)
        elif p.is_dir():
            for ext in ("*.xpp", "*.xml"):
                files.extend(sorted(p.rglob(ext)))
    return files


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="D365 F&O X++ select performance analyzer & hook.")
    parser.add_argument("paths", nargs="*", help="Files or directories (.xpp / D365 .xml) to analyze.")
    parser.add_argument("--hook", choices=["claude", "copilot"], help="Run in agent hook stdin/stdout mode.")
    parser.add_argument("--tables-dir", type=Path, help="Optional AxTable/*.xml directory for offline index checks.")
    parser.add_argument("--strict", action="store_true", help="Exit non-zero on WARN findings as well as ERROR.")
    parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON findings.")
    args = parser.parse_args(argv)

    table_indexes = load_table_indexes(args.tables_dir)

    if args.hook:
        return run_hook(args.hook, table_indexes=table_indexes)

    if not args.paths:
        parser.print_help()
        return 0

    all_findings: list[Finding] = []
    for target in collect_targets(args.paths):
        all_findings.extend(analyze_file(target, table_indexes=table_indexes))

    if args.json:
        print(json.dumps([asdict(f) for f in all_findings], indent=2))
    elif all_findings:
        print(format_findings_text(all_findings))
    else:
        print("OK: 0 X++ select performance issues found.")

    has_errors = any(f.severity == "ERROR" for f in all_findings)
    if has_errors or (args.strict and all_findings):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
