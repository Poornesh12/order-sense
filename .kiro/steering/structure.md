# Project structure

```
ordersense/                         (repository root)
├── docker-compose.yml              postgres, localstack, backend, worker, frontend
├── .env.example                    safe local defaults (copy to .env)
├── README.md
├── docker/
│   └── localstack/init/ready.d/    creates the event bus, rule and debug queue on start
├── backend/
│   ├── Dockerfile
│   ├── pyproject.toml              dependencies + ruff + pytest config
│   ├── alembic.ini
│   ├── alembic/
│   │   ├── env.py                  async env, imports app.models for autogenerate
│   │   └── versions/               one file per migration, never edited after merge
│   ├── app/
│   │   ├── main.py                 create_app(): routers, middleware, exception handlers
│   │   ├── cli.py                  seed, create-admin, embed-products, ingest-knowledge
│   │   ├── core/                   config, database (session managers), security, dependencies,
│   │   │                           exceptions, responses (envelope), logging, time (cutoffs/timezone)
│   │   ├── models/                 SQLAlchemy models, one file per aggregate
│   │   ├── schemas/                Pydantic request/response models, one file per area
│   │   ├── crud/                   query functions, no business rules
│   │   ├── services/               business rules + transactions (used by routers AND agent tools)
│   │   ├── routers/                FastAPI routers, one file per area, all under /api/v1
│   │   ├── events/                 event contracts, outbox writer, EventBridge publisher, worker
│   │   ├── agent/                  llm client, embeddings, rag, tools/ (+ policy), runner, prompts,
│   │   │                           events (turn events/SSE), telemetry, budget, replay, subagents,
│   │   │                           workflows/, autopilot/, memory
│   │   └── mcp/                    MCP server over the shared tool registry (spec 05)
│   ├── seed/                       demo data (JSON) + knowledge/*.md
│   ├── evals/                      scenarios/, rubrics/, judge_calibration/, cassettes/, baselines/, harness/
│   └── tests/
│       ├── unit/                   no DB, no network (fake LLM, fake publisher)
│       └── integration/            real Postgres test DB (+ LocalStack for event tests)
└── frontend/
    ├── Dockerfile
    ├── public/config.json          runtime config for local
    └── src/
        ├── view/                   screens: app shell, Login, Dashboard, OrderBuilder, Orders,
        │                           OrderDetail, Admin/*, Assistant (drawer)
        ├── components/             shared UI pieces
        ├── redux/                  storeInitializer + slices (auth, assistant, ...)
        ├── config/config.tsx       runtime config loader + API URL builders
        ├── utils/axiosInstance.ts  base URL, bearer token, refresh-on-401
        ├── hooks/
        └── styles/                 theme + global SCSS
```

## Rules

- Dependency direction: `routers → services → crud → models`. `agent/tools → services`. `events` is used by services (outbox writes) and the worker. Nothing imports from `routers`.
- One service function = one use case, and owns its transaction (`async with session.begin()`), so a router or an agent tool can call it the same way.
- Every service function that changes data takes an `actor: CurrentUser` and a `source: "ui" | "assistant" | "system"`, which go into the audit log.
- Every list query that returns locations, orders or anything under them is **scoped** by the actor's route access in the CRUD layer (`scope_to_routes(query, actor)`). Admins bypass the scope.
- New table or column → new Alembic revision in the same change. Models and migrations must stay in sync; a test checks that autogenerate finds no differences.
- Agent tools never enforce safety only through prompts: permissions, scope, tool policies and confirmation are checked in code. Only `services/assistant_actions.confirm` may place or cancel on the assistant's behalf.
- Every change to the agent's behaviour (prompt, tool description/schema, model, policy) is checked with the eval suite against the saved baseline (spec 04).
- Tests mirror the app folders: `tests/unit/services/test_orders.py` tests `app/services/orders.py`.
