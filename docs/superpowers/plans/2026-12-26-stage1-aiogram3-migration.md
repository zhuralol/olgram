# Stage 1: aiogram 3 Migration Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Run Zhugram on aiogram 3 and Python 3.12 with no change that users or operators can see.

**Architecture:** Tests talk to Zhugram only through Telegram updates and a fake Bot API server, so the same tests run on the old and new versions. They are written and passed on the old code first, then the libraries are swapped underneath them. The webhook server moves to one shared dispatcher and one shared HTTP session.

**Tech Stack:** Python 3.12, aiogram 3.34, redis-py, pycryptodome, tortoise-orm 0.18.1, aerich 0.5.7, pytest, pytest-asyncio.

**Spec:** `docs/superpowers/specs/2026-12-26-topics-on-aiogram3-design.md` (Stage 1)

## Global Constraints

- Python 3.12; aiogram 3.34.x; tortoise-orm stays 0.18.1; aerich stays 0.5.7.
- No database schema changes.
- Unchanged: callback data strings, webhook URLs (`/<bot code>`), Redis key names, values and lifetimes, token encryption output.
- Existing quirks stay, including reply-thread timeouts. Do not fix them here.
- User-facing text stays identical. Strings stay wrapped in `_()`.
- Lines are at most 120 characters (`.flake8`).
- Work on branch `aiogram3`. Never push without the owner's request.

## Review Focus

1. A person's Telegram language has a region (`pt-br`) or is unknown: they still get a reply. Task 4.
2. A button on a menu message sent before the upgrade still works. Task 2.
3. A reply to a message relayed before the upgrade still reaches the person. Task 1.
4. A request to an unknown or malformed webhook path returns 404 and does not crash. Task 4.
5. Two bots receive messages at the same moment: each answers with its own token. Task 1.

## File Structure

| File | Responsibility |
|---|---|
| `tests/support/fake_telegram.py` | Fake Bot API: records calls, returns results, fails on request |
| `tests/support/updates.py` | Builds update payloads |
| `tests/support/stack.py` | The only test file that knows the aiogram version |
| `tests/conftest.py` | Environment, database, Redis, fixtures |
| `tests/relay/`, `tests/constructor/` | Feedback bots; the Zhugram bot |
| `server/webhook.py` (new) | HTTP request to dispatcher; shared session |
| `server/errors.py` (new) | Sorts aiogram 3 errors into the old groups |
| `server/language.py` (new) | Language code conversion |
| `server/custom.py` | Relay handlers only |
| `zhugram/utils/keyboard.py` (new) | Keyboard with the old layout rules |
| `zhugram/utils/callback.py` (new) | Menu callback data |

---

### Task 1: Test harness and relay tests on the current code

**Files:**
- Create: `docker-compose-test.yaml`, `requirements-legacy.txt`, `pytest.ini`, `tests/conftest.py`, `tests/support/{__init__,fake_telegram,updates,stack}.py`
- Test: `tests/relay/test_user_messages.py`, `tests/relay/test_operator_messages.py`, `tests/relay/test_groups.py`, `tests/test_crypto.py`

**Interfaces — Produces:**

```python
# fake_telegram.py
@dataclass
class Call:
    token: str
    method: str            # lower-cased, e.g. "sendmessage"
    params: dict[str, str]

class FakeTelegram:
    base_url: str
    calls: list[Call]
    def of(self, method: str) -> list[Call]
    def fail(self, method: str, description: str, code: int = 400, parameters: dict | None = None, times: int = 1) -> None
    def respond(self, method: str, result: object) -> None      # overrides the default result
    async def wait_for(self, method: str, count: int = 1, timeout: float = 2.0) -> list[Call]
    async def settle(self, quiet: float = 0.15) -> None         # returns once no call arrived for `quiet` seconds

# updates.py
def user(id: int, first_name="Anna", last_name="K.", username=None, language_code="ru") -> dict
def private_chat(id: int) -> dict
def group(id: int = -1001, title="Ops", is_forum=False) -> dict
def message(from_user: dict, chat: dict, text: str | None = None, **extra) -> dict    # full update, unique ids
def edited(update: dict, **changes) -> dict
def callback(from_user: dict, data: str) -> dict

# stack.py
def redirect_telegram(base_url: str) -> None
def relay_app() -> aiohttp.web.Application
async def feed_constructor(update: dict) -> None

# conftest.py fixtures
tg: FakeTelegram
relay                       # async def relay(bot, update) -> int (HTTP status); posts to /<bot.code>
make_bot                    # async def make_bot(owner_id=100, group_id=None, token="1000:AAA", **bot_fields) -> Bot
redis_client                # emptied before each test
```

