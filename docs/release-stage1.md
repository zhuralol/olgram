# Stage 1 release: Python 3.12 and aiogram 3

Olgram now runs on Python 3.12, aiogram 3, redis-py and pycryptodome. There are
no database changes.

## Status: not ready to release

Two checks have **not been done**. Both must pass before the release:

- [ ] Upgrade test on a copy of real data (below)
- [ ] Live check with a separate test bot (below)

What was checked, on a developer machine with fake values and empty databases:
the image builds, the database migrations run, the relay server starts, answers
404 to an unknown webhook and stops cleanly. The Olgram bot itself
(`--noserver`) was not started from the image.

## Before you start

All commands run in `bash` on the server, in the directory that holds
`docker-compose.yaml`. They use `docker compose` (version 2). Add `sudo` if your
server needs it. If you start Olgram with another file (`docker compose -f ...`),
use that file in every command and in the `cp` of step 1.

Do not run `docker compose build`, `docker compose up --build`,
`docker image prune` or `docker system prune` before step 1. The old image
cannot be built again, because its Debian release was removed from the package
servers. The old Redis image (`bitnami/redis`) cannot be downloaded again either.
**The images saved in step 1 are the only way back.**

Check these, still on the old version:

1. **`REDIS_PATH`** must start with `redis://`, `rediss://` or `unix://`, for
   example `redis://redis`. Without one of these the new version does not start.

   ```bash
   docker compose exec -T olgrambot printenv REDIS_PATH </dev/null
   ```

2. **Settings files.** The new image no longer contains `.env`, `release.env` or
   the `cert` directory. Settings must come from `env_file` in
   `docker-compose.yaml`, certificates from a mounted volume. See what the old
   image holds:

   ```bash
   docker compose exec -T olgrambot ls -a /app /app/cert </dev/null
   ```

   If there is a `.env` there, make sure every variable in it is also in
   `release.env`.

3. **Local changes on the server.** `nginx/nginx.conf` in the repository holds
   placeholder domains, so the server's copy is probably edited.

   ```bash
   git status
   git diff
   ```

   Keep these changes when you update the code. If the server has its own compose
   file, give it the two changes of the new one: the image
   `bitnamilegacy/redis:7.4.1` and `stop_grace_period: 120s` on `olgram1`,
   `olgram2` and `olgrambot`. If `CUSTOM_CERT` is set, the
   `olgram1`, `olgram2` and `olgrambot` services need `/cert` mounted: without it
   the container cannot create the certificate and restarts in a loop.

## Release

### 1. Save the running images

Do this before you update the code.

```bash
docker compose images          # shows the image of every container
mkdir -p backup && chmod 700 backup
cp docker-compose.yaml docker-compose.pre-stage1.yaml
git rev-parse HEAD > backup/old-commit.txt
git diff > backup/server-local-changes.patch

: > backup/image-names.txt
for s in olgram1 olgram2 olgrambot redis nginx; do
  c=$(docker compose ps -aq "$s")
  echo "$s $(docker inspect --format '{{.Config.Image}}' "$c")" >> backup/image-names.txt
  docker tag "$(docker inspect --format '{{.Image}}' "$c")" "olgram-backup/$s:pre-stage1"
done
cat backup/image-names.txt     # five lines, each with a service and an image name

docker save -o backup/images-pre-stage1.tar \
  olgram-backup/olgram1:pre-stage1 olgram-backup/olgram2:pre-stage1 \
  olgram-backup/olgrambot:pre-stage1 olgram-backup/redis:pre-stage1 \
  olgram-backup/nginx:pre-stage1
ls -lh backup/images-pre-stage1.tar
```

Copy `backup/images-pre-stage1.tar` to another machine as well. Treat it as a
secret: the old images can contain `release.env` and certificate keys.

### 2. Back up Postgres, Redis and the settings

```bash
docker compose exec -T postgres sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' \
  </dev/null > backup/olgram-pre-stage1.dump
docker compose exec -T postgres pg_restore -l < backup/olgram-pre-stage1.dump | head
docker compose cp redis:/bitnami/redis/data backup/redis-data
cp release.env backup/release.env
```

