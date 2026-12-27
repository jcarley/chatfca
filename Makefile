.DEFAULT_GOAL := help
.PHONY: help up down start stop status migrate run worker test superuser

help: ## show this help
	@awk -F ':.*## ' '/^[a-zA-Z0-9_-]+:.*## / {printf "%-10s %s\n", $$1, $$2}' $(MAKEFILE_LIST)

up: ## create and start the services
	@docker compose up -d

down: ## remove containers, locally built images and volumes (DELETES ALL DATA)
	@docker compose down --rmi local --volumes

start: ## start stopped services
	@docker compose start

stop: ## stop the services without removing them
	@docker compose stop

status: ## show all services, including stopped ones
	@docker compose ps -a

migrate: ## apply database migrations
	@uv run python manage.py migrate

run: ## start the dev server on http://127.0.0.1:8000
	@uv run python manage.py runserver

worker: ## process uploaded documents (run it once before the first upload)
	@uv run python -m ingestion.flows

test: ## run all tests for the project
	@uv run pytest

superuser: ## create the admin user from DJANGO_SUPERUSER_* in .env
	@uv run python manage.py createsuperuser --noinput --email ""
