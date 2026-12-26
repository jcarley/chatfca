# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Use uv for everything

Add packages with `uv add`, never `pip install`, and don't edit the dependencies in `pyproject.toml` or `uv.lock` by hand. Run every Django command through `uv run`; don't activate `.venv` or call `python` directly.

```sh
uv sync                                  # install dependencies
uv add <package>                         # add a dependency (--dev for dev-only)
uv run python manage.py runserver
uv run python manage.py startapp <name>
uv run python manage.py makemigrations
uv run python manage.py migrate
uv run python manage.py check

uv run pytest                            # all tests
uv run pytest ingestion/tests.py::<test_name>   # one test
```

No linter or formatter is configured.

## Tests

- Write pytest functions, not Django `TestCase` classes. Tests that use the database need the `db` service running.
- `ingestion/conftest.py` sends every `FileField` to a temporary folder (via `pytest-django-filefield`) and defines model factories (via `pytest-django-factories`). That storage fixture only covers `ingestion/`; move it to a root `conftest.py` when another app stores files.

## Database

```sh
make up                                  # start Postgres 19 on 127.0.0.1:5432 and Qdrant on 127.0.0.1:6333 (also: start, stop, status)
make down                                # DELETES the Postgres and Qdrant volumes; use `make stop` to keep data
docker compose exec db sh -c 'psql -U "$POSTGRES_USER" "$POSTGRES_DB"'
```

- Compose needs a `.env` file (gitignored) with `POSTGRES_DB`, `POSTGRES_USER` and `POSTGRES_PASSWORD`. They only apply when the data volume is first created; later edits don't change an existing database.
- `config/settings.py` loads the same `.env`, which must also define `SECRET_KEY` (single-quote it, since it can contain `$` or `#`), and connects to this database, so the `db` service must be running for migrations and any test that uses the database.

- `make superuser` creates the admin user from `DJANGO_SUPERUSER_USERNAME` and `DJANGO_SUPERUSER_PASSWORD` in `.env`. It only creates: later edits to `.env` don't change an existing user (use `manage.py changepassword`). Run it again after `make down` and `make migrate`.
- Give every model a UUIDv7 primary key: `id = models.UUIDField(primary_key=True, default=uuid.uuid7, editable=False)`.
- Uploaded documents are saved to `ingestion/uploads/` (`MEDIA_ROOT`, gitignored) and recorded in `ingestion.Document`. `make down` deletes the rows but not the files, so empty that folder too, or re-uploading leaves second copies there.

## Vector store

Use Qdrant to store and search the extracted text, not Elasticsearch: self-managed Elasticsearch requires an Enterprise license for built-in hybrid search (RRF), and Qdrant includes it for free.

- Postgres is the source of truth for documents and their metadata. Treat Qdrant as an index that can be rebuilt from it.
- Search needs both keyword (BM25) and semantic matching, because users ask for exact citations such as "§ 614.4245" or "BL-064".
- The local service has no API key and is only reachable from this machine. Set an API key and TLS before exposing it anywhere else.
- The image is pinned in `compose.yaml`. Don't switch it to `latest`.

## Frontend

- Pages are Django templates that extend `templates/base.html`, which loads Bootstrap from the jsDelivr CDN. Style with Bootstrap classes; don't add Tailwind, React or a CSS build step.
- When upgrading Bootstrap, update the version and the `integrity` hash in both the CSS and JS tags, or browsers will block the files.
- The upload page loads axios from jsDelivr. Update its version and `integrity` hash together too.

## Structure

- `config/` is the Django project package (settings, root URLs, WSGI/ASGI), not an app. Feature code goes in separate apps at the repository root, next to `manage.py`.
- `ingestion/` is the app for getting documents in. Its upload page is at `/ingestion/upload/`.
- `.python-version` pins the standard (GIL) build of Python 3.15 because `psycopg[binary]` has no free-threaded wheels.
