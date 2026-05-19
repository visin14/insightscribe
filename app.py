

import os
import sqlite3
import json
from datetime import datetime
from functools import wraps
from flask import Flask, render_template, request, redirect, url_for, session, flash, jsonify
from werkzeug.security import generate_password_hash, check_password_hash
from dotenv import load_dotenv
from groq import Groq

load_dotenv()


app = Flask(__name__)
app.secret_key = os.getenv("FLASK_SECRET", "change-me-in-production")

DB_PATH = os.path.join(os.path.dirname(__file__), "data.db")
GROQ_KEY = os.getenv("GROQ_API_KEY")
client = Groq(api_key=GROQ_KEY) if GROQ_KEY else None


# ----------------------- DB -----------------------
def db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            company TEXT,
            email TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS analyses (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            title TEXT,
            transcript TEXT NOT NULL,
            result_json TEXT NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY(user_id) REFERENCES users(id)
        );
        """)


init_db()


# ----------------------- Auth helpers -----------------------
def login_required(f):
    @wraps(f)
    def w(*a, **kw):
        if "user_id" not in session:
            return redirect(url_for("login"))
        return f(*a, **kw)
    return w


# ----------------------- AI -----------------------
SYSTEM_PROMPT = """You are an expert client-conversation analyst for a B2B client-services company.

Given a transcript (call, meeting, or email thread), return STRICT JSON with this shape:
{
  "sentiment": {
    "overall": "positive" | "neutral" | "negative",
    "score": <float -1 to 1>,
    "positive_pct": <int 0-100>,
    "neutral_pct": <int 0-100>,
    "negative_pct": <int 0-100>,
    "tone": "<one short phrase>"
  },
  "summary": "<2-3 sentence executive summary>",
  "key_topics": ["<topic>"],
  "action_items": ["<action>"],
  "risks": ["<risk>"],
  "opportunities": ["<opportunity>"],
  "client_quotes": ["<quote>"]
}

Percentages must sum to 100. Be concise and specific. Output JSON only, no markdown.
"""

def analyze_transcript(text: str) -> dict:
    if not client:
        # Fallback heuristic so the app still works without a key.
        pos = sum(text.lower().count(w) for w in ["great", "love", "thanks", "happy", "excellent", "good"])
        neg = sum(text.lower().count(w) for w in ["bad", "issue", "problem", "angry", "delay", "wrong", "frustrat"])
        total = max(pos + neg, 1)
        p = int(pos / total * 100); n = int(neg / total * 100); nu = 100 - p - n
        overall = "positive" if p > n else "negative" if n > p else "neutral"
        return {
            "sentiment": {"overall": overall, "score": (pos - neg) / max(total, 1),
                          "positive_pct": p, "neutral_pct": nu, "negative_pct": n,
                          "tone": "heuristic estimate (no API key)"},
            "summary": "Add OPENAI_API_KEY to .env for full AI analysis. This is a keyword fallback.",
            "key_topics": [], "action_items": [], "risks": [], "opportunities": [], "client_quotes": []
        }

    resp = client.chat.completions.create(
        model="llama-3.3-70b-versatile",
        response_format={"type": "json_object"},
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": f"TRANSCRIPT:\n\n{text[:15000]}"},
        ],
        temperature=0.2,
    )
    return json.loads(resp.choices[0].message.content)


# ----------------------- Routes -----------------------
@app.route("/")
def home():
    if "user_id" in session:
        return redirect(url_for("dashboard"))
    return redirect(url_for("login"))


@app.route("/signup", methods=["GET", "POST"])
def signup():
    if request.method == "POST":
        company = request.form.get("company", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        if not email or len(password) < 6:
            flash("Email and a password of 6+ characters are required.", "error")
            return render_template("signup.html")
        try:
            with db() as c:
                c.execute(
                    "INSERT INTO users (company, email, password_hash, created_at) VALUES (?,?,?,?)",
                    (company, email, generate_password_hash(password), datetime.utcnow().isoformat()),
                )
            flash("Account created. Please sign in.", "success")
            return redirect(url_for("login"))
        except sqlite3.IntegrityError:
            flash("An account with that email already exists.", "error")
    return render_template("signup.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        with db() as c:
            user = c.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
        if user and check_password_hash(user["password_hash"], password):
            session["user_id"] = user["id"]
            session["email"] = user["email"]
            session["company"] = user["company"]
            return redirect(url_for("dashboard"))
        flash("Invalid email or password.", "error")
    return render_template("login.html")


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


@app.route("/dashboard")
@login_required
def dashboard():
    with db() as c:
        rows = c.execute(
            "SELECT id, title, result_json, created_at FROM analyses WHERE user_id=? ORDER BY id DESC",
            (session["user_id"],),
        ).fetchall()
    items = []
    agg = {"positive": 0, "neutral": 0, "negative": 0}
    for r in rows:
        data = json.loads(r["result_json"])
        items.append({"id": r["id"], "title": r["title"], "created_at": r["created_at"], "data": data})
        agg[data["sentiment"]["overall"]] = agg.get(data["sentiment"]["overall"], 0) + 1
    return render_template("dashboard.html", items=items, agg=agg)


@app.route("/analyze", methods=["GET", "POST"])
@login_required
def analyze():
    if request.method == "POST":
        title = request.form.get("title", "Untitled transcript").strip() or "Untitled transcript"

        # ALWAYS initialize transcript first
        transcript = request.form.get("transcript", "").strip()

        # SAFE file handling
        uploaded_file = request.files.get("file")

        if uploaded_file and uploaded_file.filename:
            if uploaded_file.filename.endswith(".txt"):
                transcript = uploaded_file.read().decode("utf-8").strip() or transcript

        if len(transcript) < 30:
            flash("Please paste or upload a transcript of at least 30 characters.", "error")
            return render_template("analyze.html", title=title, transcript=transcript)

        try:
            result = analyze_transcript(transcript)
        except Exception as e:
            flash(f"AI analysis failed: {e}", "error")
            return render_template("analyze.html", title=title, transcript=transcript)

        with db() as c:
            cur = c.execute(
                "INSERT INTO analyses (user_id, title, transcript, result_json, created_at) VALUES (?,?,?,?,?)",
                (session["user_id"], title, transcript, json.dumps(result), datetime.utcnow().isoformat()),
            )
            new_id = cur.lastrowid

        return redirect(url_for("view_analysis", aid=new_id))

    return render_template("analyze.html")

@app.route("/analysis/<int:aid>")
@login_required
def view_analysis(aid):
    with db() as c:
        row = c.execute(
            "SELECT * FROM analyses WHERE id=? AND user_id=?", (aid, session["user_id"])
        ).fetchone()
    if not row:
        flash("Analysis not found.", "error")
        return redirect(url_for("dashboard"))
    return render_template("analysis.html", a=row, data=json.loads(row["result_json"]))


if __name__ == "__main__":
    app.run(debug=True)
