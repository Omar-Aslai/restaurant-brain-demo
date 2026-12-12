# Memory

This folder belongs to the Memory and Data team. It holds everything about what the brain knows and remembers.

## What goes here

- **The schema.** The relational database design that follows from the ER diagram. Put it in `schema.sql` once it is ready.
- **The memory plan.** A short document listing what the system should remember (facts about the restaurant, things the owner has said before, past questions and answers) and how long each kind of information is kept. Put it in `memory-plan.md`.
- **The code that reads and stores data.** Right now `store.py` only reads the made-up file in `sample_data/`. It will be replaced by real database code later.

## Sample data

`sample_data/demo.json` is a made-up restaurant used for testing. It is not real data. Do not put real restaurant or customer data in this folder.
