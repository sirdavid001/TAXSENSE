PYTHON ?= python3
RUN_WITH_ENV = if [ -f .env ]; then set -a; . ./.env; set +a; fi;

.PHONY: install-dev build-package check-package release-validate release-bundle release-internal verify-release docker-preflight wait-infra infra-up infra-down db-upgrade api worker test smoke-runtime explain-review-issues acceptance-reset live-acceptance backup-local restore-local prune-backups deploy-up deploy-down

install-dev:
	$(PYTHON) -m pip install --user -e '.[dev]'

build-package:
	$(PYTHON) -m build --sdist --wheel

check-package:
	$(PYTHON) -m twine check dist/*

release-validate:
	$(PYTHON) -m pytest -q
	$(MAKE) build-package
	$(MAKE) check-package

release-bundle:
	$(PYTHON) scripts/release_bundle.py --acceptance-bundle "$(ACCEPTANCE_BUNDLE)"

release-internal:
	$(MAKE) release-validate
	$(MAKE) release-bundle ACCEPTANCE_BUNDLE="$(ACCEPTANCE_BUNDLE)"

verify-release:
	$(PYTHON) scripts/verify_release_bundle.py --release-dir "$(RELEASE_DIR)"

docker-preflight:
	@command -v docker >/dev/null 2>&1 || { echo "docker is required but was not found on PATH"; exit 1; }
	@docker compose version >/dev/null 2>&1 || { echo "docker compose is required but unavailable"; exit 1; }

wait-infra:
	@set -eu; \
	for service in postgres redis; do \
		container_id="$$(docker compose ps -q $$service)"; \
		if [ -z "$$container_id" ]; then \
			echo "$$service container was not created"; \
			exit 1; \
		fi; \
		attempts=60; \
		while [ $$attempts -gt 0 ]; do \
			status="$$(docker inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' $$container_id 2>/dev/null || true)"; \
			if [ "$$status" = "healthy" ]; then \
				break; \
			fi; \
			sleep 1; \
			attempts=$$((attempts - 1)); \
		done; \
		if [ $$attempts -eq 0 ]; then \
			echo "$$service did not become healthy"; \
			exit 1; \
		fi; \
	done

infra-up: docker-preflight
	docker compose up -d postgres redis minio minio-setup
	$(MAKE) wait-infra

infra-down: docker-preflight
	docker compose down -v

db-upgrade:
	@$(RUN_WITH_ENV) $(PYTHON) -m alembic upgrade head

api:
	@$(RUN_WITH_ENV) $(PYTHON) -m taxsense_nigeria.api

worker:
	@$(RUN_WITH_ENV) $(PYTHON) -m taxsense_nigeria.workers

test:
	$(PYTHON) -m pytest -q

smoke-runtime:
	@$(RUN_WITH_ENV) $(PYTHON) scripts/smoke_runtime.py

explain-review-issues:
	@$(RUN_WITH_ENV) $(PYTHON) scripts/explain_review_issues.py

acceptance-reset: docker-preflight
	$(MAKE) infra-down
	$(MAKE) infra-up
	$(MAKE) db-upgrade

live-acceptance:
	@$(RUN_WITH_ENV) $(PYTHON) scripts/live_acceptance.py

backup-local: docker-preflight
	@$(RUN_WITH_ENV) $(PYTHON) scripts/local_backup.py

restore-local: docker-preflight
	@test -n "$(BACKUP_DIR)" || { echo "BACKUP_DIR is required"; exit 1; }
	@$(RUN_WITH_ENV) $(PYTHON) scripts/local_restore.py --backup-dir "$(BACKUP_DIR)" --force

prune-backups:
	@$(PYTHON) scripts/prune_backups.py --keep "$(KEEP)"

deploy-up:
	docker compose -f deploy/docker-compose.production.yml --env-file deploy/env.production up -d --build

deploy-down:
	docker compose -f deploy/docker-compose.production.yml --env-file deploy/env.production down -v
