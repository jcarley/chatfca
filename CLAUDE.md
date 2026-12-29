# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Git

- Before changing any files, create a feature branch from `main` named `feature/<short-description>`. If already on a feature branch for the same work, stay on it.
- Don't commit. Leave finished changes uncommitted in the working tree; the user reviews and commits them.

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
- `ingestion/conftest.py` sends every `FileField` to a temporary folder (via `pytest-django-filefield`) and defines model factories (via `pytest-django-factories`). It also records queued jobs instead of sending them to Prefect. That storage fixture only covers `ingestion/`; move it to a root `conftest.py` when another app stores files.

## Database

```sh
make up                                  # start Postgres 19 (127.0.0.1:5432), Qdrant (:6333) and Prefect (:4200) (also: start, stop, status)
make down                                # DELETES the Postgres (including Prefect's queue and history) and Qdrant volumes; use `make stop` to keep data
docker compose exec db sh -c 'psql -U "$POSTGRES_USER" "$POSTGRES_DB"'
```

- Compose needs a `.env` file (gitignored) with `POSTGRES_DB`, `POSTGRES_USER` and `POSTGRES_PASSWORD`. They only apply when the data volume is first created; later edits don't change an existing database.
- `config/settings.py` loads the same `.env`, which must also define `SECRET_KEY` (single-quote it, since it can contain `$` or `#`), and connects to this database, so the `db` service must be running for migrations and any test that uses the database.

- `make superuser` creates the admin user from `DJANGO_SUPERUSER_EMAIL` and `DJANGO_SUPERUSER_PASSWORD` in `.env`. It only creates: later edits to `.env` don't change an existing user (use `manage.py changepassword <email>`). Run it again after `make down` and `make migrate`.
- Give every model a UUIDv7 primary key: `id = models.UUIDField(primary_key=True, default=uuid.uuid7, editable=False)`.
- Uploaded documents are saved to `uploads/` (`MEDIA_ROOT`, gitignored) and recorded in `ingestion.Document`. `make down` deletes the rows but not the files, so empty that folder too, or re-uploading leaves second copies there.

## Accounts and access

- Users are `accounts.User` and sign in with their email, which is stored in lowercase. There is no `username`. Refer to the model as `settings.AUTH_USER_MODEL` in models and `get_user_model()` elsewhere.
- Super admins add users and reset forgotten passwords in Django Admin. There is no self-registration or password reset by email.
- Five failed sign-ins block an email address for up to 15 minutes (failures from each browser and IP address expire separately), on the sign-in page and in Django Admin (django-axes, `AXES_*` in settings). To unblock one sooner, delete its rows under Axes > Access attempts in Django Admin, or run `uv run python manage.py axes_reset_username <email>` with the email in lowercase. Resetting the password doesn't unblock it.
- Any new way to sign in with a password must use `OneAtATimeMixin` from `accounts/forms.py`, as both sign-in forms do. Without it, guesses sent at the same moment get past the limit.
- Don't add `ip_address` to `AXES_LOCKOUT_PARAMETERS` until axes is set up to read the visitor's real IP address. Behind a reverse proxy everyone shares the proxy's address, so one person's failures would block everybody.
- `LoginRequiredMiddleware` makes every view private. Mark a public one with `@login_not_required`.
- Every active account can chat. Deactivate an account to remove its access; deleting it also deletes its chats.
- The documents page needs the `ingestion.manage_documents` permission. Grant it by adding the user to the "Document managers" group, which a migration creates. The Documents section in Django Admin uses Django's own staff permissions instead.
- Get chats through `request.user.chats`, never `Chat.objects`, so nobody can open someone else's.
- When a session has ended, `fetch` and axios follow the redirect to the sign-in page and see a 200. Check the final URL, as `checkSignedIn()` does on the chat and documents pages.

## Document processing

Each upload queues its own Prefect flow run, which extracts the text in the worker, saves it in `Document.content`, splits it, embeds the chunks with Ollama and stores them in Qdrant.

```sh
make worker                              # process queued documents; runs show at http://127.0.0.1:4200
```

