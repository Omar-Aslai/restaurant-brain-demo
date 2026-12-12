# How to contribute

These rules keep about 20 people from overwriting each other's work. They are short on purpose.

## Branches

Never push directly to `main`. Instead, create your own branch for each piece of work, and name it after your team and the task, for example:

```
llm/ask-endpoint
memory/schema-v1
uiux/chat-screen
```

To start a branch:

```bash
git checkout main
git pull
git checkout -b memory/schema-v1
```

## Pull requests

When your work is ready, push your branch and open a pull request on GitHub into `main`. In the description, say what you changed and why, and how someone can check that it works. Ask at least one person from your team, ideally your team lead, to review it before it is merged.

Keep pull requests small. One task per pull request is easier to review than a week of work at once.

## Secrets and data

- API keys and passwords belong only in your local `.env` file. If you add a new setting, add its name (with no real value) to `.env.example` so others know it exists.
- Do not commit real restaurant or customer data. Use `memory/sample_data/` for testing.
- If you accidentally commit a key, tell a team lead or PM right away so the key can be replaced. Deleting the file afterwards is not enough, because git keeps the history.

## Where things go

- Backend code: `backend/`
- Database schema and memory code: `memory/`
- Chat screen: `frontend/`
- Plans and decisions: `docs/`

If you are unsure where something belongs, ask in your team's Slack channel.