The second command must print a table of contents. `release.env` holds
`TOKEN_ENCRYPTION_KEY`; without it the bot tokens in the database cannot be read.

Do the two checks below now, if you have not done them yet.

### 3. Build and start the new version

Bring the new code (branch `aiogram3`) to the server the way you normally
deploy. It has not been pushed to any remote yet. Put your local changes back.
Then:

```bash
docker compose build olgram1 olgram2 olgrambot
docker compose pull redis
docker compose up -d --no-deps redis olgram1 olgram2 olgrambot
docker compose restart nginx
docker compose logs -f olgram1 olgram2 olgrambot
```

- Build before `up`: the old version keeps running during the build.
- `pull redis` downloads `bitnamilegacy/redis:7.4.1`, the same version from the
  new address. The data volume and its path stay the same.
- `restart nginx` is needed: nginx remembers the addresses of the old
  containers. Do not rebuild nginx, nothing in it changed.
- Startup takes 15 to 30 seconds (the start script waits 10 seconds, then runs
  the migrations).

A container stopped or recreated during those first seconds does not react and
is killed only after 2 minutes (`stop_grace_period`). Wait for it.

### 4. Check health

1. All containers are `Up`, none `Restarting`. Look again after a few minutes.

   ```bash
   docker compose ps
   ```

2. The logs show `Run olgram server` (`olgram1`, `olgram2`) and
   `Run olgram polling` (`olgrambot`), and no errors. A warning
   `ujson module not found, using json` is harmless.

   ```bash
   docker compose logs --since 15m olgram1 olgram2 olgrambot | grep -E "ERROR|CRITICAL|WARNING|Traceback"
   ```

3. The relay answers through nginx. Use your `WEBHOOK_HOST` and `WEBHOOK_PORT`.
   The answer must be `404`. It must be a POST: a GET gives 405.

   ```bash
   curl -ks -o /dev/null -w '%{http_code}\n' -X POST https://WEBHOOK_HOST:WEBHOOK_PORT/health
   ```

   `502` means nginx cannot reach the application: check `docker compose ps`,
   then restart nginx again.

4. Write to one of your own feedback bots, reply as the operator, and open
   `/mybots` in the Olgram bot.

5. Watch the logs and `logs/errors.log` (nginx) for the first day.

## Roll back

There are no database changes to undo, and no need to restore the dump.

```bash
docker load -i backup/images-pre-stage1.tar
while read -r service image; do
  docker tag "olgram-backup/$service:pre-stage1" "$image"
done < backup/image-names.txt
docker compose -f docker-compose.pre-stage1.yaml up -d --no-build --no-deps --force-recreate \
  redis olgram1 olgram2 olgrambot
docker compose -f docker-compose.pre-stage1.yaml restart nginx
```

Then run the health checks of step 4; the log lines of the old version differ.
Until the code on the server is back at the commit in `backup/old-commit.txt`,
keep using `-f docker-compose.pre-stage1.yaml`, and never add `--build`.

## Check 1: upgrade on a copy of real data

**Result: NOT DONE**

This runs the new image against a copy of the database. It never starts the
application, and its network has no internet access. Run it on the server or on
another machine with Docker, in a **separate copy** of the new code so that the
running deployment is not touched.

Create `backup/copytest.env`. The key must be the real one:

```
BOT_TOKEN=1:fake
POSTGRES_USER=copytest
POSTGRES_PASSWORD=copytest
POSTGRES_DB=copytest
POSTGRES_HOST=copytest-postgres
TOKEN_ENCRYPTION_KEY=<the real key from release.env>
WEBHOOK_HOST=example.invalid
WEBHOOK_PORT=8443
REDIS_PATH=redis://copytest-redis
```

Then, with the dump from step 2 in `backup/`:

