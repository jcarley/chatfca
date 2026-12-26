.DEFAULT_GOAL := help
.PHONY: help up down start stop status

help: ## show this help
	@awk -F ':.*## ' '/^[a-zA-Z0-9_-]+:.*## / {printf "%-10s %s\n", $$1, $$2}' $(MAKEFILE_LIST)

up: ## create and start the services
	docker compose up -d

down: ## remove containers, locally built images and volumes (DELETES ALL DATA)
	docker compose down --rmi local --volumes

start: ## start stopped services
	docker compose start

stop: ## stop the services without removing them
	docker compose stop

status: ## show all services, including stopped ones
	docker compose ps -a
