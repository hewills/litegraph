"""
SQLite + DuckDB AI Analyzer - Backend (main.py)
================================================
Two-step AI analysis pipeline:

  STEP 1 — "What should we compute?"
    Send schema + sample rows to Claude.
    Claude responds with a list of SQL aggregation queries.

  STEP 2 — "What does this mean?"
    Run those SQL queries against the real database.
    Send the results back to Claude.
    Claude writes a plain-English narrative + suggests a chart.

Claude sees the schema, 5 sample rows per table, and the aggregated
query results, never the full dataset. The narrative is grounded in
statistics computed over every row, which keeps it meaningful even
for large databases.

Run with:
    uvicorn main:app --reload
"""

import json
import os
import re
import sqlite3
import tempfile

import anthropic
import duckdb
from dotenv import load_dotenv
from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

load_dotenv()

app = FastAPI(title="SQLite + DuckDB AI Analyzer")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://127.0.0.1:5173", "http://127.0.0.1:3000"],
    allow_methods=["*"],
    allow_headers=["*"],
)

client = anthropic.Anthropic(api_key=os.getenv("ANTHROPIC_API_KEY"))


# ---------------------------------------------------------------------------
# Pydantic models
# ---------------------------------------------------------------------------

class AnalyzeRequest(BaseModel):
    """Sent by the frontend to trigger the full two-step analysis."""
    schema_context: str   # table names, columns, row counts
    sample_context: str   # 5 sample rows per table
    db_type: str          # 'sqlite' or 'duckdb'
    file_data: str        # base64-encoded database file contents


# ---------------------------------------------------------------------------
# Database type detection
# ---------------------------------------------------------------------------

def detect_db_type(db_path: str) -> str:
    """
    Identify whether a file is SQLite or DuckDB.

    We try two approaches:
      1. Check the file header magic bytes (fast, works for older files)
      2. If that fails, try actually opening it with each driver (handles
         newer DuckDB versions that changed their magic bytes)
    """
    # First try magic bytes — fastest approach
    with open(db_path, "rb") as f:
        header = f.read(16)

    if header[:15] == b"SQLite format 3":
        return "sqlite"
    if header[8:12] == b"DUCK":
        return "duckdb"

    # Magic bytes didn't match — try opening with SQLite
    try:
        conn = sqlite3.connect(db_path)
        conn.execute("SELECT name FROM sqlite_master LIMIT 1")
        conn.close()
        return "sqlite"
    except Exception:
        pass

    # Try opening with DuckDB
    try:
        conn = duckdb.connect(db_path, read_only=True)
        conn.execute("SELECT 1")
        conn.close()
        return "duckdb"
    except Exception:
        pass

    return "unknown"


# ---------------------------------------------------------------------------
# Schema + sample extraction (used in Step 1)
# ---------------------------------------------------------------------------

def extract_from_sqlite(db_path: str) -> tuple[str, str]:
    conn = sqlite3.connect(db_path)
    cursor = conn.cursor()
    cursor.execute(
        "SELECT name FROM sqlite_master "
        "WHERE type='table' AND name NOT LIKE 'sqlite_%'"
    )
    tables = [row[0] for row in cursor.fetchall()]
    if not tables:
        conn.close()
        raise HTTPException(status_code=400, detail="No tables found in this SQLite database.")

    schema_lines, sample_lines = [], []
    for table in tables:
        cursor.execute(f"PRAGMA table_info('{table}')")
        columns = [(row[1], row[2]) for row in cursor.fetchall()]
        col_desc = ", ".join(f"{name} ({dtype})" for name, dtype in columns)
        cursor.execute(f"SELECT COUNT(*) FROM '{table}'")
        count = cursor.fetchone()[0]
        schema_lines.append(f"Table: {table} ({count:,} rows)\n  Columns: {col_desc}")
        cursor.execute(f"SELECT * FROM '{table}' LIMIT 5")
        rows = cursor.fetchall()
        col_names = [c[0] for c in columns]
        if rows:
            sample_lines.append(f"Sample rows from '{table}':")
            sample_lines.append("  " + " | ".join(col_names))
            for row in rows:
                sample_lines.append("  " + " | ".join(str(v) for v in row))

    conn.close()
    return "\n\n".join(schema_lines), "\n".join(sample_lines)


