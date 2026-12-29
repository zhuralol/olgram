FROM python:3.12-slim-bookworm AS build

RUN apt-get update && apt-get install -y --no-install-recommends gettext build-essential
RUN pip install --no-cache-dir "poetry==2.5.3"

WORKDIR /app
ENV POETRY_VIRTUALENVS_IN_PROJECT=true

COPY pyproject.toml poetry.lock ./
RUN poetry install --no-interaction --no-ansi --only main --no-root

COPY . /app
RUN for language in zh uk en; do \
      msgfmt --use-fuzzy locales/$language/LC_MESSAGES/zhugram.po -o locales/$language/LC_MESSAGES/zhugram.mo || exit 1; \
    done


FROM python:3.12-slim-bookworm

ENV PYTHONUNBUFFERED=1 PATH="/app/.venv/bin:$PATH"

WORKDIR /app
COPY --from=build /app /app

RUN useradd --system --no-create-home zhugram
USER zhugram

EXPOSE 80

ENTRYPOINT ["./docker-entrypoint.sh"]
