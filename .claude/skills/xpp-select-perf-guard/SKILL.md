---
name: xpp-select-perf-guard
description: >
  Enforces Dynamics 365 Finance & Operations (D365 F&O) X++ and Azure SQL
  performance best practices whenever creating, editing, or reviewing X++
  select / while select statements in .xpp or AxClass/AxTable XML files.
---

# D365 F&O X++ `select` Performance Guard

Apply these rules whenever generating, modifying, or reviewing any X++ `select` or `while select` statement.

## Mandatory Performance Checklist (Azure SQL–Aware)
1. **Explicit Field Lists (`XPP-PERF-001` — ERROR):** Never use `select *` or omit the field list on read queries. List only required columns so Azure SQL can satisfy queries via covering indexes and minimize AOS ↔ SQL payload. *(Exemptions: `exists join`, `notExists join`, aggregates, and `forUpdate` record updates where full buffers are required.)*
2. **Zero N+1 Queries Inside Loops (`XPP-PERF-002` — ERROR):** Never place a `select` statement or `Table::find(...)` inside a `while select` loop. Combine into a single `join` / `exists join`, use set-based operations, or pre-load lookup values into a `Map`.
3. **Set-Based DML Over Row-by-Row Loops (`XPP-PERF-003` — ERROR):** Avoid calling `.update()`, `.delete()`, or `.insert()` inside a `while select` loop. Prefer `update_recordset`, `delete_from`, `insert_recordset`, or `RecordInsertList` (if table overrides must run, document explicitly with `// xpp-perf-ignore: XPP-PERF-003`).
4. **Transaction Scope (`XPP-PERF-004` — ERROR):** Keep `forUpdate` and `pessimisticLock` strictly inside tight `ttsBegin` / `ttsCommit` blocks—never hold locks across external calls or UI prompts.
5. **Single-Row Reads (`XPP-PERF-005` — WARN):** Always add `firstOnly` to non-loop `select` queries (`SELECT TOP 1` in T-SQL).
6. **Existence Checks (`XPP-PERF-006` — WARN):** Never run `select count(RecId)` just to check if records exist; use `select firstOnly RecId` (or `exists join`).
7. **SARGable Predicates (`XPP-PERF-007` — WARN):** Avoid leading wildcards (`like '*value*'`), which force clustered index scans in Azure SQL.
8. **Avoid `index hint` (`XPP-PERF-008` — WARN):** Do not hardcode `index hint`; align `where` predicates with existing index leading columns.
9. **Scoped `crossCompany` (`XPP-PERF-009` — WARN):** Always pass an explicit legal-entity container (`crossCompany: companies`) rather than scanning all companies.
10. **Transactional Table Filters (`XPP-PERF-010` — WARN):** Never query high-volume transactional tables (`SalesTable`, `SalesLine`, `InventTrans`, `CustTrans`, `VendTrans`, `GeneralJournalAccountEntry`, `LedgerJournalTrans`, `PurchTable`, `PurchLine`) without a `where` clause.
11. **Index Alignment (`XPP-PERF-011` — WARN when `AxTable` XML provided):** Ensure the `where` clause filters on the leading column of at least one table index.

## Example Rewrite

### Bad
```xpp
while select * from salesTable
    where salesTable.SalesStatus == SalesStatus::Backorder
{
    custTable = CustTable::find(salesTable.CustAccount);
    select count(RecId) from salesLine
        where salesLine.SalesId == salesTable.SalesId;

    if (salesLine.RecId > 0)
    {
        info(strFmt("%1 - %2", salesTable.SalesId, custTable.CustGroup));
    }
}
```

### Good
```xpp
while select SalesId, CustAccount from salesTable
    where salesTable.SalesStatus == SalesStatus::Backorder
    join CustGroup from custTable
        where custTable.AccountNum == salesTable.CustAccount
    exists join salesLine
        where salesLine.SalesId == salesTable.SalesId
{
    info(strFmt("%1 - %2", salesTable.SalesId, custTable.CustGroup));
}
```

## Deterministic Verification
Always run the bundled analyzer after editing any `.xpp` or D365 `AxClass/*.xml` file:
```bash
python scripts/check_xpp_select_perf.py <path-to-file>
```
Resolve every `ERROR` finding before finishing.