def extract_from_duckdb(db_path: str) -> tuple[str, str]:
    conn = duckdb.connect(db_path, read_only=True)
    tables_result = conn.execute(
        "SELECT table_name FROM information_schema.tables "
        "WHERE table_schema = 'main' AND table_type = 'BASE TABLE'"
    ).fetchall()
    tables = [row[0] for row in tables_result]
    if not tables:
        conn.close()
        raise HTTPException(status_code=400, detail="No tables found in this DuckDB database.")

    schema_lines, sample_lines = [], []
    for table in tables:
        cols_result = conn.execute(
            "SELECT column_name, data_type FROM information_schema.columns "
            f"WHERE table_name = '{table}' AND table_schema = 'main'"
        ).fetchall()
        col_desc = ", ".join(f"{name} ({dtype})" for name, dtype in cols_result)
        count = conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
        schema_lines.append(f"Table: {table} ({count:,} rows)\n  Columns: {col_desc}")
        sample_result = conn.execute(f'SELECT * FROM "{table}" LIMIT 5').fetchall()
        col_names = [c[0] for c in cols_result]
        if sample_result:
            sample_lines.append(f"Sample rows from '{table}':")
            sample_lines.append("  " + " | ".join(col_names))
            for row in sample_result:
                sample_lines.append("  " + " | ".join(str(v) for v in row))

    conn.close()
    return "\n\n".join(schema_lines), "\n".join(sample_lines)


def extract_schema_and_samples(db_path: str) -> tuple[str, str, str]:
    db_type = detect_db_type(db_path)
    if db_type == "sqlite":
        schema, samples = extract_from_sqlite(db_path)
    elif db_type == "duckdb":
        schema, samples = extract_from_duckdb(db_path)
    else:
        raise HTTPException(
            status_code=400,
            detail="File format not recognized. Please upload a SQLite or DuckDB database."
        )
    return schema, samples, db_type


# ---------------------------------------------------------------------------
# Step 1 — Ask Claude to suggest SQL aggregation queries
# ---------------------------------------------------------------------------

def ask_claude_for_queries(schema_context: str, sample_context: str) -> list[dict]:
    """
    Send the schema and sample rows to Claude.
    Ask it to suggest 6-10 SQL aggregation queries that would reveal
    interesting patterns in the data.

    Claude responds with a JSON array of query objects, each with:
      - title    : human-readable name e.g. "Incidents by Day of Week"
      - sql      : the actual SQL query to run
      - insight  : why this query is interesting
    """

    prompt = f"""You are a data analyst. A user has uploaded a database and wants to understand it.

Here is the schema:
{schema_context}

Here are some sample rows:
{sample_context}

Your job: suggest 6 to 8 SQL aggregation queries that would reveal the most
interesting patterns, trends, or anomalies in this data.

Think about:
- Distributions (what types appear most often?)
- Time patterns (by hour, day, month, year if date columns exist)
- Geographic patterns (if location data exists)
- Outliers or unusual values
- Trends over time

Respond ONLY with a valid JSON array — no explanation, no markdown, no backticks.
Each item must have exactly these three fields:

[
  {{
    "title": "Human-readable title for this analysis",
    "sql": "SELECT ... valid SQL query that runs against the schema above ...",
    "insight": "One sentence explaining why this is interesting"
  }}
]

Important rules for the SQL:
- Use only table and column names that exist in the schema above
- Keep each query simple — SELECT with GROUP BY, ORDER BY, LIMIT
- Always include LIMIT 20 or fewer rows
- Do not use CTEs, subqueries, or window functions
- Column names with spaces must be wrapped in double quotes
"""

    message = client.messages.create(
        model="claude-sonnet-4-6",
        max_tokens=2000,
        messages=[{"role": "user", "content": prompt}],
    )

    raw = message.content[0].text.strip()

    # Strip markdown fences if Claude added them despite instructions
    raw = re.sub(r"^```[a-z]*\n?", "", raw)
    raw = re.sub(r"\n?```$", "", raw)

    try:
        queries = json.loads(raw)
    except json.JSONDecodeError:
        # If Claude's JSON is malformed, return a safe fallback
        raise HTTPException(
            status_code=500,
            detail="Claude returned malformed query suggestions. Try again."
        )

    return queries


# ---------------------------------------------------------------------------
# Step 2 — Run the suggested queries against the real database
# ---------------------------------------------------------------------------

def run_queries(db_path: str, db_type: str, queries: list[dict]) -> list[dict]:
    """
    Execute each SQL query Claude suggested against the actual database.
    Return a list of results, each containing:
      - title   : from Claude's suggestion
      - insight : from Claude's suggestion
      - sql     : the query that was run
      - columns : list of column names
      - rows    : list of result rows (as lists)
      - error   : error message if the query failed (or None)
    """
    if db_type == "sqlite":
        conn = sqlite3.connect(db_path)
        cursor = conn.cursor()

        def run_one(sql):
            cursor.execute(sql)
            cols = [d[0] for d in cursor.description]
            rows = [[str(v) for v in row] for row in cursor.fetchall()]
            return cols, rows

    else:  # duckdb
        conn = duckdb.connect(db_path, read_only=True)

        def run_one(sql):
            result = conn.execute(sql)
            cols = [d[0] for d in result.description]
            rows = [[str(v) for v in row] for row in result.fetchall()]
            return cols, rows

    results = []
    for q in queries:
        try:
            cols, rows = run_one(q["sql"])
            results.append({
                "title": q["title"],
                "insight": q["insight"],
                "sql": q["sql"],
                "columns": cols,
                "rows": rows,
                "error": None,
            })
        except Exception as e:
            # Don't let one bad query kill the whole analysis
            results.append({
                "title": q["title"],
                "insight": q.get("insight", ""),
                "sql": q["sql"],
                "columns": [],
                "rows": [],
                "error": str(e),
            })

    conn.close()
    return results


