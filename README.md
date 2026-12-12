# Restaurant Brain

This repository holds a "restaurant brain" prototype built by a student team at MTC Berkeley. The brain is an assistant that a restaurant owner can ask questions about their own business, such as sales, menu items, staff, and reviews, and get useful answers back.

> **Public demo copy.** Everything here runs on **simulated data**: a made-up restaurant called Demo Taqueria. It contains no real restaurant, customer, or staff data, no database connection, and no API keys. Bring your own Anthropic API key to get real model answers; without one you get placeholder answers.

## First milestone

The first goal is a basic working version: a restaurant owner asks about 10 everyday questions (sales, menu, staff, hours, reviews) and gets reasonable answers drawn from the restaurant's own data, and the brain never guesses when the data isn't there.

## How the pieces fit together

When an owner types a question into the app, the frontend sends it to the backend. The backend looks up the relevant information in memory (the restaurant's data and anything the owner has said before), sends the question and that information to the Claude API, and returns the answer to the frontend.

| Folder | What it holds | Main team |
|---|---|---|
| `backend/` | The FastAPI server that receives questions and returns answers | LLM |
| `memory/` | The database schema, the memory plan, and the code that reads and stores data | Memory and Data |
| `frontend/` | The React chat screen the owner uses | UI/UX |
| `docs/` | Plans, decisions, and notes that everyone should be able to find | Everyone |

## Running it on your computer

You need Python 3.11 or newer and Node.js 20 or newer.

**Backend**

```bash
cd backend
python -m venv .venv
source .venv/bin/activate        # on Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp ../.env.example ../.env       # then put your own API key in .env
uvicorn app.main:app --reload
```

The backend runs at http://localhost:8000. You can open http://localhost:8000/docs to try the endpoints in your browser. Without an API key, the `/ask` endpoint returns a placeholder answer so you can still test the rest of the flow.

**Frontend**

```bash
cd frontend
npm install
npm run dev
```

The chat screen runs at http://localhost:5173 and talks to the backend above.

## Rules that keep the project safe

- Never commit API keys, passwords, or real restaurant data. Keys go in your local `.env` file, which git ignores. Use `.env.example` to show which settings exist, with no real values in it.
- Real customer or restaurant data stays out of this repository. Use the small made-up sample data in `memory/sample_data/` for testing.
- Work on your own branch and merge through a pull request. See `CONTRIBUTING.md`.
