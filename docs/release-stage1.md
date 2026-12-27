# Stage 1 release: Python 3.12 and aiogram 3

Olgram now runs on Python 3.12, aiogram 3, redis-py and pycryptodome. There are
no database changes.

The relay now accepts an update only if it carries the secret that Telegram got
when the webhook of the bot was registered. At every start the Olgram bot
(`olgrambot`) registers the webhooks of all bots again with their secrets.
Messages that wait at Telegram are kept.

- All webhooks move to `WEBHOOK_HOST:WEBHOOK_PORT`, also those that still use an
  older domain.
- A bot whose owner now uses it with another service is left alone.
- The secrets are made from `TOKEN_ENCRYPTION_KEY`.
- **Never start the Olgram bot with a copy of the real database** on a machine
  with internet access: it would move the webhooks of all real bots to that
  machine. If that happens, restart `olgrambot` on the real server.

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
`docker-compose.yaml`. They use `docker compose` (version 2); if the server only
has `docker-compose` (version 1), install the Compose plugin first. Add `sudo` if
your server needs it. If you start Olgram with another file (`docker compose -f ...`),
use that file in every command and in the `cp` of step 1.

Do not run `docker compose build`, `docker compose up --build`,
`docker image prune` or `docker system prune` before step 1. The old image
cannot be built again, because its Debian release was removed from the package
servers. The old Redis image (`bitnami/redis`) cannot be downloaded again either.
**The images saved in step 1 are the only way back.**

**Until you accept the release:** keep the `backup/` directory and
`docker-compose.pre-stage1.yaml`, and do not run `docker system prune -a`,
`docker image prune -a`, `git clean` or `git stash -u` (`-a`): the last two delete
or hide `docker-compose.pre-stage1.yaml`, which the rollback needs. Plain
`git stash` is safe.

**Stop at the first error.** The blocks of steps 1 to 3 and of the rollback run
in parentheses: a failed command ends the block and leaves your shell open. Paste
each block whole. Go on only if it ends with its `OK` line.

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
   `olgram2` and `olgrambot`. The new file also keeps `BOT_TOKEN` and
   `TOKEN_ENCRYPTION_KEY` away from Postgres and Redis: Redis has no `env_file`,
   and Postgres gets empty values. If `CUSTOM_CERT` is set, the
   `olgram1`, `olgram2` and `olgrambot` services need `/cert` mounted: without it
   the container cannot create the certificate and restarts in a loop.

## Release

### 1. Save the running images

**Run this once, before you update the code. Never run it again after step 3:**
the containers then run the new version, and saving them would destroy your way
back. The block refuses to run in that case, and when the saved file already
exists.

```bash
(
set -eo pipefail
stop() { echo "STOPPED: $*" >&2; exit 1; }
services="olgram1 olgram2 olgrambot redis nginx"
tar_file=backup/images-pre-stage1.tar

# Check everything before changing anything
[ ! -e "$tar_file" ] || stop "$tar_file exists: the old images are saved. Do not run step 1 again."
for s in $services; do
  c=$(docker compose ps -aq "$s")
  [ -n "$c" ] || stop "no container for $s"
  settings=$(docker inspect --format '{{range .Config.Env}}{{println .}}{{end}}' "$c")
  case "$settings" in
    *PYTHON_VERSION=3.12.*) stop "$s already runs the new version. Do not run step 1 again." ;;
  esac
done
if [ ! -e docker-compose.pre-stage1.yaml ] && grep -q bitnamilegacy docker-compose.yaml; then
  stop "docker-compose.yaml already names bitnamilegacy/redis, so it may be the new one." \
    "If you have updated the code, put the old code back and run step 1 again." \
    "If your OLD file already used this image, save it yourself and run step 1 again:" \
    "cp docker-compose.yaml docker-compose.pre-stage1.yaml"
fi

mkdir -p backup
chmod 700 backup
# Files from an earlier, interrupted attempt are kept
if [ ! -e docker-compose.pre-stage1.yaml ]; then
  cp docker-compose.yaml backup/compose.partial
  mv backup/compose.partial docker-compose.pre-stage1.yaml
fi
if [ ! -e backup/old-commit.txt ] && git rev-parse HEAD >/dev/null 2>&1; then
  git diff HEAD > backup/server-local-changes.patch
  git rev-parse HEAD > backup/old-commit.txt
fi

: > backup/image-names.txt
for s in $services; do
  c=$(docker compose ps -aq "$s")
  image=$(docker inspect --format '{{.Config.Image}}' "$c")
  project=$(docker inspect --format '{{index .Config.Labels "com.docker.compose.project"}}' "$c")
  id=$(docker inspect --format '{{.Image}}' "$c")
  echo "$s $image $project" >> backup/image-names.txt
  docker tag "$id" "olgram-backup/$s:pre-stage1"
done
cat backup/image-names.txt

docker save -o "$tar_file.partial" \
  olgram-backup/olgram1:pre-stage1 olgram-backup/olgram2:pre-stage1 \
  olgram-backup/olgrambot:pre-stage1 olgram-backup/redis:pre-stage1 \
  olgram-backup/nginx:pre-stage1

# The file must be readable and hold all five images
contents=$(tar -xOf "$tar_file.partial" manifest.json)
for s in $services; do
  case "$contents" in
    *"olgram-backup/$s:pre-stage1"*) ;;
    *) stop "the image of $s is not in the saved file" ;;
  esac
done
sum=$(sha256sum "$tar_file.partial")
echo "${sum%% *}  images-pre-stage1.tar" > "$tar_file.sha256"
mv "$tar_file.partial" "$tar_file"

ls -lh "$tar_file"
cat "$tar_file.sha256"
echo "STEP 1 OK"
)
```

