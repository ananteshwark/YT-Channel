PY ?= python3
VENV ?= .venv
BIN := $(VENV)/bin

.PHONY: pull-models searxng help setup setup-docker settings settings-link settings-docker settings-link-docker restart run-daily up down logs test lint dry-run preview status

help:
	@echo "make setup        local venv, deps, .env from template, DB, config + key checks"
	@echo "make setup-docker build images, pull the local model, run the checks in a container"
	@echo "make settings     settings page for every setting and key (prints the access link)"
	@echo "make restart      apply saved settings to the running services"
	@echo "make pull-models  download the local models chosen in config.yaml"
	@echo "make searxng      start the free self-hosted search engine for source discovery"
	@echo "make run-daily    trend research now; today's ideas card goes to Telegram"
	@echo "make up / down    start / stop worker, scheduler, bot and local model (docker compose)"
	@echo "make dry-run      every stage with fixtures: no paid calls, nothing sent"
	@echo "make preview      open the newest preview.mp4"
	@echo "make test         unit tests"

setup:
	$(PY) -m venv $(VENV)
	$(BIN)/pip install -q -r requirements-dev.txt
	-$(BIN)/pip install -q -r requirements-gpu.txt || echo "GPU extras skipped (install CUDA wheels on the 3090 box)"
	@test -f .env || (cp .env.example .env && echo "Created .env: fill in your keys, then re-run make setup")
	@test -f assets/music/manifest.yaml || cp assets/music/manifest.example.yaml assets/music/manifest.yaml
	mkdir -p data output inbox
	$(BIN)/python -m pipeline setup

setup-docker:
	@test -f .env || (cp .env.example .env && echo "Created .env: fill in your keys first" && exit 1)
	mkdir -p data output inbox
	docker compose build
	docker compose up -d ollama
	$(MAKE) pull-models
	docker compose run --rm pipeline python -m pipeline setup

settings:
	@test -f .env || cp .env.example .env
	$(BIN)/python -m pipeline settings-ui

settings-link:
	@$(BIN)/python -m pipeline settings-link

settings-docker:
	@test -f .env || cp .env.example .env
	mkdir -p data
	docker compose up -d settings
	@sleep 2; docker compose exec settings python -m pipeline settings-link

settings-link-docker:
	@docker compose exec settings python -m pipeline settings-link

restart:
	docker compose up -d --force-recreate pipeline bot

# Pull the local models named in config.yaml (llm.local.model and llm.local.heavy_model).
pull-models:
	@for m in $$(docker compose run --rm --no-deps -T pipeline python -c "from pipeline import settings; c=settings.read()['llm']['local']; print(c['model'], c['heavy_model'])"); do \
		echo "pulling $$m"; docker compose exec ollama ollama pull $$m; done

searxng:
	@grep -q '^SEARXNG_SECRET=.\+' .env || { grep -q '^SEARXNG_SECRET=' .env \
		&& sed -i "s/^SEARXNG_SECRET=.*/SEARXNG_SECRET=$$(openssl rand -hex 32)/" .env \
		|| echo "SEARXNG_SECRET=$$(openssl rand -hex 32)" >> .env; }
	docker compose --profile searxng up -d searxng
	@echo "Now set SEARXNG_URL=http://searxng:8080 on the settings page and add searxng to Source discovery."

run-daily:
	$(BIN)/python -m pipeline run-daily

up:
	docker compose up -d pipeline bot ollama

down:
	docker compose down

logs:
	docker compose logs -f --tail=200 pipeline bot

status:
	$(BIN)/python -m pipeline status

dry-run:
	EMBEDDINGS_BACKEND=hashing $(BIN)/python -m pipeline.stages.trends --dry-run
	EMBEDDINGS_BACKEND=hashing $(BIN)/python -m pipeline.stages.approval --dry-run
	EMBEDDINGS_BACKEND=hashing $(BIN)/python -m pipeline.stages.script --dry-run
	$(BIN)/python -m pipeline.stages.voice --dry-run
	$(BIN)/python -m pipeline.stages.edit --dry-run

preview:
	@f=$$(ls -t output/*/en/preview.mp4 2>/dev/null | head -1); \
	if [ -z "$$f" ]; then echo "no preview yet"; else echo "$$f"; xdg-open "$$f" 2>/dev/null || true; fi

test:
	$(BIN)/python -m pytest

lint:
	$(BIN)/ruff check pipeline tests
