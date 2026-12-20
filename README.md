# d365-xpp-perf-skill

**Open-Source Sample: Enforcing Dynamics 365 F&O X++ & Azure SQL Best Practices Using GitHub Copilot CLI Hooks, Claude Code Hooks, and Portable Agent Skills (`SKILL.md`)**

[![CI](https://github.com/ajaysingh-aierp/d365-xpp-perf-skill/actions/workflows/ci.yml/badge.svg)](https://github.com/ajaysingh-aierp/d365-xpp-perf-skill/actions/workflows/ci.yml)
![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue)
![GitHub Copilot CLI + Claude Code](https://img.shields.io/badge/agents-Copilot%20CLI%20%7C%20Claude%20Code-7C3AED)
![D365 F&O X++](https://img.shields.io/badge/D365%20F%26O-X%2B%2B%20%2F%20Azure%20SQL-0078D4)
![License: MIT](https://img.shields.io/badge/license-MIT-green)

> **What this repo is:** A ready-to-run, zero-dependency **reference sample** showing D365 F&O engineering teams how to combine **portable Agent Skills (`SKILL.md`)** with **deterministic `PreToolUse` / `PostToolUse` Hooks** in **GitHub Copilot CLI** and **Claude Code** so AI coding agents never sneak `select *`, N+1 `while select` loops, or row-by-row `.update()` calls into your X++ codebase.
>
> Fork it, copy `.github/`, `.claude/`, and `scripts/` into your F&O model repo, and extend it with your own team standards!

---

## How It Works (Two-Layer Guardrail Pattern)

```mermaid
flowchart LR
    Dev["Developer Prompt (Copilot CLI / Claude Code)"] --> Skill["Layer 1: SKILL.md (Teaches X++ + Azure SQL Rules)"]
    Skill --> Edit["Agent Proposes Edit (.xpp or AxClass/*.xml)"]
    Edit --> Hook["Layer 2: Deterministic Hook (check_xpp_select_perf.py)"]
    Hook -->|"ERROR (select *, N+1, row DML, no ttsBegin)"| Block["Deny / Exit 2 -> Agent Self-Corrects Automatically"]
    Block --> Edit
    Hook -->|"Clean Query"| Pass["Allow Edit -> Build in VS & Verify in Trace Parser"]
```

- **Works in GitHub Copilot CLI:** `.github/skills/xpp-select-perf-guard/SKILL.md` + `.github/hooks/xpp-select-perf.json`
- **Works in Claude Code:** `.claude/skills/xpp-select-perf-guard/SKILL.md` + `.claude/settings.json`
- **Supports real D365 F&O repos:** Parses both plain `.xpp` files and Visual Studio D365 metadata XML (`AxClass/*.xml`, `AxTable/*.xml`, `AxForm/*.xml` `<Source><![CDATA[...]]></Source>` blocks)—plus optional offline `<Indexes>` checks against `AxTable/*.xml` (`--tables-dir`).
- **Zero `pip install` needed:** Pure Python 3.12+ standard library so it runs immediately on any Windows F&O Dev Box.

---

## Start Using It in 2 Minutes

### 1. Clone & Test Locally (No F&O Dev Box Required)
```powershell
git clone https://github.com/ajaysingh-aierp/d365-xpp-perf-skill.git
cd d365-xpp-perf-skill

# Run unit tests + Claude Code & GitHub Copilot hook protocol tests
python -m unittest discover -s tests -v

# Scan the included BAD vs. GOOD samples (.xpp and real D365 AxClass XML format)
python scripts/check_xpp_select_perf.py examples/bad_sample.xpp
python scripts/check_xpp_select_perf.py examples/good_sample.xpp --strict
python scripts/check_xpp_select_perf.py examples/AxClass/BadSalesOrderProcessor.xml --tables-dir examples/AxTable
python scripts/check_xpp_select_perf.py examples/AxClass/GoodSalesOrderProcessor.xml --tables-dir examples/AxTable --strict
```

### Example Output on `examples/AxClass/BadSalesOrderProcessor.xml`
```text
[ERROR] XPP-PERF-001 (examples\AxClass\BadSalesOrderProcessor.xml:21): Uses `select *` instead of an explicit field list.
  Fix: List only required fields (e.g., `select firstOnly SalesId, CustAccount from salesTable ...`) to enable Azure SQL covering indexes.
[WARN]  XPP-PERF-007 (examples\AxClass\BadSalesOrderProcessor.xml:21): Leading wildcard `like '*...'` detected in `where` clause.
[WARN]  XPP-PERF-011 (examples\AxClass\BadSalesOrderProcessor.xml:21): `where` filters on `['salesname']` do not match any leading index column on `salestable` (['custaccount', 'recid', 'salesid']).
[ERROR] XPP-PERF-002 (examples\AxClass\BadSalesOrderProcessor.xml:24): N+1 lookup `CustTable::find*()` called inside `while select` loop.
[ERROR] XPP-PERF-002 (examples\AxClass\BadSalesOrderProcessor.xml:26): Nested `select` inside a `while select` loop (N+1 database round-trips).
[WARN]  XPP-PERF-006 (examples\AxClass\BadSalesOrderProcessor.xml:26): `select count(RecId)` used purely to test record existence.
[ERROR] XPP-PERF-003 (examples\AxClass\BadSalesOrderProcessor.xml:32): Row-by-row `.update()` inside a `while select` loop.
[ERROR] XPP-PERF-004 (examples\AxClass\BadSalesOrderProcessor.xml:47): Uses `forUpdate` / `pessimisticLock` without a `ttsBegin`/`ttsCommit` block in this method.
```

### 2. Drop Into Your Own D365 F&O Model Repo (GitHub Copilot CLI & Claude Code)
```powershell
# Copy the skill, hooks, and analyzer into your D365 F&O model repo root
Copy-Item -Recurse -Force .github, .claude, scripts C:\Repos\MyD365Model
cd C:\Repos\MyD365Model

# Run a baseline scan across all existing custom X++ classes + table index XMLs
python scripts/check_xpp_select_perf.py .\AxClass --tables-dir .\AxTable
```

- **Using GitHub Copilot CLI:** Run `copilot` inside your repo → run `/skills` to confirm `xpp-select-perf-guard` is loaded → any edit introducing `select *`, N+1 `find()`, or row-by-row `.update()` triggers `.github/hooks/xpp-select-perf.json` (`permissionDecision: "deny"`).
- **Using Claude Code:** Run `claude` inside your repo → `.claude/settings.json` runs the same script on `Edit|Write` and returns **exit code `2`** on `ERROR` findings so Claude immediately rewrites the query cleanly.

Full step-by-step F&O Dev Box walkthrough (including Trace Parser / Query Store SQL verification): **[docs/TEST_ON_FNO_DEVBOX_AND_COPILOT_CLI.md](docs/TEST_ON_FNO_DEVBOX_AND_COPILOT_CLI.md)**

---

## Rules Enforced Out of the Box (`XPP-PERF-001` – `XPP-PERF-011`)

| Rule | Severity | Anti-Pattern Caught | Azure SQL / AOS Impact |
| :--- | :---: | :--- | :--- |
| `XPP-PERF-001` | `ERROR` | `select *` or omitted field list | Breaks covering indexes & inflates AOS ↔ SQL payload |
| `XPP-PERF-002` | `ERROR` | Nested `select` or `Table::find()` inside `while select` | N+1 query storm (thousands of DB round-trips) |
| `XPP-PERF-003` | `ERROR` | `.update()` / `.delete()` / `.insert()` inside `while select` | Row-by-row lock & log overhead vs. `update_recordset` / `delete_from` |
| `XPP-PERF-004` | `ERROR` | `forUpdate` / `pessimisticLock` without `ttsBegin` | Unscoped locking / Azure SQL blocking chains |
| `XPP-PERF-005` | `WARN` | Non-loop `select` missing `firstOnly` | Missing `SELECT TOP 1` row limit |
| `XPP-PERF-006` | `WARN` | `select count(RecId)` just to check `> 0` existence | Scans all rows instead of stopping at row 1 (`firstOnly RecId`) |
| `XPP-PERF-007` | `WARN` | Leading wildcard `like '*value*'` | Non-SARGable predicate → clustered index scan |
| `XPP-PERF-008` | `WARN` | Hardcoded `index hint` | Brittle plans across upgrades & data skew |
| `XPP-PERF-009` | `WARN` | Unscoped `crossCompany` | Full partition scan across all legal entities |
| `XPP-PERF-010` | `WARN` | Missing `where` on transactional tables (`SalesLine`, `InventTrans`, etc.) | Production full table scan |
| `XPP-PERF-011` | `WARN` | `where` columns not matching leading `AxTable/*.xml` index column | Optional offline metadata index-alignment check (`--tables-dir`) |

**Justified exception escape hatch:** Add `// xpp-perf-ignore: XPP-PERF-003` on the line above (or inline) when table overrides intentionally require row-by-row execution.

---

## How to Build Your Own Rules on Top of This Sample

This repo is intentionally modular so any D365 F&O team can extend it in **3 steps**:

1. **Add your rule logic in `scripts/check_xpp_select_perf.py`** inside `analyze_xpp_source()` using `add_finding(...)`:
   ```python
   # Example: XPP-PERF-012 — Warn on `order by` without an explicit index/firstOnly
   if re.search(r"\border\s+by\b", body_masked, re.IGNORECASE) and not has_where:
       add_finding(
           "XPP-PERF-012",
           "WARN",
           local_line,
           "Unfiltered `order by` risks expensive Azure SQL TempDB sort spills.",
           "Filter with indexed `where` predicates or align `order by` with an existing index.",
       )
   ```
2. **Document the rule & Bad/Good example in both `SKILL.md` files** (`.github/skills/xpp-select-perf-guard/SKILL.md` and `.claude/skills/xpp-select-perf-guard/SKILL.md`) so the LLM avoids the anti-pattern *before* the hook even has to block it.
3. **Add a unit test in `tests/test_xpp_linter.py`** (1 bad case + 1 clean false-positive trap) and run `python -m unittest discover -s tests -v`.

**Ideas to extend next:**
- Enforce Chain-of-Command (`[ExtensionOf]`) naming conventions and prefix rules (`YourPrefix_`).
- Flag hardcoded `ttsAbort` inside `catch` blocks or missing `SysOperation` batch patterns.
- Block `skipDataMethods(true)` / `skipDatabaseLog(true)` without security review comments.
- Enforce `display` method caching (`[SysClientCacheDataMethodAttribute]`) on form/table extensions.

---

## Repository Structure

```text
d365-xpp-perf-skill/
├── .github/
│   ├── skills/xpp-select-perf-guard/SKILL.md   # GitHub Copilot Agent Skill
│   ├── hooks/xpp-select-perf.json              # GitHub Copilot CLI preToolUse/postToolUse hook
│   └── workflows/ci.yml                        # Automated unit & hook-protocol CI
├── .claude/
│   ├── skills/xpp-select-perf-guard/SKILL.md   # Claude Code Agent Skill
│   └── settings.json                           # Claude Code PreToolUse/PostToolUse hook
├── scripts/
│   └── check_xpp_select_perf.py                # Zero-dependency Python analyzer + hook CLI
├── examples/
│   ├── bad_sample.xpp                          # Plain .xpp anti-pattern sample
│   ├── good_sample.xpp                         # Plain .xpp optimized sample
│   ├── AxClass/BadSalesOrderProcessor.xml      # Real D365 Visual Studio XML (triggers 11 rules)
│   ├── AxClass/GoodSalesOrderProcessor.xml     # Real D365 Visual Studio XML (0 violations)
│   └── AxTable/SalesTable.xml                  # Synthetic D365 AxTable XML with <Indexes>
├── docs/
│   └── TEST_ON_FNO_DEVBOX_AND_COPILOT_CLI.md   # Step-by-step F&O Dev Box & Copilot CLI guide
└── tests/
    └── test_xpp_linter.py                      # Unit + Copilot/Claude JSON hook protocol tests
```

---

## Scope & Honest Boundaries
- **Enforced automatically by this sample:** Static X++ `select` query patterns, D365 `AxClass/*.xml` CDATA extraction, offline `AxTable/*.xml` leading-index checks, and deterministic AI agent hooks.
- **Still verified on your F&O Dev Box:** X++ compiler checks (`xppc`) and live Azure SQL execution plans / cardinality / parameter sniffing via **Dynamics 365 Trace Parser** and **Azure SQL Query Store**.

---

## Author
**Ajay Kumar Singh** — Principal Forward Deployed Engineer & AI Systems Architect (21+ yrs Dynamics AX/365 F&O & Azure SQL Performance)  
[LinkedIn](https://www.linkedin.com/in/dax123/) · [GitHub](https://github.com/ajaysingh-aierp)
