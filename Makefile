.PHONY: install install-gcp web cli api test eval eval-live mcp-ui deploy-cloud-run deploy-agent-engine tf-plan

PYTHON ?= python3
SESSION_URI ?= sqlite+aiosqlite:///./data/mplus_coach_sessions.db

# --- Local Development (zero GCP infrastructure required) ---

install:
	$(PYTHON) -m pip install -e ".[dev]"
	@test -f .env || (cp .env.example .env && echo "Created .env from .env.example — set GOOGLE_API_KEY to start.")

install-gcp:
	$(PYTHON) -m pip install -e ".[gcp,dev]"

web:
	adk web --session_service_uri=$(SESSION_URI) .

cli:
	mplus-coach

api:
	uvicorn mplus_coach.server:fastapi_app --reload --host 127.0.0.1 --port 8080

mcp-ui:
	cd mplus-coach-app && npm install && npm run build:ui

# --- Testing & Golden Evaluations ---

test:
	pytest -v

eval:
	$(PYTHON) evals/run_evals.py --mode=offline

eval-live:
	adk eval mplus_coach evals/mplus_coach.evalset.json --config_file_path=evals/test_config.json

# --- Enterprise GCP Deployment ---

deploy-cloud-run:
	adk deploy cloud_run \
		--project=$${GOOGLE_CLOUD_PROJECT:?Set GOOGLE_CLOUD_PROJECT} \
		--region=$${GOOGLE_CLOUD_LOCATION:-us-central1} \
		--service_name=mplus-coach \
		--trace_to_cloud \
		--with_ui \
		mplus_coach

deploy-agent-engine:
	adk deploy agent_engine \
		--project=$${GOOGLE_CLOUD_PROJECT:?Set GOOGLE_CLOUD_PROJECT} \
		--region=$${GOOGLE_CLOUD_LOCATION:-us-central1} \
		--display_name="Mythic+ Warcraft Logs Coach" \
		--trace_to_cloud \
		mplus_coach

tf-plan:
	cd terraform && terraform init -backend=false && terraform validate