```bash
docker build -t olgram:aiogram3 .
docker network create --internal copytest
docker run -d --name copytest-postgres --network copytest --env-file backup/copytest.env postgres:13.4
docker run -d --name copytest-redis --network copytest redis:7.4
sleep 15
docker exec -i copytest-postgres pg_restore --no-owner -U copytest -d copytest < backup/olgram-pre-stage1.dump

run() { docker run --rm -i --network copytest --env-file backup/copytest.env --entrypoint "$1" olgram:aiogram3 "${@:2}"; }
run aerich upgrade </dev/null
run python migrate.py </dev/null
run python - <<'EOF'
import asyncio
import re
from tortoise import Tortoise
from olgram.settings import TORTOISE_ORM
from olgram.models.models import Bot


async def main():
    await Tortoise.init(config=TORTOISE_ORM)
    bots = await Bot.all()
    valid = 0
    for bot in bots:
        try:
            valid += bool(re.fullmatch(r"\d+:[A-Za-z0-9_-]{35}", bot.decrypted_token()))
        except ValueError:
            pass
    print(f"valid tokens: {valid} of {len(bots)}")
    await Tortoise.close_connections()

asyncio.run(main())
EOF
```

Expected: `aerich upgrade` prints `No upgrade items found`, `migrate.py` ends
without errors, and all tokens are valid. The script prints no token. Do not
print one yourself.

Remove the copy afterwards, it holds real data:

```bash
docker rm -f -v copytest-postgres copytest-redis
docker network rm copytest
rm backup/copytest.env
```

| Field | Result |
|---|---|
| Date and who ran it | |
| `aerich upgrade` output | |
| `migrate.py` finished without errors | |
| Valid tokens (N of M) | |

## Check 2: live check with a separate test bot

**Result: NOT DONE**

Run the new version with its own Olgram bot token from @BotFather, its own
database and a public HTTPS address. Never use the production `BOT_TOKEN`.

| Check | Result |
|---|---|
| Olgram starts, `/start` answers | |
| `/addbot` with a real token of a test feedback bot | |
| Text in a private chat, both directions | |
| Photo, both directions | |
| Album, both directions | |
| Text, photo and album with a group as the operator chat | |
| Reply threads | |
| `/ban` and `/unban` | |
| `/tag` | |
| Edited message | |
| Mailing with a photo | |
| Mailing with a location | |
| Inline template | |
| A second language (texts and user info line) | |
| `docker compose stop` ends without errors | |

Date and who ran it:

## What users may notice

- Spoilers, quotes and custom emoji are now kept in saved texts (start and
  second texts) and in mailings. Dates are kept too. Before, this formatting was
  dropped.
- The language shown in the user info line (`lang: ...`) can differ for some
  regions. A language that the new version does not know shows as
  `lang: xx_unknown`; before, it was left out.
- The Olgram bot (the constructor) answers inside the topic where you wrote, for
  example to `/chatid`. Menus still go to General. Feedback bots behave as
  before.
- Mailing a location now works.
- If the server or the Olgram bot cannot start, the process now exits with an
  error and Docker restarts it. Look for `Restarting` in `docker compose ps`.
- Stopping the application can take up to 2 minutes while messages in progress
  are finished.

## New kinds of Telegram messages

Telegram adds features from time to time. What happens depends on the change,
until aiogram is updated:

- **A new value of something aiogram already reads** (for example a new source
  of a forwarded message): the relay drops the message and logs

  ```
  ERROR    Dropped an invalid update for bot <number>: union_tag_invalid at ('message', 'forward_origin')
  ```

  The Olgram bot **stops receiving updates**: it asks for the same update again
  and again, and the log repeats

  ```
  ERROR    Failed to fetch updates - ClientDecodeError: ClientDecodeError, 1 errors, first: union_tag_invalid at ('result', 0, 'message', 'forward_origin')
  ```

  Only an aiogram update fixes this. The end of the line differs by case.
- **A completely new kind of message**: the relay does not forward it and logs
  nothing.
- **A completely new kind of update**: it is ignored, with a
  `RuntimeWarning: Detected unknown update type` in the log.

## Known bug, not fixed

**"Выйти из всех чатов" ("Leave all chats")** in a bot's chat menu also deletes
**other bots** that have the same group selected. Do not use it on a group that
more than one bot uses.
