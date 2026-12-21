# Load / abuse check (Locust)

Tool: **Locust** (pure Python, installs from PyPI: `pip install locust`). k6 was not used because its binary comes from a host this environment cannot reach.
Nothing here is copied into a production image: this folder sits outside `omniflow-backend/` and `omniflow-frontend/` (the Docker build contexts).

```bash
export DATABASE_URL="postgresql+asyncpg://<db-user>:<db-password>@localhost:5432/omni_ci"   # a THROW-AWAY database with the OmniFlow schema (alembic head)
export PGBOUNCER_PORT=6432                                                              # optional: put a PgBouncer (transaction mode) in front, like production
loadtest/run_local.sh --rate-limit off --stages "25 50 100 150 200 300" --seconds 25   # capacity numbers
loadtest/run_local.sh --rate-limit on  --stages "100 300"                               # abuse protections switched on
```
`run_local.sh` seeds one test office (`LOADTEST`, removed at the end), starts the gateway with 4 uvicorn workers (as `docker-compose.prod.yml`), runs each stage and prints one line:
`users, requests/s, p50/p95/p99 (ms), client-side failures, server_errors` (server_errors = error lines in the gateway log during the stage: failed persists, tenant look-up time-outs, unhandled exceptions).
Traffic mix (`locustfile.py`): 60 % signed WhatsApp inbound texts, 30 % health + anonymous API, 10 % abuse (forged/missing signature, 2 MB body, malformed JSON, Telegram wrong secret, bad bearer). Abuse answers must be clean 4xx.

Limits of this setup — read before quoting numbers (`docs/capacity.md` has the results and the honest caveats): no Kafka, no workers, no LLM; load generator and server share the same 4 cores.
Never run it against production or a server you do not own.
