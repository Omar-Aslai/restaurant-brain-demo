# Milestone 1

## Goal

Build a basic working version of the brain, connected to one restaurant's data. A restaurant owner can ask about 10 everyday questions about their business and get reasonable answers. We check those answers against what the owner would actually say, and nothing breaks the privacy and consent rules. This public copy uses simulated data.

## What each team contributes

- **LLM team:** the backend code that takes a question, looks up the right data, and writes an answer. For this milestone, it only needs to handle the 10 test questions well.
- **Memory and Data team:** the schema, the memory plan, and the code that stores and reads restaurant data.
- **UI/UX team:** the simplest screen an owner could use to ask a question and read the answer.
- **PMs:** the 10 test questions, the pass criteria, and the test restaurant.

## What "done" means

Someone types each of the 10 questions into the chat screen. The answers come back from the restaurant's data. A simple sheet records whether each answer matched what the owner said. If 7 or 8 of the 10 are acceptable, the milestone is met.

## Test questions

See `TEST_QUESTIONS` in `frontend/public/js/data.js` and `SIMULATED` in `backend/app/eval.py`.
