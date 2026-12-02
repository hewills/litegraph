# LiteGraph: AI Analyzer for SQLite and DuckDB

Upload a SQLite or DuckDB database and get a plain-English analysis of what's in it, plus a chart of the most interesting finding.

Built with FastAPI (Python), React, and Claude. I built it to explore the 700K+ Eugene Police dispatch records collected by my [EPD-Scraper](https://github.com/hewills/EPD-Scraper) pipeline, and it works on any SQLite or DuckDB file.

<img width="928" height="478" alt="chart" src="https://github.com/user-attachments/assets/a1f0dfa7-c04d-4aa8-9272-c5d6909e1981" />

<img width="926" height="255" alt="analysis" src="https://github.com/user-attachments/assets/e4643975-87f2-458b-a921-fb94918f369c" />
---

## How it works

The model plans the analysis and explains the results. The database does the actual computing.

1. **Profile the database.** The backend detects whether the file is SQLite or DuckDB (by file header, then by trying each driver). It then reads every table's columns, row count, and 5 sample rows.
2. **Plan the queries.** Claude gets the schema and samples and returns 6–8 SQL aggregation queries as JSON, each with a title and a one-line reason. The prompt limits it to simple `GROUP BY` queries with a `LIMIT`.
3. **Run them on the real data.** Each query runs against the full database. A query that fails is recorded with its error and skipped, so one bad query doesn't stop the analysis.
4. **Explain the results.** Claude gets only the aggregated results, never the full dataset. It writes a plain-English narrative that cites the actual numbers and picks one result to chart.

The frontend shows the narrative, a Chart.js bar chart, and a "Data behind the analysis" section with each query's result table, so every claim can be checked against the numbers.

---

## Project structure

```
litegraph/
├── backend/
│   ├── main.py            FastAPI server: type detection, profiling, Claude calls, query runner
│   ├── requirements.txt   Python dependencies
│   └── .env.example       Copy to .env and add your Anthropic API key
└── frontend/
    ├── index.html
    ├── package.json
    ├── vite.config.js
    └── src/
        ├── App.jsx        React UI: upload, schema view, narrative, chart, result tables
        └── index.jsx      React entry point
```

---

## Setup

You'll need Python 3.12, Node.js, and an [Anthropic API key](https://console.anthropic.com/).

### Backend

```bash
cd backend
python -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env            # then add your API key to .env
```

### Frontend

```bash
cd frontend
npm install
```

---

## Running

Use two terminals.

**Backend**

```bash
cd backend
source venv/bin/activate        # Windows: venv\Scripts\activate
uvicorn main:app --reload
```

Check http://localhost:8000/health to confirm it's running.

**Frontend**

```bash
cd frontend
npm run dev
```

Open http://127.0.0.1:5173.

---

## Using it

1. Choose a `.db`, `.sqlite`, or `.sqlite3` file. DuckDB files work too if saved with one of these extensions.
2. Review the schema and row counts.
3. Click **Analyze my data**.
4. Read the narrative, look at the chart, and check the result tables behind it.

To try it on real data, build `epd_dispatch.db` with [EPD-Scraper](https://github.com/hewills/EPD-Scraper).

---

## Design notes and limits

- **Privacy:** the model sees the schema, 5 sample rows per table, and aggregate results. Don't upload data whose sample rows you can't send to an external API.
- **Generated SQL** runs against a temporary copy of the uploaded file, which is deleted afterward. Your original file is never modified.
- **File size:** the uploaded file goes to the browser and back between the upload and analyze steps. That's fine for a local tool, but very large files would be better kept on the server.
- **Charts:** only one bar chart per analysis for now.

---

## Troubleshooting

| Problem | Fix |
|---|---|
| CORS error in the browser | Make sure the backend is running on port 8000 and the frontend on 127.0.0.1:5173 |
| "File format not recognized" | The file must be a valid SQLite or DuckDB database |
| "Analysis failed" | Check `ANTHROPIC_API_KEY` in `backend/.env` |
| `npm: command not found` | Install Node.js from nodejs.org |