- Run `make worker` once before the first upload (and after `make down`): it registers the `process-document/default` deployment that uploads are sent to and creates the Qdrant collection.
- `Document.status` and `Document.error` hold the result. Change them with `set_status()`, not `QuerySet.update()`, which skips `updated_at`.
- In `Document.content`, `\f` separates the pages of a PDF, so page numbers can be recovered from it. Other formats have no pages: don't split their text on `\f`.
- If Prefect can't be reached, the upload still succeeds and the document stays pending. Requeue it, or one that failed or got stuck in processing, with "Process again" in the admin.
- `ingestion/flows.py` runs `django.setup()` and is only for the worker and tests. Queue work from Django through `ingestion/jobs.py`.
- Prefect keeps its data in a separate `prefect` database on the same Postgres server. It has no login, so keep it bound to loopback.
- When upgrading Prefect, update the package and the image tag in `compose.yaml` together.
- Read PDFs with `pdf_oxide`, not PyMuPDF, which isn't thread-safe and is AGPL-licensed. Use `extract_text`; `extract_text_auto` can hang on long documents.

## Vector store

Use Qdrant to store and search the extracted text, not Elasticsearch: self-managed Elasticsearch requires an Enterprise license for built-in hybrid search (RRF), and Qdrant includes it for free.

- Postgres is the source of truth for documents and their metadata. Treat Qdrant as an index that can be rebuilt from it.
- Search needs both keyword (BM25) and semantic matching, because users ask for exact citations such as "§ 614.4245" or "BL-064".
- The local service has no API key and is only reachable from this machine. Set an API key and TLS before exposing it anywhere else.
- The image is pinned in `compose.yaml`. Don't switch it to `latest`.

- Chunks are in the `document_chunks` collection, defined in `ingestion/vectors.py`. The text index on `text` provides BM25 (`models.TextQuery` with `using="text"`).
- Embeddings come from `EMBEDDED_MODEL` in `.env` (default `qwen3-embedding:8b`) on the Ollama server at `OLLAMA_URL` in `.env` (default `http://127.0.0.1:11434`). Ollama has no login, so don't open its port widely.
- After changing the embedding model, set `VECTOR_SIZE` in `.env` to its vector length, delete the collection, restart the worker and process every document again. Vectors from different models can't be compared.
- Search with `embed_question()` and `search_chunks()`. `embed_question()` adds the `Instruct: <task>\nQuery:` prefix that Qwen3 expects; stored chunks get no prefix.
- The in-memory Qdrant used in tests can't run BM25 queries, so check changes to `search_chunks()` against the real one.
- Don't add `langchain-qdrant`: it holds `qdrant-client` below 1.16, which can't create the BM25 index.

## Chat

- Answers come from `CHAT_MODEL` in `.env` (default `qwen3.8:27b`) on the same Ollama server. Run `ollama pull <model>` there before switching to another one.
- `chat/services.py` finds the sources, builds the prompt and streams the answer as one JSON object per line: `start`, `sources`, `text`, then `done` or `error`. The page reads it with `fetch`, because axios can't stream in the browser.
- When the browser disconnects, the server closes the `stream_answer()` generator, and its `finally` saves the partial answer with `complete=False`. Keep the generator synchronous while the app runs on WSGI.
- `num_ctx` is set explicitly because Ollama silently cuts prompts that don't fit. Raise it if you send more sources or history.
- `Message.sources` holds copies of every passage given to the model, cited or not. Text from a deleted document stays in every chat whose search found it.
- Answers are untrusted HTML: always pass them through DOMPurify with the allowlist in `chat/index.html`.

## Frontend

- Pages are Django templates that extend `templates/base.html`, which loads Bootstrap from the jsDelivr CDN. Style with Bootstrap classes; don't add Tailwind, React or a CSS build step.
- `<main>` is a centered container by default. A page that needs another layout overrides the `main_class` block, as the chat page does.
- When upgrading Bootstrap, update the version and the `integrity` hash in both the CSS and JS tags, or browsers will block the files.
- The documents page loads axios from jsDelivr, and the chat page loads marked and DOMPurify. Update their versions and `integrity` hashes together too.

## Structure

- `config/` is the Django project package (settings, root URLs, WSGI/ASGI), not an app. Feature code goes in separate apps at the repository root, next to `manage.py`.
- `home/` is the app for public pages, starting with the home page at `/`. Only this app's pages and the sign-in page are public.
- `chat/` is the app for the chat page at `/chat/`. Each chat is private to the user who started it.
- `accounts/` is the app for the user model, sign-in and password changes, at `/accounts/`.
- `ingestion/` is the app for getting documents in. Its page at `/ingestion/documents/` lists, uploads and deletes documents.
- `.python-version` pins the standard (GIL) build of Python 3.15 because `psycopg[binary]` has no free-threaded wheels.