- [ ] **Step 1: Create the branch and test services**

`docker-compose-test.yaml`: `postgres:13.4` on host port 5401 and `redis:7.4` on 6371, no volumes. Run:

```bash
git checkout -b aiogram3
docker compose -f docker-compose-test.yaml up -d
```

Expected: both containers running. If Docker is unavailable, a local Postgres and Redis on those ports also work.

- [ ] **Step 2: Create the old environment**

`requirements-legacy.txt` pins aiogram 2.13, aiohttp 3.10.10, aioredis 1.3.0, pycrypto 2.6.1, aerich 0.5.7, tortoise-orm[asyncpg] 0.18.1, python-dotenv 0.19.2, aiocache 0.11.1, python-gettext, pytest, pytest-asyncio.

```bash
uv venv --python 3.8 .venv-legacy
uv pip install --python .venv-legacy/bin/python -r requirements-legacy.txt
for l in en uk zh; do msgfmt locales/$l/LC_MESSAGES/zhugram.po -o locales/$l/LC_MESSAGES/zhugram.mo --use-fuzzy; done
```

Expected: installs in a few minutes. Add `.venv-legacy` to `.gitignore`.

- [ ] **Step 3: Build the harness**

- `conftest.py` sets environment variables before importing project code: `BOT_TOKEN=999:ZHUGRAM`, `TOKEN_ENCRYPTION_KEY=k`, `O_LANG=ru`, `WEBHOOK_HOST=example.org`, `WEBHOOK_PORT=443`, and the test database and Redis addresses.
- Once per session, recreate the database and run `aerich upgrade` as a subprocess, so the real migrations are tested. Truncate tables between tests.
- `redirect_telegram` on aiogram 2: `object.__setattr__(aiogram.bot.api.TELEGRAM_PRODUCTION, "base", f"{base_url}/bot{{token}}/{{method}}")`, and the same for `file`. Checked: this works.
- Handlers may answer in the webhook response instead of calling the API. `relay` parses that body (JSON or multipart) and appends it to `tg.calls`, so tests see no difference.
- Default results: `getMe` returns a bot whose id is the number before `:` in the token; `send*` and `forwardMessage` return a message with an increasing `message_id`; `copyMessage` returns `{"message_id": n}`; anything else returns `true`.

- [ ] **Step 4: Write relay tests**

Each bullet is one test. Assertions are on `tg.calls` and the database.

`test_crypto.py`

```python
def test_token_encryption_is_stable():
    assert Cryptor("k").encrypt("123456789:AAAA-abc123_AbcdEFghijKLMnopqrstu12") == (
        "ZoEMdeXFffNcGmTMoWGGdcSHEUqydDVf5jyy2OMHfdW12ZXLLRL9LTMoTWIywTPOFgb+MflkGwe38K5/V/FPHQ==")
```

plus: encrypting then decrypting with one `Cryptor` returns the original.

`test_user_messages.py`
- Text with no group: one `forwardmessage` to `chat_id == "100"` (the owner).
- `fail("forwardMessage", "Bad Request: message can't be forwarded")`: falls back to `copymessage`.
- `enable_additional_info=True`, text "hi": `sendmessage` text is exactly `"hi\n\nСообщение от пользователя Anna K. | #ID7 | lang: ru"`.
- The same with a photo: info in `sendmessage`, then `copymessage` with `reply_to_message_id` set to that message.
- Info from a message with a hidden forward sender contains `| fwd: Hidden`. Send both `forward_sender_name` and `forward_origin`.
- `enable_threads=True` in a group: the second message is `copymessage` replying to the first; if that fails with 400, it is sent as a new first message.
- Banned person: gets "Вы заблокированы в этом боте"; nothing goes to operators.
- `enable_antiflood=True`: the second message gets "Слишком много сообщений, подождите одну минуту".
- Forward fails with 403, and separately with "Bad Request: chat not found": the person gets "Не удаётся связаться с владельцем бота".
- Forward fails with 429 and `parameters={"retry_after": 5}`: the person gets "Слишком много сообщений, подождите одну минуту".
- `second_text` is sent after the first message and not the second; with `enable_always_second_message=True`, after both.
- `/start` with a `BotStartMessage` for `en` and a person with `language_code="en"`: the English text.
- `/security_policy`: the text contains "Политика конфиденциальности", and nothing goes to operators.
- `enable_mailing=True`: one `MailingUser` after two messages.
- Counters: `incoming_messages_count` becomes 1.
- **Two bots at once:** `asyncio.gather` two `relay` calls for bots with different tokens; each call list entry uses the right token and owner.

