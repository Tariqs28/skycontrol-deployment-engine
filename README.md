# SKY CONTROL: Automated Deployment Module

**Parse Terraform, see the cost, approve, then deploy to AWS, Azure or GCP, with live logs.**

![Tests](https://github.com/YOUR-USERNAME/skycontrol-deployment-engine/actions/workflows/tests.yml/badge.svg)

Course project · Cloud Computing · Frankfurt University of Applied Sciences · Winter semester 2025/26
Team: Joseph Antony · Noel George · Ramya Sai Murali · Amit Ephraim Sadhu · **Mohd Tariq Khan**

---

## The problem

Small and mid-sized companies increasingly run workloads on several clouds at once. Each cloud has its own console, its own pricing and its own way of deploying, so teams often find out what something costs **after** it's running.

SKY CONTROL is a cost and risk control platform for multi-cloud SMEs. This repository is its **Automated Deployment Module (Requirement 5)**: the part that takes infrastructure-as-code and deploys it safely.

## What it does

1. **Understands the config before running anything.** It parses Terraform (HCL2), detects the cloud provider, sorts every resource into a category (compute, storage, network, security, database, identity, management), and works out which resources depend on which, and therefore the order they must be created in.
2. **Estimates the cost up front.** Monthly and hourly cost per resource, per provider and per category, *before* deployment.
3. **Puts a human in the loop.** `init → validate → plan → cost estimate`, then the deployment **stops and waits for approval**. Only an explicit `approve` runs `apply`, and `reject` guarantees nothing is created.
4. **Streams progress live.** Every Terraform output line is pushed over a WebSocket as it happens and stored with the deployment.
5. **Handles credentials safely.** Cloud keys are read from the server environment and passed only to the Terraform process. They are never stored in the database, and the API only reports *whether* a provider is configured.

```mermaid
flowchart LR
    U[Client / Swagger UI] -->|REST| API[FastAPI backend]
    U <-->|WebSocket: live logs| API
    API --> P[Terraform parser<br/>python-hcl2]
    API --> C[Cost estimator<br/>pricing tables]
    API --> E[Deployment engine<br/>state machine]
    E --> T[Terraform CLI wrapper<br/>async subprocess]
    T --> AWS[(AWS)]
    T --> AZ[(Azure)]
    T --> GCP[(GCP)]
    API --> DB[(SQLite / PostgreSQL)]
```

### Deployment state machine

```mermaid
stateDiagram-v2
    [*] --> pending
    pending --> initializing
    initializing --> validating
    validating --> planning
    planning --> awaiting_approval
    planning --> applying: auto_approve
    awaiting_approval --> applying: POST /approve
    awaiting_approval --> rejected: POST /reject
    applying --> succeeded
    succeeded --> destroying: POST /destroy
    destroying --> destroyed
    initializing --> failed
    validating --> failed
    planning --> failed
    applying --> failed
```

Invalid transitions (for example approving a rejected deployment, or destroying something never applied) are refused with **HTTP 409**.

## Try it in 2 minutes, no cloud account needed

By default the module runs in **mock mode**: Terraform is simulated, so the whole workflow (parse, plan, cost, approval, live logs, destroy) works without the Terraform binary or any credentials.

**With Docker** (API + PostgreSQL):
```bash
git clone https://github.com/YOUR-USERNAME/skycontrol-deployment-engine.git
cd skycontrol-deployment-engine
docker compose up --build
```

**Or with plain Python** (SQLite):
```bash
cd backend
python -m venv venv && source venv/bin/activate      # Windows: venv\Scripts\activate
pip install -r requirements-dev.txt
uvicorn app.main:app --reload
```

Then open **http://localhost:8000/docs** for interactive API documentation.

### A full walkthrough with curl

```bash
# 1. Parse a config: providers, categories, dependencies, deployment order
curl -s -X POST localhost:8000/api/v1/parse/upload -F "file=@terraform-templates/azure-vm-basic.tf"

# 2. Cost before deploying
curl -s -X POST localhost:8000/api/v1/costs/estimate \
  -H "Content-Type: application/json" \
  -d "{\"content\": $(python3 -c 'import json;print(json.dumps(open("terraform-templates/azure-vm-basic.tf").read()))')}"

# 3. Create a workspace, then a deployment (it runs init/validate/plan and waits)
WS=$(curl -s -X POST localhost:8000/api/v1/workspaces -H "Content-Type: application/json" \
  -d "{\"name\":\"demo\",\"content\": $(python3 -c 'import json;print(json.dumps(open("terraform-templates/azure-vm-basic.tf").read()))')}" \
  | python3 -c 'import sys,json;print(json.load(sys.stdin)["id"])')
DEP=$(curl -s -X POST localhost:8000/api/v1/deployments -H "Content-Type: application/json" \
  -d "{\"workspace_id\":\"$WS\"}" | python3 -c 'import sys,json;print(json.load(sys.stdin)["id"])')

curl -s localhost:8000/api/v1/deployments/$DEP        # status: awaiting_approval, with plan + cost
curl -s -X POST localhost:8000/api/v1/deployments/$DEP/approve
curl -s localhost:8000/api/v1/deployments/$DEP/logs   # full Terraform output
```

Live logs: connect any WebSocket client to `ws://localhost:8000/api/v1/ws/deployments/<id>`.

## API

| Method | Endpoint | Purpose |
|---|---|---|
| POST | `/api/v1/parse/config` | Parse Terraform text |
| POST | `/api/v1/parse/upload` | Parse an uploaded `.tf` file |
| POST | `/api/v1/costs/estimate` | Cost estimate from text or a workspace |
| POST / GET / PATCH / DELETE | `/api/v1/workspaces[/{id}]` | Manage workspaces (config + variables) |
| POST | `/api/v1/deployments` | Start: init → validate → plan → cost → wait |
| GET | `/api/v1/deployments/{id}` | Status, plan summary, cost, outputs |
| GET | `/api/v1/deployments/{id}/logs` | Full log |
| POST | `/api/v1/deployments/{id}/approve` · `/reject` · `/destroy` | Move through the state machine |
| WS | `/api/v1/ws/deployments/{id}` | Live log and status stream |
| GET | `/api/v1/credentials/status` | Which providers are configured (booleans only) |

## Deploying for real

Set `TERRAFORM_MODE=real`, install Terraform (the Docker image already includes it), and give the server credentials for the cloud you're targeting; `.env.example` lists them. **Real deployments create resources that cost money.** Run `destroy` when you're done.

**Azure for Students:** student subscriptions often can't create a service principal with a client secret (missing RBAC permissions). The module therefore also supports **certificate-based** service principals and **Azure CLI** login (`ARM_USE_CLI=true` after `az login`). This came out of the team project's biggest blocker.

## Tests

```bash
cd backend && pytest -v
```

41 tests, run on every push (see badge):
- **Parser:** provider detection, 12 category rules, variable resolution and overrides, implicit dependencies, deployment order, multi-cloud detection, invalid HCL
- **Costs:** size-based pricing, OS disk add-on, fallbacks, totals, unpriced resources, disclaimer
- **API end to end:** workspace CRUD, approve, reject, auto-approve, destroy, 409 on invalid transitions, 404s, WebSocket streaming

CI also builds the Docker image.

## Project structure

```
backend/
  app/
    main.py                     FastAPI app, routers, health + credential status
    config.py                   settings from environment / .env
    db.py                       SQLAlchemy 2.0 models: Workspace, Deployment, status enum
    schemas.py                  Pydantic request/response models
    api/v1/                     parse, workspaces, deployments, costs, websocket
    services/
      terraform_parser.py       HCL2 → providers, categories, dependencies, order
      cost_estimator.py         monthly/hourly estimate; PricingSource interface
      deployment_engine.py      state machine, background tasks, log broker
      credentials.py            env-only credentials, Azure auth methods
    core/terraform_cli.py       real (async subprocess) and mock Terraform runners
  data/pricing/                 sample price tables (AWS, Azure, GCP)
  tests/                        pytest suite
  Dockerfile
terraform-templates/            sample configs for Azure, AWS and GCP
docker-compose.yml              API + PostgreSQL
```

## About this repository

> **This is a re-implementation.** The original team code from the course is not available to me, so in 2026 I rebuilt the module from the team's own architecture plan (tech stack, folder structure, endpoints, workflow and data models). The sample Azure template is the one the team used, with the personal SSH key replaced by a variable.

**Honest limits**
- **Prices are illustrative sample values, not live pricing**, and every estimate says so. `PricingSource` is the interface where a live pricing API (the platform's Requirements 3, 4 and 6) would plug in.
- **Mock mode** is what the tests exercise. Real mode runs the actual Terraform CLI with the same workflow but needs cloud credentials, so it isn't part of CI.
- **Not included from the original plan:** the React dashboard, Celery/Redis task queue, JWT authentication and remote Terraform state. Background work runs as asyncio tasks inside the API process. These are listed below as next steps.

## Roadmap

- Live pricing APIs (AWS Pricing API, Azure Retail Prices API, GCP Cloud Billing Catalog)
- Celery + Redis workers so long applies survive API restarts
- JWT authentication and per-user workspaces
- Remote Terraform state (S3 / Azure Blob / GCS) with locking
- Drift detection: scheduled `terraform plan` against deployed infrastructure
- React deployment dashboard (resource visualizer, cost panel, live log view)

## My contribution

<!-- Replace with what you did in the original team project, plus: -->
<!-- "Re-implemented the module in 2026 from the team's architecture plan, with tests, Docker and CI." -->
_To be completed._
