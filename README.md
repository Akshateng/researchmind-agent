# ResearchMind

**[Try the live demo](https://researchmind-agent-cfcab0.onrender.com/)** — Enter a research topic to generate a cited report. No account required.

The first visit after a period of inactivity may take about a minute while the server starts.

ResearchMind is a topic-driven AI research agent that finds scholarly papers and turns their metadata and abstracts into a structured, cited report plus a critical review. It uses FastAPI for its backend, React for its web interface, LangChain and Groq for report generation, public scholarly indexes for paper discovery, and Tavily to surface IEEE Xplore and ACM Digital Library records.

## How it works

The pipeline has four focused stages:

1. **Paper discovery** searches Semantic Scholar, OpenAlex, and Crossref. When configured, it also looks specifically in IEEE Xplore and ACM Digital Library.
2. **Evidence builder** deduplicates and ranks the papers, then prepares a numbered packet of bibliographic metadata and abstracts/snippets.
3. **Writer chain** produces a report with inline citations that map to the discovered papers.
4. **Critic chain** scores the report and identifies evidence, citation, and clarity gaps.

The React app displays linked papers, renders the final report, and shows critic feedback. FastAPI exposes the same workflow as a JSON API.

## Requirements

- Python 3.11 or later
- A [Groq API key](https://console.groq.com/keys)
- A [Tavily API key](https://app.tavily.com/) (optional, but required to add IEEE Xplore and ACM Digital Library discovery)

## Setup

Create and activate a virtual environment:

```bash
python3 -m venv .venv
source .venv/bin/activate
```

Install the dependencies:

```bash
pip install -r requirements.txt
```

Create a `.env` file in the project root with your credentials:

```env
GROQ_API_KEY=your_groq_api_key
TAVILY_API_KEY=your_tavily_api_key  # optional: adds IEEE/ACM discovery
```

Never commit `.env`; it is already excluded through `.gitignore`.

## Run the web app

In the first terminal, start the FastAPI service:

```bash
uvicorn api:app --reload
```

In a second terminal, start the React app:

```bash
cd frontend
npm install
npm run dev
```

Open the Vite URL printed in the terminal (usually `http://localhost:5173`). Enter a topic and select **Run research**. The API documentation is at `http://localhost:8000/docs`.

## Run from the terminal

For an interactive command-line version:

```bash
python3 pipeline.py
```

Enter a topic when prompted. The terminal prints the search output, scraped content, final report, and critic feedback.

## Production build and testing

Run from the project root with Python 3.11, uv, Node 24 and Chrome installed.

```sh
uv venv --python 3.11 .venv
uv pip install -r requirements-dev.in -c requirements.lock
npm --prefix frontend ci
npm --prefix frontend run build
.venv/bin/coverage run --source=api,agents,auth,pipeline,tools -m unittest -v
.venv/bin/coverage report
node frontend/test.mjs
```

The Python tests run offline. The Chrome test creates a disposable database and calls the real providers using your local .env settings. It consumes API quota. It uses localhost port 19135.

For a single local origin, run `.venv/bin/python -m uvicorn api:app` after building the frontend. Open http://127.0.0.1:8000. DATABASE_PATH selects the SQLite file.


## Render

The included blueprint runs one free Docker service. Set GROQ_API_KEY and optional TAVILY_API_KEY on the host. Never commit credentials.

Queries are sent to external search and AI providers. Avoid sensitive topics. Download important reports because the SQLite database on the free instance can reset after inactivity, restarts or redeployment.