If the block was interrupted or failed (lost connection, full disk), fix the
cause and run it again. That is safe as long as step 3 has not been done: an
unfinished file is named `images-pre-stage1.tar.partial` and is written anew.

Copy `images-pre-stage1.tar` and `images-pre-stage1.tar.sha256` to another
machine as well. There, in the directory with both files, run
`sha256sum -c images-pre-stage1.tar.sha256` (on macOS `shasum -a 256 -c`); it
must print `OK`. Treat the tar as a secret: the old images can contain
`release.env` and certificate keys.

### 2. Back up Postgres and the settings

**Never run it again after step 3**, for the same reason as step 1. The block
refuses to run when the dump already exists or the new version is running. Redis
is copied in step 3, when nothing writes to it.

```bash
(
set -eo pipefail
stop() { echo "STOPPED: $*" >&2; exit 1; }
dump=backup/olgram-pre-stage1.dump

[ ! -e "$dump" ] || stop "$dump exists: step 2 is done. Do not run it again."
for s in olgram1 olgram2 olgrambot; do
  c=$(docker compose ps -aq "$s")
  [ -n "$c" ] || stop "no container for $s"
  settings=$(docker inspect --format '{{range .Config.Env}}{{println .}}{{end}}' "$c")
  case "$settings" in
    *PYTHON_VERSION=3.12.*) stop "$s already runs the new version. Do not run step 2 again." ;;
  esac
done

if [ ! -e backup/release.env ]; then
  cp release.env backup/release.env.partial
  mv backup/release.env.partial backup/release.env
fi
docker compose exec -T postgres sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' \
  </dev/null > "$dump.partial"
docker compose exec -T postgres pg_restore -l < "$dump.partial" > "$dump.list"
mv "$dump.partial" "$dump"
ls -lh "$dump"
echo "STEP 2 OK"
)
```

If the block was interrupted or failed, fix the cause and run it again: the dump
gets its final name only when it is complete.

`pg_restore -l` reads only the table of contents of the dump, so it does not
prove that the data can be restored. Check 1 below is the real restore test.
`release.env` holds `TOKEN_ENCRYPTION_KEY`; without it the bot tokens in the
database cannot be read.

Do the two checks below now, if you have not done them yet. Do not go on to
step 3 before both pass.

### 3. Build and start the new version

Bring the new code (branch `main`) **into this same directory**. It has not
been pushed to any remote yet. Do not deploy into a new directory: Docker Compose
would treat it as a new project, with empty database volumes, no `release.env`
and no `cert/`. Put your local changes back. If you set them aside with
`git stash`, do not add `-u` or `-a`.

**Do not release during a mailing.** The mailing would end partway and not
resume: the rest of its recipients get nothing. Any owner of a feedback bot can
start one. While a mailing runs, this time keeps changing, so run the command
twice, some 10 seconds apart, just before the release:

```bash
docker compose exec -T postgres sh -c \
  'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Atc "SELECT max(last_mailing_at) FROM bot"' </dev/null
```

A mailing that Telegram has slowed down can pause for longer than that. If the
time is only a few minutes old, wait and look again.

**Downtime.** The bots do not answer from the moment nginx stops until it starts
again. Expect about a minute: 10 seconds for the messages in progress, 10 more to
stop the old version, 15 to 30 for the new one to start, and the time to stop
nginx and Redis, to register the webhooks (20 bots at a time, not measured) and
to copy the Redis data. The last part depends on the size of
the data and was not measured on the server. A rehearsal with little data and
stand-in applications that start in 10 seconds took 36 seconds. The build and the
download come first and do not count. Telegram keeps the messages meanwhile and
delivers them afterwards. It chooses itself when to try again, so the first ones
can come later than nginx starts.

