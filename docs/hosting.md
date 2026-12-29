# Hosting your own Zhugram

## What you need

- A Linux server with Docker and the Compose plugin (`docker compose version`
  prints 2.24 or newer), about 2 GB of memory and 10 GB of disk.
- A domain name whose A record points to the server. If the domain also has an
  AAAA record, it must point to the same server.
- Ports 80 and 443 open to the internet and not used by another program.
- A new bot from [@BotFather](https://t.me/BotFather). It becomes your Zhugram, the
  bot in which people add their feedback bots.

## Install

In the directory with the code:

```bash
cp example.env .env
chmod 600 .env
nano .env
docker compose up -d --build
```

`example.env` explains every setting. Set `ADMIN_ID` unless strangers may add
their bots too. You do not know your id yet? Start without it, send `/chatid` to
your Zhugram bot, put the number into `.env` and run `docker compose up -d`.

Keep a copy of `.env` in another place. Without `TOKEN_ENCRYPTION_KEY` the tokens
of the bots cannot be read.

## Behind a Cloudflare Tunnel

If `cloudflared` runs on the server, no port has to be open, and Cloudflare takes
care of the certificate. Before the start add to `.env`:

```bash
COMPOSE_FILE=docker-compose.yaml:docker-compose.tunnel.yaml
```

Then add a public hostname to the tunnel (Cloudflare dashboard → Zero Trust →
Networks → Tunnels): the name from `WEBHOOK_HOST`, service `HTTP`, URL
`localhost:8090`. `TUNNEL_PORT` in `.env` sets another port. Do not put Cloudflare
Access in front of this name: Telegram cannot log in.

## Check

```bash
docker compose ps
docker compose logs zhugrambot
```

Every container is `Up`, except `migrate`, which has done its work and is not
listed. The log has `Run zhugram polling`. Then, from any computer:

```bash
curl -s -o /dev/null -w '%{http_code}\n' -X POST https://YOUR_DOMAIN/health
```

The answer must be `404`. An error about the certificate means that Caddy could
not get one: check the domain and port 80, then see `docker compose logs caddy`.

Then go through this list in Telegram, with a second account as the person who
writes to the bot:

- [ ] `/start` and `/addbot` with the token of a new test bot
- [ ] Text, a photo and an album, both directions
- [ ] The same with a group as the operator chat
- [ ] `/ban`, `/unban`, and `/tag` with tags switched on
- [ ] An edited reply changes for the person
- [ ] A mailing with text and with a photo
- [ ] An answer template: type `@your_test_bot` in the operator chat (first switch
      on the inline mode of that bot in @BotFather)
- [ ] Topics: in a group with topics make the bot an administrator who can manage
      topics, then turn on Options → Topics. A person's message creates a topic; an
      answer typed there arrives; `! note` does not arrive; an album with `!` in one
      caption does not arrive; adding `!` to a sent message deletes it for the
      person; after you delete the topic, the next message creates a new one; `/close` closes the topic, and
      the next message of the person opens it again with its history
- [ ] After `docker compose restart` everything still works, and the log of
      `zhugrambot` has `Webhooks: 1 updated, 0 not used, 0 failed`

## Update

```bash
git pull
docker compose up -d --build
```

Telegram keeps the messages that arrive meanwhile. Do not update during a mailing:
it would stop halfway and not go on. Make a backup first.

## Back up

```bash
mkdir -p backup && chmod 700 backup
docker compose exec -T postgres sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' > backup/zhugram.dump
```

Copy the file and `.env` to another machine. Redis only knows who wrote which
message in the operator chats: without it operators cannot reply to old messages,
everything else works.

To restore into an empty installation, with the same `.env`:

```bash
docker compose up -d postgres
sleep 10
docker compose exec -T postgres sh -c 'pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists' < backup/zhugram.dump
docker compose up -d --build
```

**Never start a copy of the database on a second machine** while the first one
works: at the start Zhugram moves the webhooks of all bots to its own domain. If it
happened, run `docker compose restart zhugrambot` on the right server.

## If something is wrong

| What you see | What to do |
|---|---|
| `migrate` failed | `docker compose logs migrate` |
| `dependency zhugram1 failed to start` | `docker compose logs zhugram1`. Usually `BOT_TOKEN` is wrong or the server cannot reach `api.telegram.org`. Correct it and run `docker compose up -d` again |
| `/addbot` cannot connect a bot | The log of `zhugrambot` says why. `Failed to resolve host`: the name in `WEBHOOK_HOST` does not exist yet |
| `Refused an update for bot N: no valid secret` again and again | `docker compose restart zhugrambot` |
| `Webhooks: ... N failed` | The log names the bots and the reasons. Restart `zhugrambot` to try again |
| `Skipped update` or `Dropped an invalid update` | Telegram has added something new: update aiogram |
| `ujson module not found`, `msgpack not installed` | Harmless |
