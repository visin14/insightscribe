# InsightScribe

Turn client transcripts into actionable insights with AI — sentiment, tone, key topics, action items, risks, and opportunities.

## Setup

```bash
pip install -r requirements.txt
cp .env.example .env       # then add your OPENAI_API_KEY
python app.py
```

Open http://127.0.0.1:5000 — sign up, then paste a call/meeting transcript.

## Stack
- Python + Flask
- SQLite (auto-created `data.db`)
- HTML + CSS (no React, no JS framework)
- OpenAI `gpt-4o-mini` for analysis (works without a key in heuristic-fallback mode)
