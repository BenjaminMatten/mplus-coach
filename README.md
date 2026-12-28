# Mythic+ Warcraft Logs Coach (`mplus-coach`)

A **World of Warcraft Mythic+ AI Coaching Agent** built on the **Google Agent Development Kit (ADK)**, paired with a portable **Agent Skill** (`mplus-wcl-coach/`) and an **Interactive MCP App UI** (`mplus-coach-app/`) powered by the **Warcraft Logs GraphQL API v2**.

Use it **locally in 60 seconds** (zero GCP infrastructure required — defaults to local SQLite sessions/memory and built-in synthetic demo logs if WCL credentials are unset), drop the skill into **Claude Code / Codex / Cursor / Antigravity**, or deploy the full enterprise stack to **Vertex AI Agent Engine / Cloud Run** with Terraform.

---

## Architecture Overview

```text
mythic_plus_coach_coordinator (LlmAgent · gemini-2.5-flash · PreloadMemoryTool + HITL tools)
└── mythic_plus_coaching_pipeline (SequentialAgent)
    ├── 1. log_ingestion_agent (LlmAgent · gemini-2.5-flash · WCL GraphQL v2 / Demo tools)
    ├── 2. parallel_log_analysts (ParallelAgent · include_contents="none")
    │   ├── triage_and_survivability_analyst (gemini-2.5-flash)
    │   ├── cooldown_and_reference_analyst   (gemini-2.5-flash)
    │   └── opener_and_gcd_analyst           (gemini-2.5-flash)
    └── 3. coaching_review_loop (LoopAgent · max_iterations=2 · Self-Eval Gate)
        ├── coaching_synthesizer_agent    (gemini-2.5-pro · output_schema=StructuredCoachingReport)
        └── coaching_quality_critic_agent (gemini-2.5-pro · approve_coaching_draft exit_loop)
```

**Production AgentOps Capabilities (local-first defaults, GCP-native upgrades):**
- **Tool & Interface Design**: Typed verb-object ADK `FunctionTool`s + MCP tools with full Google-style docstrings, Pydantic v2 & Zod schemas, and structured recovery-hint errors (`ReflectAndRetryToolPlugin`).
- **Context & Memory**: Dedicated coaching constitution (`mplus_coach/prompts.py`), `EventsCompactionConfig` + `ContextCacheConfig` + `ContextFilterPlugin`, persistent `DatabaseSessionService` (local SQLite default; Cloud SQL / `VertexAiSessionService` in GCP), and non-blocking async memory consolidation via `asyncio.create_task` in `after_agent_callback` (`SqliteCoachingMemoryService` locally / `VertexAiMemoryBankService` in GCP).
- **Orchestration & Safety**: `SequentialAgent` + `ParallelAgent` + generator-critic `LoopAgent`, strategic Flash/Pro model routing, `GuardrailPolicyPlugin` (prompt-injection blocking, Model Armor hook, WCL allow-lists) + Gemini `SafetySetting`, and Human-in-the-Loop confirmation gates (`require_confirmation=True` / `request_confirmation`) on destructive or file-writing actions.
- **Observability & Privacy**: Structured JSON logging (`JsonLogFormatter` locally / Cloud Logging in GCP), correlated Intent-vs-Outcome tool telemetry (`ObservabilityIntentOutcomePlugin`), OpenTelemetry tracing (`CloudTraceSpanExporter` + `AdkApp(enable_tracing=True)`), and active PII/secret redaction (deterministic local scrubber + Cloud DLP `deidentify_content`).
- **Evals & IaC**: Golden ADK evaluation suite (`evals/mplus_coach.evalset.json` + `evals/test_config.json`), Terraform GCP stack (`terraform/`), `Dockerfile`, `cloudbuild.yaml`, and GitHub Actions CI (`.github/workflows/ci.yml`).

---

## Quickstart for Local Use (No GCP Project Required)

Choose whichever local workflow fits how you want to run `mplus-coach`:

### Option 1: Local ADK Agent (Web UI or CLI) — Recommended
Runs locally using your `GOOGLE_API_KEY`, persistent local SQLite (`data/mplus_coach_sessions.db` + `data/mplus_coach_memory.db`), and automatic synthetic Mythic+ demo logs if `WCL_CLIENT_ID` / `WCL_CLIENT_SECRET` are omitted:

```bash
git clone https://github.com/BenjaminMatten/mplus-coach.git
cd mplus-coach

# Create a virtualenv and install local dependencies (no GCP SDK needed locally)
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"

# Configure your Gemini API key (WCL_CLIENT_ID / WCL_CLIENT_SECRET are optional!)
cp .env.example .env
# Edit .env and set GOOGLE_API_KEY=...

# Launch the interactive ADK Web UI (persisted in local SQLite):
adk web --session_service_uri=sqlite+aiosqlite:///./data/mplus_coach_sessions.db .

# Or run directly in your terminal:
mplus-coach
```

Try this prompt immediately (works offline with built-in demo logs even without WCL credentials):
> `Coach Kaldor (Frost Mage) in Priory +16 using report DEMO1234567890AB fight 4 and compare against REF1234567890XYZ fight 2.`

### Option 2: Portable Coaching Skill (`mplus-wcl-coach/`)
Copy the `mplus-wcl-coach/` folder (or download [downloads/mplus-wcl-coach-portable.zip](downloads/mplus-wcl-coach-portable.zip)) directly into your AI coding harness:

| Harness | Global Skills Path | Project Skills Path |
| --- | --- | --- |
| **Claude Code** | `~/.claude/skills/mplus-wcl-coach/` | `.claude/skills/mplus-wcl-coach/` |
| **Codex / OpenCode / Agent Skills** | `~/.agents/skills/mplus-wcl-coach/` | `.agents/skills/mplus-wcl-coach/` |
| **Cursor** | `~/.cursor/skills/mplus-wcl-coach/` | `.cursor/skills/mplus-wcl-coach/` |
| **Google Antigravity** | `~/.gemini/config/skills/mplus-wcl-coach/` | `.agents/skills/mplus-wcl-coach/` |

Optionally connect Warcraft Logs MCP (`warcraftlogs-mcp@latest`, or via `scripts/warcraftlogs-mcp-wrapper.mjs` if your client ignores `structuredContent`):
```json
{
  "mcpServers": {
    "warcraftlogs": {
      "command": "node",
      "args": ["/absolute/path/to/scripts/warcraftlogs-mcp-wrapper.mjs"],
      "env": {
        "WCL_CLIENT_ID": "<YOUR_CLIENT_ID>",
        "WCL_CLIENT_SECRET": "<YOUR_CLIENT_SECRET>"
      }
    }
  }
}
```

### Option 3: Interactive MCP App Side-Pane UI (`mplus-coach-app/`)
```bash
cd mplus-coach-app
npm install
npm run build:ui
```
Register `mplus-coach-app/src/server.mjs` in your MCP config (or paste [UI_BUILDER_PROMPT.md](UI_BUILDER_PROMPT.md) into any harness).

---

## Testing & Automated Evaluation

```bash
# Run unit & ADK integration tests
pytest -v

# Run the deterministic offline golden eval suite (no API key needed)
python3 evals/run_evals.py --mode=offline

# Run live ADK golden evaluations against Gemini with thresholds (evals/test_config.json)
adk eval mplus_coach evals/mplus_coach.evalset.json --config_file_path=evals/test_config.json
```

---

## Enterprise GCP Deployment (Optional)

When you are ready to deploy with Cloud SQL sessions, Secret Manager, Cloud Logging, Cloud Trace, Cloud DLP, and Model Armor:

```bash
# Install optional GCP enterprise extras
pip install -e ".[gcp]"

# 1. Provision GCP infrastructure (APIs, IAM SA, Artifact Registry, Secret Manager, Cloud SQL, Cloud Run)
cd terraform
terraform init
terraform apply \
  -var="project_id=${GOOGLE_CLOUD_PROJECT}" \
  -var="region=${GOOGLE_CLOUD_LOCATION:-us-central1}" \
  -var="container_image=${GOOGLE_CLOUD_LOCATION:-us-central1}-docker.pkg.dev/${GOOGLE_CLOUD_PROJECT}/mplus-coach/mplus-coach:latest"

# 2. Or deploy directly via ADK CLI / Google Agents CLI with Cloud Trace enabled:
adk deploy agent_engine \
  --project="${GOOGLE_CLOUD_PROJECT}" \
  --region="${GOOGLE_CLOUD_LOCATION:-us-central1}" \
  --display_name="Mythic+ Warcraft Logs Coach" \
  --trace_to_cloud \
  mplus_coach

# Or deploy to Cloud Run with built-in UI & tracing:
adk deploy cloud_run \
  --project="${GOOGLE_CLOUD_PROJECT}" \
  --region="${GOOGLE_CLOUD_LOCATION:-us-central1}" \
  --service_name="mplus-coach" \
  --trace_to_cloud \
  --with_ui \
  mplus_coach
```

You can also trigger automated CI/CD builds and Cloud Run deployments via `gcloud builds submit --config=cloudbuild.yaml .` (or scaffold extensions using `google-agents-cli` / Agent Starter Pack).

---

## Repository Structure

```text
mplus-coach/
├── agent.py                                # Root ADK entry point re-exporting app & root_agent
├── pyproject.toml                          # Python package & local/gcp/dev extras
├── .env.example                            # Safe environment template (never commit .env)
├── Makefile                                # 1-command local dev, evals, and GCP deploy targets
├── Dockerfile                              # Non-root production container for Cloud Run
├── cloudbuild.yaml                         # Cloud Build CI/CD pipeline
├── .github/workflows/ci.yml                # GitHub Actions CI (tests, evals, MCP build, Terraform)
├── mplus_coach/                            # Root-level ADK Multi-Agent Python package
│   ├── agent.py                            # Coordinator + Sequential + Parallel + Critic Loop App
│   ├── config.py                           # Model routing + Secret Manager / local .env loader
│   ├── schemas.py                          # Strict Pydantic v2 input/output & CoachingReport schemas
│   ├── prompts.py                          # System-instruction constitution & specialist prompts
│   ├── tools.py                            # 10 verb-object ADK tools + guided errors + HITL gates
│   ├── plugins.py                          # GuardrailPolicyPlugin & ObservabilityIntentOutcomePlugin
│   ├── memory.py                           # Persistent Database/Vertex sessions + async memory
│   ├── pii_redaction.py                    # Local deterministic scrubber + Cloud DLP deidentify_content
│   ├── telemetry.py                        # Structured JSON logging + OpenTelemetry Cloud Trace
│   ├── wcl_client.py                       # Async WCL GraphQL v2 client + offline demo fixtures
│   ├── server.py                           # FastAPI API + Vertex AI Agent Engine AdkApp
│   └── cli.py                              # Easy local interactive CLI (`mplus-coach`)
├── evals/                                  # Golden ADK EvalSet, thresholds & offline/live runner
├── tests/                                  # Unit & ADK integration test suites
├── terraform/                              # GCP Infrastructure as Code (Cloud Run, Cloud SQL, Secrets, IAM)
├── mplus-wcl-coach/                        # Portable Agent Skill (SKILL.md + rubrics + ingestion guide)
├── mplus-coach-app/                        # Interactive MCP App UI (Node.js + Zod + esbuild)
├── scripts/warcraftlogs-mcp-wrapper.mjs    # Optional stdio wrapper for structuredContent MCP clients
└── UI_BUILDER_PROMPT.md                    # Prompt to recreate the M+ Coach UI in any harness
```