`test_operator_messages.py` (group bot; a person's message is relayed first)
- Reply to the relayed message: `copymessage` to the person; `outgoing_messages_count` becomes 1.
- **Reply after upgrade:** write `f"{bot.id}_555"` = `"7"` to Redis directly, reply to message 555: copied to person 7.
- Message without a reply: no calls. Reply to a colleague: no calls.
- Unknown reply target: the text contains "автор не найден".
- `/ban` and `/unban`: `BannedUser` is created and removed; replies "Пользователь заблокирован" and "Пользователь разбанен".
- `/tag vip` with `enable_tags=True`: "Тег выставлен"; the next message from the person ends with `"\n\nvip"`.
- Copy fails with 403: "Невозможно переслать сообщение (автор заблокировал бота?)". Copy fails with another 400: "Невозможно переслать сообщение".
- Editing a sent reply: `editmessagetext` for the person's copy.
- Redis lifetime of a message key is between 179 and 180 days.

`test_groups.py`
- Bot added to a group: a `GroupChat` exists and is linked. Bot removed: unlinked, and `group_chat` is empty.
- `migrate_to_chat_id`: `GroupChat.chat_id` is updated.
- Inline query from a group member returns matching templates; from a non-member, an empty list.

- [ ] **Step 5: Run on the old code**

Run: `.venv-legacy/bin/python -m pytest tests -q`
Expected: PASS. If a test disagrees with the code, the code is right: correct the test and note the quirk in its docstring.

- [ ] **Step 6: Commit** — `test: describe current relay behaviour`

---

### Task 2: Zhugram bot tests on the current code

**Files:**
- Test: `tests/constructor/test_commands.py`, `tests/constructor/test_add_bot.py`, `tests/constructor/test_menu.py`, `tests/constructor/test_mailing.py`, `tests/constructor/test_admin.py`

**Interfaces — Consumes:** `feed_constructor`, `updates.callback`, `make_bot`, `tg`.

- [ ] **Step 1: Write the tests**

`test_commands.py`
- `/start`, `/help`, `/mybots` with no bots, `/chatid`: check the text of each reply.
- `/START` works (commands ignore case). `/start@other_bot` is ignored.
- With `AccessMiddleware({1})` active, person 2 can use `/help`; `/addbot` answers "Владелец бота ограничил доступ".

`test_add_bot.py`
- `/addbot`, then a valid token: `Bot` is created with an encrypted token; `setwebhook` has `url == f"https://example.org:443/{bot.code}"`, `drop_pending_updates` true and `max_connections == "1"`; reply "Бот добавлен!".
- Text with no token: "Это не токен бота". `getMe` fails with 401: "неверный токен". Same token twice: "Такой бот уже есть в базе данных".
- An owner with 10 bots gets "слишком много ботов".

`test_menu.py`
- Fixed strings, so **old buttons keep working**: feeding `menu:1:{id}:0:0`, `menu:2:{id}:settings:0` and `menu:3:{id}:threads:0` opens the bot menu, opens options, and toggles `enable_threads`.
- Keyboard layouts are exact: for the bots list, bot menu, options and text menus, compare the rows of `(text, callback_data)` with a snapshot stored in the test file.
- Someone who does not own the bot gets "У вас нет прав на этого бота" with `show_alert` true.
- Each toggle flips its own field: `threads`, `additional_info`, `always_second_message`, `thread_interrupt`, `antiflood`, `mailing`, `tags`; `olgram_text` only for promo users.
- Start text, second text, per-language texts, reset, adding and deleting templates.
- Choosing a group, the personal chat, and leaving all chats (`leavechat` per group).
- Deleting a bot: `deletewebhook`, and the row is gone.

`test_mailing.py`
- Text to two people sends two messages. One failing with 403 is deleted from `MailingUser`; the report says 1 was sent.
- A photo is uploaded once, then reused by file ID.
- In the mailing state, `/start` is treated as the mailing text. This is current behaviour; it depends on handler order.

`test_admin.py`
- `/info`, `/newpromo` and `/notifyowner` answer "Недостаточно прав" to others and work for the supervisor. `/setpromo` accepts a valid code once.

- [ ] **Step 2: Run on the old code**

Run: `.venv-legacy/bin/python -m pytest tests -q`
Expected: PASS.

- [ ] **Step 3: Commit** — `test: describe current Zhugram bot behaviour`

---

### Task 3: Replace the Redis and encryption libraries

Done while still on aiogram 2, so a failure can only come from these two.

**Files:**
- Modify: `server/custom.py`, `zhugram/migrations/custom.py:33-51`, `requirements-legacy.txt`, `pyproject.toml`
- Test: `tests/test_custom_migrations.py`

**Interfaces — Produces:** in `server/custom.py`, `_redis: redis.asyncio.Redis` created with `decode_responses=True`; `async init_redis() -> None`; `async close_redis() -> None`.

- [ ] **Step 1: Write the migration test**: with `MetaInfo.version = 1` and keys `thread_1_2` and `1_5`, `upgrade_2()` gives `1_5` a lifetime of about 180 days, leaves `thread_1_2` alone, and sets the version to 2. Also: `migrate()` on an empty `MetaInfo` table behaves as it does on the old code.
- [ ] **Step 2: Run it on the old library.** Expected: PASS.
- [ ] **Step 3: Swap the libraries.** `pycrypto` becomes `pycryptodome` (same import). `create_redis_pool` becomes `Redis.from_url`; `pexpire=` becomes `px=`; drop `encoding=`. Values are now strings.
- [ ] **Step 4: Run everything.** `.venv-legacy/bin/python -m pytest tests -q`. Expected: PASS, including `test_token_encryption_is_stable`.
- [ ] **Step 5: Commit** — `refactor: move to redis-py and pycryptodome`

---

### Task 4: Move the relay server to aiogram 3

The Zhugram bot stays broken until Task 5. Do not release between them.

**Files:**
- Create: `server/webhook.py`, `server/errors.py`, `server/language.py`
- Modify: `server/custom.py`, `server/server.py`, `server/inlines.py`, `tests/support/stack.py`, `pyproject.toml`, `poetry.lock`
- Delete: `requirements-legacy.txt`
- Test: `tests/relay/test_webhook.py`, `tests/test_language.py`, `tests/test_errors.py`

**Interfaces — Produces:**

```python
# server/webhook.py
def create_app() -> aiohttp.web.Application      # route POST /{code}; owns the session; closes it on cleanup
# Handlers receive the database bot as the keyword argument `db_bot: zhugram.models.models.Bot`

# server/custom.py
def build_dispatcher() -> aiogram.Dispatcher

# server/errors.py
def is_unreachable(err: TelegramAPIError) -> bool      # 401, 403
def is_chat_not_found(err: TelegramAPIError) -> bool
def is_message_error(err: TelegramAPIError) -> bool

# server/language.py
def language_tag(code: str | None) -> str     # stored form
def language_base(code: str | None) -> str    # "pt" for "pt-br"

# server/server.py
async def register_token(bot: Bot) -> bool
async def unregister_token(token: str) -> None
async def start_server() -> aiohttp.web.AppRunner
```

- [ ] **Step 1: Set up the new environment.** Update `pyproject.toml`: Python `>=3.12,<3.13`, aiogram `~3.34`, redis, pycryptodome; remove aioredis and pycrypto; put pytest and pytest-asyncio in the dev group. Run `poetry lock` and `poetry install`. Expected: tortoise-orm 0.18.1 and aerich 0.5.7 remain.

- [ ] **Step 2: Write the new unit tests**

```python
@pytest.mark.parametrize("code, tag", [
    (None, "None"), ("ru", "ru"), ("pt-br", "pt_BR"), ("zh-hans", "zh_Hans"), ("xx-unknown", "xx_unknown")])
def test_language_tag(code, tag):
    assert language_tag(code) == tag
```

`language_tag`: two-letter regions upper-case, four-letter scripts title-case, anything else unchanged; joined by `_`.

`test_webhook.py`: a person with `language_code="xx-unknown"` still gets `second_text`; `POST /not-a-uuid` and an unknown UUID return 404; after 20 messages to 5 bots, one session was created, and it is closed after app cleanup; a handler exception still returns 200.

`test_errors.py`: `is_message_error` is true for each phrase in the list below, ignoring case, and false for "chat not found". The list is aiogram 2.13's: `message is not modified`, `message to forward not found`, `message_id_invalid`, `message to delete not found`, `message to pin not found`, `reply message not found`, `message identifier is not specified`, `message text is empty`, `message can't be edited`, `message can't be deleted`, `message can't be forwarded`, `message to edit not found`, `message is too long`, `too much messages to send as an album`, `message with poll to stop not found`, `message is not a poll`.

- [ ] **Step 3: Run them.** Expected: FAIL, modules missing.

- [ ] **Step 4: Implement**
  - `webhook.py`: find the database bot by code (a malformed UUID is a 404), create `Bot(token, session=shared_session)`, answer 200 at once, and process in a background task. Keep references to tasks until they finish. If a handler returns a Telegram method, execute it.
  - One `AiohttpSession` serves all bots. Remove every `session.close()` from the handlers.
  - `custom.py`: replace the `db_bot_instance` context variable with `db_bot`. Register the same content types as now.
  - Error groups: `Unauthorized` becomes `is_unreachable`, `ChatNotFound` becomes `is_chat_not_found`, `MessageError` becomes `is_message_error`, `RetryAfter` becomes `TelegramRetryAfter`.
  - `reply_to_message.forward_from_chat` is a chat object: use its `.id`.
  - Hidden forward sender: read `forward_origin.sender_user_name`, then `forward_sender_name`.
  - `register_token` uses `async with Bot(...)`, and `FSInputFile` for the certificate.
  - `inlines.py`: members are `creator`, `administrator`, `member` and `restricted`, as now.
  - `stack.py`: `redirect_telegram` sets `aiogram.client.telegram.PRODUCTION`; `relay_app` returns `create_app()`.

- [ ] **Step 5: Run the relay tests.** `poetry run pytest tests/relay tests/test_crypto.py tests/test_language.py tests/test_errors.py tests/test_custom_migrations.py -q`. Expected: PASS with no edits to Task 1's tests.

- [ ] **Step 6: Commit** — `feat: run the relay server on aiogram 3`

---

### Task 5: Move the Zhugram bot to aiogram 3

**Files:**
- Create: `zhugram/utils/keyboard.py`, `zhugram/utils/callback.py`
- Modify: `zhugram/router.py`, `zhugram/utils/{mix,permissions}.py`, `zhugram/commands/*.py`, `main.py`, `migrate.py`, `tests/support/stack.py`
- Test: `tests/test_keyboard.py`

**Interfaces — Produces:**

```python
# zhugram/utils/keyboard.py
class Keyboard:
    def __init__(self, row_width: int = 3): ...
    def insert(self, button: InlineKeyboardButton) -> "Keyboard"   # fill the last row, else start a new one
    def add(self, *buttons) -> "Keyboard"                          # always start a new row; wrap at row_width
    def row(self, *buttons) -> "Keyboard"                          # one row, any length
    def markup(self) -> InlineKeyboardMarkup

# zhugram/utils/callback.py
class MenuCallback(CallbackData, prefix="menu"):
    level: str
    bot_id: str
    operation: str
    chat: str
def menu_data(level, bot_id, operation, chat) -> str               # accepts int or str

# zhugram/utils/mix.py
async def send_stored_message(storage: dict, bot: Bot, chat_id: int) -> Message
def stored_file_id(message: Message) -> str | None
```

- [ ] **Step 1: Write the keyboard and callback tests**

```python
def test_insert_fills_last_row_then_wraps():
    kb = Keyboard(row_width=2)
    for t in "abc":
        kb.insert(btn(t))
    assert texts(kb) == [["a", "b"], ["c"]]

def test_add_starts_a_new_row():
    kb = Keyboard(row_width=2).insert(btn("a")).add(btn("b")).insert(btn("c"))
    assert texts(kb) == [["a"], ["b", "c"]]

def test_menu_data_matches_old_format():
    assert menu_data(3, 5, "chat", 12) == "menu:3:5:chat:12"
```

- [ ] **Step 2: Run them.** Expected: FAIL, modules missing.

- [ ] **Step 3: Implement**
  - Keep the single `dp` in `router.py` and decorate it directly. Keep `main.py`'s import order: it sets handler priority, and `menu` must come first.
  - `state="*"` becomes no state filter; `state="x"` becomes `StateFilter("x")`. Commands use `Command(..., ignore_case=True)`.
  - `reset_state()` becomes `clear()`; `state.proxy()` becomes `get_data()` and `update_data()`.
  - `@public()` becomes the handler flag `access_public`; `AccessMiddleware` becomes an inner middleware on messages and callbacks that reads it.
  - `edit_or_create`: if the old message is inaccessible, send a new one.
  - `bots.py`: catch `TokenValidationError` where `ValueError` was caught.
  - `/chatid` sends `str(message.chat.id)`; aiogram 3 rejects numbers as text.
  - Mailing: `BufferedInputFile` for uploads. The confirmation replies to `message.message_id`; the old code passed the wrong value. Store locations as latitude and longitude; the old code indexes a location object by number, which raises an error.
  - `main.py`: one `asyncio.run`; `--noserver` and `--onlyserver` work as now; `dp.start_polling(bot)` and `start_server()` run together; close Redis, sessions and the database on exit.

- [ ] **Step 4: Run everything.** `poetry run pytest tests -q && poetry run flake8`. Expected: PASS with no edits to Task 2's tests, except a new test that a location mailing is delivered.

- [ ] **Step 5: Check no old API remains.** `grep -rnE "aioredis|state=\"\*\"|get_current\(|executor|contextvars" --include='*.py' zhugram server main.py`. Expected: no output.

- [ ] **Step 6: Commit** — `feat: run the Zhugram bot on aiogram 3`

---

### Task 6: Images, live check and release notes

**Files:**
- Modify: `Dockerfile`, `docker-compose.yaml`, `docker-compose-debug.yaml`
- Create: `docs/release-stage1.md`

- [ ] **Step 1: Update the images.** Base `python:3.12-slim-bookworm`; install `gettext` and `build-essential`; Poetry 2.x with `poetry install --only main`. In both compose files, change `bitnami/redis:<version>` to `bitnamilegacy/redis:<version>`: the old address returns 404, and this keeps the version and data path. Before editing, confirm the debug file's 6.2.7 tag exists there.

- [ ] **Step 2: Build and start.**

```bash
docker build -t zhugram:aiogram3 .
docker run --rm --entrypoint python zhugram:aiogram3 -c "import main"
```

Expected: the build succeeds. The import may stop only on a missing environment variable.

- [ ] **Step 3: Test the upgrade on a copy of real data.** The owner restores a Postgres backup to a test database. Run `aerich upgrade` and `python migrate.py` from the new image, then decrypt one token. Expected: "No upgrade items found", and a valid token. Never print the token.

- [ ] **Step 4: Live check with a separate test Zhugram bot.** Add a bot; exchange text, photo and album messages in private and in a group; use reply threads, `/ban`, `/tag`, an edit, a mailing, an inline template, and a second language. Record the results in `docs/release-stage1.md`.

- [ ] **Step 5: Write the release steps** in `docs/release-stage1.md`:
  1. **Save the running images first**: `docker tag` and `docker save` for each Zhugram service and Redis. The old image cannot be rebuilt, because its Debian release was removed from the package servers. Without a saved copy there is no rollback.
  2. Back up Postgres.
  3. Build and start the new version. Watch the logs for errors.
  4. To roll back, load the saved images. There are no database changes to undo.

- [ ] **Step 6: Commit** — `build: Python 3.12 image and stage 1 release notes`

Releasing to production is the owner's decision. Stop here and report.