```bash
(
set -eo pipefail
stop() { echo "STOPPED: $*" >&2; exit 1; }
wait_for_relay() {
  for _ in {1..60}; do
    if docker compose exec -T "$1" python -c \
      'import socket; socket.create_connection(("localhost", 80), 2)' </dev/null >/dev/null 2>&1
    then echo "$1 is up"; return; fi
    sleep 2
  done
  stop "$1 did not start, nginx is still stopped. See: docker compose logs $1"
}
wait_for_webhooks() {
  for _ in {1..90}; do
    line=$(docker compose logs --no-log-prefix --since "$started" olgrambot </dev/null | grep '^Webhooks:' || true)
    if [ -n "$line" ]; then echo "$line"; return; fi
    sleep 2
  done
  echo "WARNING: the webhooks are not registered yet. See: docker compose logs olgrambot" >&2
}
[ -f backup/images-pre-stage1.tar ] || stop "step 1 is not done"
[ -f backup/olgram-pre-stage1.dump ] || stop "step 2 is not done"

# The old version keeps working during this
docker compose build olgram1 olgram2 olgrambot
docker compose pull redis

# From here on Telegram keeps the messages
docker compose stop nginx
sleep 10
docker compose stop -t 10 olgram1 olgram2 olgrambot
docker compose stop redis
copy="backup/redis-data-$(date +%Y%m%d-%H%M%S)"
docker cp "$(docker compose ps -aq redis):/bitnami/redis/data" "$copy.partial"
mv "$copy.partial" "$copy"

started=$(date -u +%Y-%m-%dT%H:%M:%SZ)
docker compose up -d --no-build --no-deps redis olgram1 olgram2 olgrambot
wait_for_relay olgram1
wait_for_relay olgram2
wait_for_webhooks
docker compose start nginx
echo "STEP 3 OK"
)
```

**If the block ends without `STEP 3 OK`,** look whether nginx runs
(`docker compose ps -a nginx`). If it does not, no bot answers. Telegram keeps
messages for 24 hours at most, so do not leave it like that: fix the cause and
run the block again, or roll back.

**Look at the line `Webhooks: N updated, N not used, N failed`.** `not used` are
bots whose token was revoked or that work with another service. A `failed` bot
gets no messages: its number is in the log of `olgrambot`. Telegram keeps its
messages for 24 hours at most, so fix the cause and run
`docker compose restart olgrambot`: it registers all webhooks again. Do the same
if the block warned that the webhooks are not registered yet and the line does
not appear in the log.

Then watch the logs (Ctrl+C to leave):

```bash
docker compose logs -f olgram1 olgram2 olgrambot
```

- **nginx stops first and starts last.** While it runs, the relays accept
  messages and answer Telegram that all is well, even if they cannot pass the
  message on. Such a message is lost.
- The old version does not react to a stop request and accepts messages until it
  is killed, so the 10 seconds after the stop of nginx are its time to finish.
- `pull redis` downloads `bitnamilegacy/redis:7.4.1`, the same version from the
  new address. The data volume and its path stay the same.
- nginx is started again, not rebuilt: its changes can wait (step 5), and at the
  start it finds the new addresses of the containers.
- Startup takes 15 to 30 seconds (the start script waits 10 seconds, then runs
  the migrations). The block waits for the relays up to 2 minutes each. It does
  not check the Olgram bot: step 4 does.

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

   `Refused an update for bot N: no valid secret` that keeps coming for the same
   bot means that its webhook is not registered: restart `olgrambot`.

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

### 5. After a few days without problems

Not urgent, and each step works on its own:

- **Hide the settings from Postgres.** `docker compose up -d --no-build --no-deps postgres`
  recreates its container with the new settings. The data stays; the bots do not
  work for some seconds.
- **nginx.** Its new configuration no longer writes the addresses of webhooks to
  `logs/access.log`. Copy the lines `log_format no_path` and `access_log` into the
  server's `nginx/nginx.conf`, then run `docker compose build nginx` and
  `docker compose up -d --no-deps nginx`. If a program reads this log, tell it
  about the new format. Delete the old logs: they hold these addresses. Nothing
  limits the size of the logs, so set up a rotation.
- **Accept the release:** delete the `olgram-backup/*` images, `backup/` and its
  copy on the other machine. They hold secrets. There is no way back after that.

## Roll back

