/*
  SQLite + DuckDB AI Analyzer — App.jsx
  ======================================
  Two-step AI analysis flow:

    1. Upload file  →  POST /upload  →  schema detected
    2. Analyze      →  POST /analyze →  Claude suggests queries,
                                        we run them on real data,
                                        Claude writes narrative from results

  The backend sends back:
    - narrative     : plain-English analysis
    - chart_data    : optional bar chart data
    - query_results : the actual aggregation tables Claude computed
*/

import { useState } from "react";
import axios from "axios";
import { Bar } from "react-chartjs-2";
import {
  Chart as ChartJS,
  CategoryScale,
  LinearScale,
  BarElement,
  Title,
  Tooltip,
  Legend,
} from "chart.js";

ChartJS.register(CategoryScale, LinearScale, BarElement, Title, Tooltip, Legend);

const API_BASE = "http://localhost:8000";

export default function App() {

  // ── State ──────────────────────────────────────────────────────────────────
  const [fileName, setFileName]           = useState("");
  const [schemaContext, setSchemaContext]  = useState("");
  const [sampleContext, setSampleContext]  = useState("");
  const [dbType, setDbType]               = useState("");
  const [fileData, setFileData]           = useState("");   // base64 file contents
  const [narrative, setNarrative]         = useState("");
  const [chartData, setChartData]         = useState(null);
  const [queryResults, setQueryResults]   = useState([]);   // aggregation tables
  const [uploading, setUploading]         = useState(false);
  const [analyzing, setAnalyzing]         = useState(false);
  const [analysisStep, setAnalysisStep]   = useState("");   // progress message
  const [error, setError]                 = useState("");


  // ── Step 1: Upload ─────────────────────────────────────────────────────────

  async function handleFileUpload(e) {
    const file = e.target.files[0];
    if (!file) return;

    setError("");
    setNarrative("");
    setChartData(null);
    setQueryResults([]);
    setSchemaContext("");
    setUploading(true);

    const formData = new FormData();
    formData.append("file", file);

    try {
      const res = await axios.post(`${API_BASE}/upload`, formData);
      setSchemaContext(res.data.schema_context);
      setSampleContext(res.data.sample_context);
      setDbType(res.data.db_type);
      setFileData(res.data.file_data);
      setFileName(file.name);
    } catch (err) {
      const detail = err.response?.data?.detail || "Could not read this file.";
      setError(detail);
    } finally {
      setUploading(false);
    }
  }


  // ── Step 2: Analyze ────────────────────────────────────────────────────────

  async function handleAnalyze() {
    setError("");
    setNarrative("");
    setChartData(null);
    setQueryResults([]);
    setAnalyzing(true);

    // Show the user what's happening — there are two AI calls happening
    setAnalysisStep("Step 1 of 3 — Asking Claude what to compute...");

    try {
      // Small delay so the step message renders before the request blocks
      await new Promise(r => setTimeout(r, 50));

      const res = await axios.post(`${API_BASE}/analyze`, {
        schema_context: schemaContext,
        sample_context: sampleContext,
        db_type: dbType,
        file_data: fileData,
      }, {
        // Long timeout — two AI calls + query execution can take ~15s
        timeout: 120000,
        onUploadProgress: () => {
          setAnalysisStep("Step 2 of 3 — Running queries against your data...");
        },
      });

      setAnalysisStep("Step 3 of 3 — Generating narrative...");
      setNarrative(res.data.narrative);
      setQueryResults(res.data.query_results || []);
      if (res.data.chart_data) setChartData(res.data.chart_data);

    } catch (err) {
      const detail = err.response?.data?.detail || "Analysis failed. Make sure the backend is running.";
      setError(detail);
    } finally {
      setAnalyzing(false);
      setAnalysisStep("");
    }
  }


  // ── Chart config ───────────────────────────────────────────────────────────

  const chartConfig = chartData ? {
    labels: chartData.labels,
    datasets: [{
      label: chartData.title || "",
      data: chartData.values,
      backgroundColor: "rgba(99, 102, 241, 0.75)",
      borderRadius: 4,
    }],
  } : null;

  const chartOptions = {
    responsive: true,
    plugins: {
      legend: { display: false },
      title: { display: !!chartData?.title, text: chartData?.title, font: { size: 14 } },
    },
    scales: { y: { beginAtZero: true } },
  };


  // ── Render ─────────────────────────────────────────────────────────────────

  return (
    <div style={styles.page}>

      <h1 style={styles.h1}>SQLite + DuckDB AI Analyzer</h1>
      <p style={styles.subtitle}>
        Upload a SQLite or DuckDB database. Claude will figure out what to compute,
        run real aggregations on your data, then explain what it found.
      </p>

      {/* ── Upload card ── */}
      <div style={styles.card}>
        <label style={styles.uploadBox}>
          <input
            type="file"
            accept=".db,.sqlite,.sqlite3"
            onChange={handleFileUpload}
            style={{ display: "none" }}
          />
          {uploading
            ? "Reading database..."
            : fileName
            ? `✓  ${fileName}  (${dbType})`
            : "Click to choose a database file  (.db · .sqlite · .sqlite3)"}
        </label>

        {schemaContext && (
          <div style={{ marginTop: "1.25rem" }}>
            <p style={styles.sectionLabel}>Tables detected</p>
            <pre style={styles.pre}>{schemaContext}</pre>
            <button
              onClick={handleAnalyze}
              disabled={analyzing}
              style={{ ...styles.button, opacity: analyzing ? 0.6 : 1, cursor: analyzing ? "not-allowed" : "pointer" }}
            >
              {analyzing ? analysisStep || "Analyzing…" : "✦  Analyze my data"}
            </button>
          </div>
        )}
      </div>

      {error && <p style={styles.error}>{error}</p>}

      {/* ── Narrative card ── */}
      {narrative && (
        <div style={styles.card}>
          <p style={styles.sectionLabel}>AI Analysis</p>
          <p style={styles.narrative}>{narrative}</p>
        </div>
      )}

      {/* ── Chart card ── */}
      {chartConfig && (
        <div style={{ ...styles.card, maxWidth: 620 }}>
          <p style={styles.sectionLabel}>Chart</p>
          <Bar data={chartConfig} options={chartOptions} />
        </div>
      )}

      {/* ── Query results tables ── */}
      {queryResults.length > 0 && (
        <div style={styles.card}>
          <p style={styles.sectionLabel}>Data behind the analysis</p>
          <p style={{ color: "#6b7280", fontSize: 14, marginBottom: "1.25rem" }}>
            These are the actual aggregations Claude ran on your full dataset.
          </p>

          {queryResults.map((result, i) => (
            <div key={i} style={{ marginBottom: "1.75rem" }}>

              {/* Query title + insight */}
              <p style={{ fontWeight: 600, margin: "0 0 2px" }}>{result.title}</p>
              <p style={{ fontSize: 13, color: "#6b7280", margin: "0 0 8px" }}>
                {result.insight}
              </p>

              {/* Error state */}
              {result.error && (
                <p style={{ fontSize: 13, color: "#dc2626" }}>
                  Query failed: {result.error}
                </p>
              )}

              {/* Results table */}
              {!result.error && result.rows.length > 0 && (
                <div style={{ overflowX: "auto" }}>
                  <table style={styles.table}>
                    <thead>
                      <tr>
                        {result.columns.map((col, j) => (
                          <th key={j} style={styles.th}>{col}</th>
                        ))}
                      </tr>
                    </thead>
                    <tbody>
                      {result.rows.map((row, j) => (
                        <tr key={j} style={{ background: j % 2 === 0 ? "#fff" : "#f9fafb" }}>
                          {row.map((cell, k) => (
                            <td key={k} style={styles.td}>{cell}</td>
                          ))}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}

            </div>
          ))}
        </div>
      )}

    </div>
  );
}


// ── Styles ──────────────────────────────────────────────────────────────────

const styles = {
  page: {
    maxWidth: 780,
    margin: "0 auto",
    padding: "2rem 1.5rem",
    fontFamily: "system-ui, -apple-system, sans-serif",
    color: "#111",
  },
  h1: {
    fontSize: 26,
    fontWeight: 700,
    margin: "0 0 6px",
  },
  subtitle: {
    color: "#6b7280",
    marginBottom: "2rem",
    lineHeight: 1.6,
  },
  card: {
    background: "#fff",
    border: "1px solid #e5e7eb",
    borderRadius: 12,
    padding: "1.5rem",
    marginBottom: "1.5rem",
  },
  uploadBox: {
    display: "block",
    border: "1.5px dashed #d1d5db",
    borderRadius: 8,
    padding: "2rem",
    textAlign: "center",
    cursor: "pointer",
    color: "#6b7280",
    fontSize: 15,
  },
  sectionLabel: {
    fontSize: 11,
    fontWeight: 600,
    letterSpacing: "0.08em",
    textTransform: "uppercase",
    color: "#9ca3af",
    margin: "0 0 8px",
  },
  pre: {
    background: "#f9fafb",
    border: "1px solid #e5e7eb",
    borderRadius: 6,
    padding: "0.75rem 1rem",
    fontSize: 13,
    fontFamily: "monospace",
    whiteSpace: "pre-wrap",
    overflowX: "auto",
    margin: 0,
  },
  button: {
    display: "inline-block",
    marginTop: "1rem",
    background: "#4f46e5",
    color: "#fff",
    border: "none",
    borderRadius: 8,
    padding: "0.6rem 1.5rem",
    fontSize: 15,
    fontWeight: 500,
  },
  narrative: {
    lineHeight: 1.8,
    whiteSpace: "pre-wrap",
    margin: 0,
  },
  error: {
    color: "#dc2626",
    fontSize: 14,
    marginBottom: "1rem",
  },
  table: {
    width: "100%",
    borderCollapse: "collapse",
    fontSize: 13,
  },
  th: {
    background: "#f3f4f6",
    padding: "6px 12px",
    textAlign: "left",
    fontWeight: 600,
    borderBottom: "1px solid #e5e7eb",
    whiteSpace: "nowrap",
  },
  td: {
    padding: "5px 12px",
    borderBottom: "1px solid #f3f4f6",
  },
};