# ---------------------------------------------------------------------------
# Step 3 — Ask Claude to interpret the real query results
# ---------------------------------------------------------------------------

def ask_claude_for_narrative(
    schema_context: str,
    query_results: list[dict]
) -> tuple[str, dict | None]:
    """
    Send the actual aggregated results to Claude.
    Ask it to write a plain-English narrative and suggest one chart.
    """

    # Format the query results as readable text for Claude
    results_text = []
    for r in query_results:
        if r["error"]:
            continue  # Skip failed queries
        results_text.append(f"\n--- {r['title']} ---")
        results_text.append(f"Why interesting: {r['insight']}")
        if r["columns"] and r["rows"]:
            results_text.append("  " + " | ".join(r["columns"]))
            for row in r["rows"][:20]:  # Cap at 20 rows per result
                results_text.append("  " + " | ".join(row))

    prompt = f"""You are a friendly data analyst helping a non-technical person
understand their data.

Here is the database schema:
{schema_context}

Here are the results of several aggregation queries run against the full dataset:
{"".join(results_text)}

Please do two things:

1. Write a narrative analysis (5-7 paragraphs) in plain English. Be specific —
   reference actual numbers and findings from the query results above.
   Cover the most interesting patterns, trends, and anomalies.
   Keep it conversational — no SQL, no jargon.

2. After your narrative, on a new line write CHART_JSON: followed by a JSON
   object for ONE bar chart that best illustrates a key finding, like:
   {{"type":"bar","labels":["Mon","Tue","Wed"],"values":[120,340,89],"title":"Incidents by Day"}}

   Pick the query result that would make the most compelling chart.
   If nothing is chart-worthy, write CHART_JSON: null
"""

    message = client.messages.create(
        model="claude-sonnet-4-6",
        max_tokens=2000,
        messages=[{"role": "user", "content": prompt}],
    )

    full_text = message.content[0].text

    # Split narrative from chart JSON
    chart_idx = full_text.find("CHART_JSON:")
    if chart_idx > -1:
        narrative = full_text[:chart_idx].strip()
        chart_raw = full_text[chart_idx + len("CHART_JSON:"):].strip()
        try:
            chart_data = json.loads(chart_raw)
        except json.JSONDecodeError:
            chart_data = None
    else:
        narrative = full_text.strip()
        chart_data = None

    return narrative, chart_data


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@app.post("/upload")
async def upload_database(file: UploadFile = File(...)):
    """
    Accept a database file, detect its type, extract schema + samples.
    Returns schema/sample strings to the frontend — no AI call yet.
    """
    contents = await file.read()

    # Close temp file before opening it with sqlite3/duckdb (Windows requirement)
    tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    tmp.write(contents)
    tmp.close()
    tmp_path = tmp.name

    try:
        schema_context, sample_context, db_type = extract_schema_and_samples(tmp_path)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to read database: {str(e)}")
    finally:
        try:
            os.unlink(tmp_path)
        except Exception:
            pass

    # Encode file contents as base64 so the frontend can send it back
    # for the analysis step (we need the actual file to run queries)
    import base64
    file_data = base64.b64encode(contents).decode("utf-8")

    return {
        "schema_context": schema_context,
        "sample_context": sample_context,
        "db_type": db_type,
        "file_data": file_data,
    }


@app.post("/analyze")
async def analyze(req: AnalyzeRequest):
    """
    Full two-step analysis pipeline:
      1. Ask Claude what queries to run
      2. Run those queries against the real database
      3. Ask Claude to interpret the results
    """
    import base64

    # Decode the database file back from base64
    file_bytes = base64.b64decode(req.file_data)

    # Write to a temp file for querying
    tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    tmp.write(file_bytes)
    tmp.close()
    tmp_path = tmp.name

    try:
        # Step 1 — Ask Claude to suggest aggregation queries
        queries = ask_claude_for_queries(req.schema_context, req.sample_context)

        # Step 2 — Run those queries against the real database
        query_results = run_queries(tmp_path, req.db_type, queries)

        # Step 3 — Ask Claude to write narrative from real results
        narrative, chart_data = ask_claude_for_narrative(
            req.schema_context, query_results
        )

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Analysis failed: {str(e)}")
    finally:
        try:
            os.unlink(tmp_path)
        except Exception:
            pass

    return {
        "narrative": narrative,
        "chart_data": chart_data,
        "query_results": query_results,  # Frontend can show these as data tables
    }


@app.get("/health")
async def health():
    return {"status": "ok"}