There are no database changes to undo, and no need to restore the dump. The old
version ignores the secrets of the webhooks, so they can stay. But it does not
know the authors of messages that came while the new version ran: operators
cannot reply to those through the bot. Replies to older messages work. The Redis
data stays in place too: the block only copies it.

As in step 3, do not roll back during a mailing if you can wait. The downtime is
about the same, but the new version first finishes the messages in progress,
which can take up to 2 minutes. If nginx is already stopped because step 3
failed, just run the block.

```bash
(
set -eo pipefail
stop() { echo "STOPPED: $*" >&2; exit 1; }
compose() { docker compose -f docker-compose.pre-stage1.yaml "$@"; }
wait_for_relay() {
  for _ in {1..60}; do
    if compose exec -T "$1" python -c \
      'import socket; socket.create_connection(("localhost", 80), 2)' </dev/null >/dev/null 2>&1
    then echo "$1 is up"; return; fi
    sleep 2
  done
  stop "$1 did not start, nginx is still stopped. See: docker compose logs $1"
}

# The new version keeps working during this
(cd backup && sha256sum -c images-pre-stage1.tar.sha256)
docker load -i backup/images-pre-stage1.tar
while read -r service image project; do
  docker tag "olgram-backup/$service:pre-stage1" "$image"
  if [ "$service" != redis ]; then
    # A built image is called project-service by version 2, project_service by version 1
    docker tag "olgram-backup/$service:pre-stage1" "$project-$service"
    docker tag "olgram-backup/$service:pre-stage1" "${project}_$service"
  fi
done < backup/image-names.txt

# From here on Telegram keeps the messages
compose stop nginx
sleep 10
compose stop -t 120 olgram1 olgram2 olgrambot
compose stop redis
redis=$(compose ps -aq redis)
if [ -n "$redis" ]; then
  copy="backup/redis-data-$(date +%Y%m%d-%H%M%S)"
  docker cp "$redis:/bitnami/redis/data" "$copy.partial"
  mv "$copy.partial" "$copy"
fi

compose up -d --no-build --no-deps --force-recreate redis olgram1 olgram2 olgrambot
wait_for_relay olgram1
wait_for_relay olgram2
compose start nginx
echo "ROLLBACK OK"
)
```

If the block ends without `ROLLBACK OK`, the same applies as in step 3: look
whether nginx runs, fix the cause and run the block again.

Then run the health checks of step 4; the log lines of the old version differ.
Until the code on the server is back at the commit in `backup/old-commit.txt`,
keep using `-f docker-compose.pre-stage1.yaml`, and never add `--build`.

## Check 1: upgrade on a copy of real data

**Result: NOT DONE**

This runs the new image against a copy of the database. It never starts the
application, and its network has no internet access. Run it on the server or on
another machine with Docker, in a **separate copy** of the new code so that the
running deployment is not touched.

In that separate copy, create the directory and copy the dump of step 2 into it
under a new name:

```bash
mkdir -p backup && chmod 700 backup
cp /path/to/the/live/directory/backup/olgram-pre-stage1.dump backup/copytest.dump
```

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

Then:

```bash
docker build -t olgram:aiogram3 .
docker network create --internal copytest
docker run -d --name copytest-postgres --network copytest --env-file backup/copytest.env postgres:13.4
docker run -d --name copytest-redis --network copytest redis:7.4
sleep 15
docker exec -i copytest-postgres pg_restore --no-owner -U copytest -d copytest < backup/copytest.dump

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
rm backup/copytest.env backup/copytest.dump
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
| A restart of `olgrambot` prints `Webhooks: 1 updated`, and messages still arrive | |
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
- An operator can reply only to messages in the chat that the bot uses now. After
  a change of the operator chat, replies in the old one no longer work, and sent
  replies can no longer be edited there.
- `/security_policy` says how long data is kept.
- If several chats in the "Чат" menu have the same name, it shows their numbers.
  The menu lists the chosen chat and the 49 newest others.
- `/addbot` and `/mybots` do not work for anonymous group administrators: Telegram
  gives all of them the same number, so they shared one list of bots.
- `/delpromo` works again.
- "Выйти из всех чатов" ("Leave all chats") no longer affects other bots that use
  the same groups.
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

  The Olgram bot skips it too:

  ```
  ERROR    Skipped update <number> of Olgram: union_tag_invalid at ('message', 'forward_origin')
  ```

  Only an aiogram update makes such messages work. The end of the line differs by
  case.
- **A completely new kind of message**: the relay does not forward it and logs
  nothing.
- **A completely new kind of update**: it is ignored, with a
  `RuntimeWarning: Detected unknown update type` in the log.
