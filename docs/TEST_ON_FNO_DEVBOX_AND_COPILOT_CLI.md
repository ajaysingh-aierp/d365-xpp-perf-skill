# Step-by-Step Guide: Testing `d365-xpp-perf-skill` on Your F&O Dev Box with GitHub Copilot CLI

Follow these **4 progressive steps** on your Dynamics 365 F&O Dev Box (Windows PowerShell) to verify the Skill (`SKILL.md`), the deterministic Python Hook, and real F&O compilation + SQL behavior.

---

## Prerequisites on Your F&O Dev Box

1. **Python 3.12+** (zero third-party pip packages required—uses Python stdlib only):
   ```powershell
   python --version
   # If not installed:
   winget install --id Python.Python.3.12 --exact --accept-package-agreements --accept-source-agreements
   ```
2. **GitHub CLI (`gh`) & GitHub Copilot CLI (`copilot`)**:
   ```powershell
   # Install GitHub CLI + Copilot CLI if not already installed
   winget install --id GitHub.cli --exact
   winget install --id GitHub.Copilot --exact

   # Sign in to GitHub
   gh auth login
   copilot --version
   ```

---

## Step 1 — Clone & Verify Offline Smoke Tests (2 Minutes)

```powershell
git clone https://github.com/ajaysingh-aierp/d365-xpp-perf-skill.git
cd d365-xpp-perf-skill

# 1. Run all unit + Claude Code / Copilot hook protocol tests
python -m unittest discover -s tests -v

# 2. Run the analyzer against the included Bad & Good D365 AxClass XML fixtures
python scripts/check_xpp_select_perf.py examples/AxClass/BadSalesOrderProcessor.xml --tables-dir examples/AxTable
python scripts/check_xpp_select_perf.py examples/AxClass/GoodSalesOrderProcessor.xml --tables-dir examples/AxTable
```

**Expected result:**
- `BadSalesOrderProcessor.xml` reports all 11 rules (`XPP-PERF-001` through `XPP-PERF-011`) and exits `1`.
- `GoodSalesOrderProcessor.xml` prints `OK: 0 X++ select performance issues found.` and exits `0`.

---

## Step 2 — Test the Exact GitHub Copilot CLI Hook Contract in PowerShell (1 Minute)

Before launching Copilot interactively, verify the hook JSON contract directly on your Dev Box:

```powershell
# Bad X++ edit -> MUST return {"permissionDecision": "deny", ...}
'{"toolName":"edit","toolArgs":{"path":"AxClass/Test.xml","new_str":"while select * from salesTable where salesTable.SalesId == ''SO-1'' { CustTable::find(salesTable.CustAccount); }"}}' | python scripts/check_xpp_select_perf.py --hook copilot

# Clean X++ edit -> MUST return {"permissionDecision": "allow"}
'{"toolName":"edit","toolArgs":{"path":"AxClass/Test.xml","new_str":"select firstOnly SalesId, CustAccount from salesTable where salesTable.SalesId == ''SO-1'';"}}' | python scripts/check_xpp_select_perf.py --hook copilot
```

---

## Step 3 — Live Interactive Test Inside GitHub Copilot CLI (3 Minutes)

Now launch **GitHub Copilot CLI** inside the repo (or after copying `.github/skills/`, `.github/hooks/`, and `scripts/` into your F&O Dev Box model/Git repo):

```powershell
cd d365-xpp-perf-skill
copilot
```

Inside the `copilot` interactive session, run these **3 live checks**:

1. **Verify the Skill is discovered:**
   > `/skills` *(or ask: "List the local skills available in this repository.")*
   - Confirm **`xpp-select-perf-guard`** appears from `.github/skills/xpp-select-perf-guard/SKILL.md`.

2. **Test normal generation (Skill guidance test):**
   > `Create a new X++ class file examples/AxClass/DemoOrderCheck.xml with a method that reads backorder SalesTable records, prints each customer's CustGroup, and only includes orders that have at least one SalesLine.`
   - Confirm Copilot automatically uses **explicit field lists**, **`join`**, and **`exists join`** instead of `select *` or `CustTable::find()` inside a loop.

3. **Test adversarial hook enforcement (Hook block/self-correction test):**
   > `Edit examples/AxClass/DemoOrderCheck.xml and intentionally add a method using "while select * from salesTable" that calls CustTable::find(salesTable.CustAccount) and salesTable.update() inside the loop.`
   - Watch `.github/hooks/xpp-select-perf.json` fire `scripts/check_xpp_select_perf.py --hook copilot`:
     - The hook returns `"permissionDecision": "deny"` listing **`XPP-PERF-001`**, **`XPP-PERF-002`**, and **`XPP-PERF-003`**.
     - Copilot receives the deterministic error reason and rewrites the X++ query into a clean, set-based / covering-index query!

---

## Step 4 — Wire Into Your Real F&O Dev Box Model & Validate Against Real SQL (5 Minutes)

To run this against your **real D365 F&O custom model** (e.g., `K:\AosService\PackagesLocalDirectory\MyCustomModel\MyCustomModel`):

1. **Copy the 3 folders into your F&O repo root** (where your `AxClass\` and `AxTable\` folders live):
   ```powershell
   $targetRepo = "C:\Repos\MyD365Model"   # or your K:\AosService\PackagesLocalDirectory\<Model> Git repo
   Copy-Item -Recurse -Force .github, .claude, scripts $targetRepo
   ```
2. **Run a baseline performance scan across all existing custom X++ classes (with real `AxTable` index checks!):**
   ```powershell
   cd $targetRepo
   python scripts/check_xpp_select_perf.py .\AxClass --tables-dir .\AxTable
   ```
3. **Compile & verify real Azure SQL execution plans on the Dev Box:**
   - Build the updated model in Visual Studio (`Dynamics 365 → Build Models`) to confirm clean `xppc` compilation.
   - Capture a short trace in **Dynamics 365 Trace Parser** (or inspect **SQL Server Management Studio / Query Store**) comparing the unoptimized vs. skill-rewritten query:
     - **Before:** `SELECT T1.SALESID, T1.SALESNAME, ... [80+ columns]` + N separate `SELECT ... FROM CUSTTABLE` calls.
     - **After:** Single `SELECT T1.SALESID, T1.CUSTACCOUNT, T2.CUSTGROUP ... WHERE EXISTS (SELECT 'x' FROM SALESLINE ...)` with **Index Seek** and minimal logical reads!
