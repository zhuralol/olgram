# Stage 2: Forum Topics Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Give each person who writes to a bot their own forum topic, where operators answer by typing and mark internal comments with `!`.

**Architecture:** A new table links bot, group and person to a topic. When topics are on, `server/custom.py` hands messages to `server/topics.py`; otherwise the existing relay runs untouched. Redis coordinates topic creation and albums between the two server containers.

**Tech Stack:** As stage 1.

**Spec:** `docs/superpowers/specs/2026-12-26-topics-on-aiogram3-design.md` (Stage 2)

**Requires:** stage 1 finished, released and running on real bots.

## Global Constraints

- `enable_topics` is off by default. With it off, behaviour is unchanged, and `!` has no special meaning.
- `!` counts only as the first character of the text or caption.
- An internal comment never reaches a person. A person's message is never lost silently.
- Topic names are at most 128 characters. Names are not stored in the database.
- The fallback notice appears at most once a day per bot and group.
- Database changes only add things. aerich stays 0.5.7, with `.sql` migrations.
- New strings use `_()` and are translated in `en`, `uk` and `zh`.
- Work on branch `topics`. Never push without the owner's request.

## Review Focus

1. Topics are turned off, and operators keep talking in old person topics: no stream of "автор не найден" errors. Task 4.
2. Topics are turned off after a person's ID was stored: that person's privacy text still says so. Task 7.
3. An album part arrives after the album was already sent, and it carries the `!`: that part is not sent, and the team is told. Task 5.
4. `/ban@other_bot` in a group with two bots: nobody is banned, and the command is not sent to the person. Task 4.
5. A live location sends many edit events: the person does not receive a copy for each. Task 6.

## File Structure

| File | Responsibility |
|---|---|
| `zhugram/models/models.py` | `Bot.enable_topics`, `PersonTopic` |
| `server/topics.py` (new) | Finding, creating and delivering to topics; fallback notice |
| `server/topic_replies.py` (new) | Operator messages and edits in topics |
| `server/albums.py` (new) | Collects album parts and decides once |
| `server/custom.py` | Chooses between topics and the existing relay |
| `server/errors.py` | Adds topic errors |
| `zhugram/commands/{menu,bot_actions}.py` | The option and its checks |

---

### Task 1: Record how Telegram really behaves

Needs a test bot token and a test supergroup from the owner. Nothing from this script is kept in the product.

**Files:**
- Create: `docs/superpowers/notes/topic-errors.md`

- [ ] **Step 1: Run a temporary script** from the scratch directory, reading the token from an environment variable. Record the exact error text, or success, for:
  1. `copyMessage` into a deleted topic
  2. `copyMessage` into a closed topic, as an admin with topic rights
  3. `createForumTopic` without topic rights, and in a group with topics disabled
  4. `reopenForumTopic` on an open topic
  5. `copyMessages` for an album where one message no longer exists: how many IDs come back
  6. An operator's plain message in a topic the bot created: `is_topic_message`, `message_thread_id`, and whether `reply_to_message` holds the topic-created message
  7. A reply in General: `is_topic_message` and `message_thread_id`
- [ ] **Step 2: Compare with this plan's assumptions.** They are: (1) fails with "message thread not found"; (2) succeeds; (3) fails with a 400; (4) fails with "TOPIC_NOT_MODIFIED"; (6) `is_topic_message` is true and the reply target has `forum_topic_created`; (7) `is_topic_message` is absent. If one is wrong, correct the affected task before starting it.
- [ ] **Step 3: Commit** the notes, without the token or chat IDs — `docs: record Telegram topic errors`

---

### Task 2: Data model

**Files:**
- Modify: `zhugram/models/models.py`
- Create: `zhugram/migrations/models/26_<timestamp>_update.sql`
- Test: `tests/test_person_topic.py`

**Interfaces — Produces:**

```python
class Bot(Model):
    enable_topics = fields.BooleanField(default=False)

class PersonTopic(Model):                       # table "person_topic"
    id: BigInt, primary key
    bot: ForeignKey Bot, related_name="person_topics", on_delete=CASCADE
    group_chat: ForeignKey GroupChat, related_name="person_topics", on_delete=CASCADE
    telegram_id: BigInt
    thread_id: BigInt
    is_closed: bool = False
    # unique: (bot, group_chat, telegram_id) and (bot, group_chat, thread_id)
```

- [ ] **Step 1: Write the tests:** each unique rule raises `IntegrityError`; deleting the bot removes its topics; deleting the group removes them too; a new bot has `enable_topics is False`.
- [ ] **Step 2: Run them.** `poetry run pytest tests/test_person_topic.py -q`. Expected: FAIL, no `PersonTopic`.
- [ ] **Step 3: Add the models, then run `poetry run aerich migrate`** against the migrated test database. Check that the SQL only creates `person_topic` and adds `enable_topics BOOL NOT NULL DEFAULT False`, and that the file sorts after `25_`.
- [ ] **Step 4: Run all tests.** Expected: PASS.
- [ ] **Step 5: Commit** — `feat: store person topics`

---

### Task 3: Messages from a person go to their topic

**Files:**
- Create: `server/topics.py`
- Modify: `server/custom.py`, `server/errors.py`
- Test: `tests/relay/test_topics_incoming.py`

**Interfaces**
- Consumes: `PersonTopic`, `is_unreachable`, `is_chat_not_found`.
- Produces:

```python
# server/topics.py
class TopicsUnavailable(Exception): ...
async def active_group(db_bot: Bot) -> GroupChat | None      # the linked group if topics are on, else None
async def deliver(message: Message, db_bot: Bot, group: GroupChat) -> None      # raises TopicsUnavailable
async def notify_unavailable(tg_bot: aiogram.Bot, db_bot: Bot, group: GroupChat) -> None
def topic_name(user: User) -> str

# server/custom.py
def user_info(message: Message, tag: str | None) -> str      # extracted from send_user_message, same output
async def remember_message(bot_id: int, message_id: int, person_id: int) -> None

# server/errors.py
def is_thread_missing(err: TelegramAPIError) -> bool
```

- [ ] **Step 1: Write the tests** (bot with a forum group and `enable_topics=True`)
  - First message: one `createforumtopic` with `name == "Anna K."`, then `copymessage` with its `message_thread_id`; a `PersonTopic` exists. Second message: no new topic, same thread.
  - Two people get two topics. The same person writing to two bots in one group gets one per bot.
  - **Concurrent first messages:** five at once through `asyncio.gather`: exactly one `createforumtopic` and five `copymessage`.
  - A 200-character name is cut to 128. A blank name (only invisible characters) becomes `"ID 7"`.
  - `enable_additional_info=True`: the info line is sent once, when the topic is created, and contains `#ID7`.
  - With a tag, text is sent as `"hi\n\nvip"` in the topic; a photo is copied, followed by the tag.
  - Deleted topic (`fail("copyMessage", "Bad Request: message thread not found")`): a new topic is created, `thread_id` is updated, and the message is delivered there.
  - Closed topic (`is_closed=True`): `reopenforumtopic`, then `copymessage`; the flag is cleared. `TOPIC_NOT_MODIFIED` is ignored.
  - `createForumTopic` fails with 400: the message is forwarded to the group without a thread, and one notice is posted. A second message is also delivered, with no second notice.
  - Telegram refuses to copy one message for another reason: it goes to the group the old way.
  - 403 and "chat not found" give the person "Не удаётся связаться с владельцем бота"; 429 gives "Слишком много сообщений, подождите одну минуту".
  - Bans, antiflood, autoreply, mailing and the counter still work.
  - With the personal chat selected and `enable_topics=True`, messages go to the owner as before.
- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement**
  - Lock `topic_lock_{bot}_{group}_{person}` with `redis.lock(timeout=30, blocking_timeout=25)`. Hold it only while finding, creating or replacing a topic; if it cannot be taken, raise `TopicsUnavailable`.
  - Before replacing a missing topic, reload the row inside the lock: if `thread_id` changed, another process already did it.
  - Call `remember_message` for each message placed in a topic, so replies still work if topics are later turned off.
  - Notice key: `topic_notice_{bot}_{group}`, set with `nx=True, ex=86400`. Text: `_("Не удаётся создать тему. Проверьте, что в группе включены темы, а бот — администратор с правом управлять темами. Пока сообщения приходят сюда: чтобы ответить, используйте «Ответить».")`
  - `handle_user_message` calls `deliver`, and on `TopicsUnavailable` calls `send_to_superchat` and `notify_unavailable`.
- [ ] **Step 4: Run all tests.** Expected: PASS.
- [ ] **Step 5: Commit** — `feat: deliver messages to person topics`

---

### Task 4: Operators answer from topics

**Files:**
- Create: `server/topic_replies.py`
- Modify: `server/custom.py`
- Test: `tests/relay/test_topics_replies.py`

**Interfaces**
- Consumes: `active_group`, `PersonTopic`, `remember_message`, error helpers.
- Produces:

```python
# server/topic_replies.py
def is_internal(message: Message) -> bool
def parse_command(text: str | None, bot_username: str) -> tuple[str, str] | None
    # ("ban" | "unban" | "tag", argument); ("other", "") when addressed to another bot; None when not a command
async def handle_topic_message(message: Message, db_bot: Bot, group: GroupChat) -> bool
    # True when handled; False when the existing reply logic should run
async def send_to_person(message: Message, db_bot: Bot, person_id: int) -> None
async def on_topic_state(message: Message, db_bot: Bot) -> None      # topic closed or reopened

# server/custom.py
async def run_command(name: str, argument: str, message: Message, person_id: int, db_bot: Bot) -> None
    # extracted from handle_operator_message, same replies
```

- [ ] **Step 1: Write the tests**

```python
@pytest.mark.parametrize("text, internal", [
    ("! note", True), ("!note", True), ("!", True), (" ! note", False), ("ok!", False), (None, False)])
```

  - Plain text in a person's topic: one `copymessage` to the person, and the outgoing counter grows.
  - `!` in text, and in a photo caption: no `copymessage`.
  - A reply to a colleague without `!`: sent. An anonymous admin's message: sent.
  - A topic made by a person, plain General messages, and another bot's topic: no calls.
  - `/ban`, `/ban@this_bot`, `/unban`, `/tag vip` work without a reply. `/ban@other_bot`: no ban and no `copymessage`. `/bandana`: sent as text.
  - `/tag` with tags off: not sent; answers "Теги выключены в настройках бота".
  - Copy fails with 403: the error appears in the same topic (`message_thread_id` matches).
  - A round video is copied in both directions, with topics on and with topics off.
  - A poll in a person's topic: not sent; answers "Этот тип сообщений нельзя переслать". A poll in General: no calls.
  - Renamed, pinned, closed and reopened service messages: nothing is sent; closing and reopening update `is_closed`.
  - General topic: replying to a message relayed the old way is sent; the same reply starting with `!` is not.
  - **Topics off:** a plain message in an old person topic, whose `reply_to_message` has `forum_topic_created`: no calls and no error text. A real reply to a person's message there is still sent. A reply starting with `!` is sent, as in the old behaviour.
- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement**
  - Topic number: `message.message_thread_id` only when `message.is_topic_message` is true.
  - Order inside a person's topic: service message, `is_internal`, command, unsupported type, send.
  - In a topic with no `PersonTopic` for this bot, return `True` (handled, nothing to do). Return `False` only for General.
  - In `handle_operator_message`, treat a `reply_to_message` that has `forum_topic_created` as no reply. With topics on, also skip replies where `is_internal` is true.
  - Add `VIDEO_NOTE` to the relayed content types.
  - Unsupported types that get the notice: poll, venue, dice, game, story, invoice, paid media, checklist, giveaway.
- [ ] **Step 4: Run all tests.** Expected: PASS.
- [ ] **Step 5: Commit** — `feat: answer people from their topics`

---

### Task 5: Albums

**Files:**
- Create: `server/albums.py`
- Modify: `server/topic_replies.py`
- Test: `tests/relay/test_topics_albums.py`

**Interfaces — Produces:**

```python
@dataclass
class Album:
    message_ids: list[int]     # sorted
    internal: bool

async def collect(redis, bot_id: int, message: Message, internal: bool) -> Album | None
    # an Album for the one caller that must act; None for everyone else
async def sent_copies(redis, bot_id: int, chat_id: int, group_id: str) -> tuple[int, list[int]] | None
    # (person id, copied message ids)
async def remember_copies(redis, bot_id: int, chat_id: int, group_id: str, person_id: int, ids: list[int]) -> None
async def parts(redis, bot_id: int, chat_id: int, group_id: str) -> list[int]
ALBUM_WAIT_SECONDS = 1.5
```

- [ ] **Step 1: Write the tests** (set `ALBUM_WAIT_SECONDS` to 0.2)
  - Three parts without `!`: one `copymessages` with three sorted IDs; no `copymessage`.
  - `!` on the first part, and separately on the last: nothing is sent.
  - Parts handled by two separate app instances sharing Redis: still one `copymessages`.
  - A late part after sending: copied alone. A late part with `!` after sending: not sent; the topic gets "Комментарий пришёл позже альбома: остальные файлы уже отправлены". A late part of an internal album: not sent.
  - `copyMessages` returns fewer IDs than requested: the topic gets "Часть альбома не удалось отправить".
  - An album sent as a reply in General follows the same rules.
- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement.** Each part is added to the Redis list `album_{bot}_{chat}_{group}`, waits, then tries to set `album_decision_{bot}_{chat}_{group}` with `nx=True`. The winner reads the list and stores `internal` or `sent`. Keep both keys for `ServerSettings.redis_timeout_ms()`, because Task 6 needs them. A part that finds a decision already made when it arrives is late.
- [ ] **Step 4: Run all tests.** Expected: PASS.
- [ ] **Step 5: Commit** — `feat: treat albums as one message in topics`

---

### Task 6: Edits

**Files:**
- Modify: `server/topic_replies.py`, `server/custom.py`
- Test: `tests/relay/test_topics_edits.py`

**Interfaces — Produces:** `async def handle_topic_edit(message: Message, db_bot: Bot, group: GroupChat) -> bool`, called first by `edited_message_handler`; `True` means handled.

- [ ] **Step 1: Write the tests**

| Before | Edit | Expected |
|---|---|---|
| sent text | new text | `editmessagetext` on the person's copy |
| sent photo | new caption | `editmessagecaption` |
| sent text | starts with `!` | `deletemessage` for the copy; the link is forgotten |
| sent text, delete fails | starts with `!` | topic gets "Не удалось удалить сообщение у пользователя" |
| internal | still `!` | no calls |
| internal | `!` removed | `copymessage` to the person |
| sent album | caption starts with `!` | `deletemessages` for every copy |
| internal album | `!` removed | `copymessages` for every part |
| sent live location | repeated edits | no calls |
| sent text | edit fails | topic gets "Не удалось изменить сообщение у пользователя"; no duplicate is sent |
| sent text | "message is not modified" | no calls after it |

  Also: a person editing their own message sends it to their topic as a new message, as today; an edit in a team-made topic does nothing.
- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement**, using the existing `em_...` keys for single messages and Task 5's functions for albums. In topics, wait until the `em_...` key is written before finishing the send.
- [ ] **Step 4: Run all tests.** Expected: PASS.
- [ ] **Step 5: Commit** — `feat: apply edits and the ! rule in topics`

---

### Task 7: Option, privacy text, translations, docs

**Files:**
- Modify: `zhugram/commands/menu.py`, `zhugram/commands/bot_actions.py`, `server/custom.py`, `locales/{en,uk,zh}/LC_MESSAGES/zhugram.po`, `docs/source/options.rst`
- Test: `tests/constructor/test_topics_option.py`, `tests/relay/test_privacy.py`, `tests/test_translations.py`

**Interfaces — Produces:** in `bot_actions.py`, `async def topics_problem(bot: Bot) -> str | None` and `async def topics(bot: Bot, call: CallbackQuery) -> None`.

- [ ] **Step 1: Write the option tests.** The options menu has a "Темы" button (`menu:3:{id}:topics:0`) and a line "Темы: <b>выключены</b>". Turning on is refused, with an alert of at most 200 characters and no change, for each problem:

| Problem | Alert |
|---|---|
| no group linked | "Сначала привяжите бота к группе: меню бота → Чат" |
| `getChat` has no `is_forum` | "Включите темы в настройках группы и попробуйте ещё раз" |
| not an admin, or no `can_manage_topics` | "Сделайте бота администратором группы с правом управлять темами" |
| `getChat` or `getChatMember` fails | "Бот не видит эту группу. Добавьте его в группу ещё раз" |

  With everything ready, `enable_topics` becomes true. Turning off needs no checks, and `PersonTopic` rows remain.

- [ ] **Step 2: Write the privacy tests.** `/security_policy` for a bot with active topics contains the text below, and not "потом удаляется из кеша". With topics off and no stored topic for this person, the text is unchanged. **With topics off but a stored topic for this person, it still contains the text below.**

```
<b>Политика конфиденциальности</b>

Этот бот не хранит ваши сообщения, имя пользователя и @username. При отправке сообщения (кроме команд /start и /security_policy) ваш идентификатор пользователя сохраняется в базе данных бессрочно, чтобы ваша переписка с оператором оставалась в одном месте.

Оператор <b>видит</b> ваше имя.

```

  Then the existing paragraph for `enable_additional_info` if it is on, and the existing mailing paragraph.

- [ ] **Step 3: Write the translation test:** every string added in this plan has a non-empty, non-fuzzy translation in `en`, `uk` and `zh`.
- [ ] **Step 4: Run them.** Expected: FAIL.
- [ ] **Step 5: Implement, and translate the strings.** List the `uk` and `zh` translations in the final report so a speaker can check them.
- [ ] **Step 6: Document** in `options.rst` under `.. _topics:`: setup in three steps, how `!` works, team-made topics, deleted and closed topics, old conversations not being imported, and a note about the privacy text in the style of the existing notes.
- [ ] **Step 7: Run everything.** `poetry run pytest tests -q && poetry run flake8`. Expected: PASS.
- [ ] **Step 8: Commit** — `feat: topics option, privacy text and docs`

---

### Task 8: Live check and release notes

**Files:**
- Create: `docs/release-stage2.md`

- [ ] **Step 1: Live check** with the test Zhugram bot and two people: every row of the spec's "Operators to person" table; albums with and without `!`; all four edit rules; delete a topic, close a topic, remove the bot's topic rights, disable topics; turn the option off and on. Confirm a bot without topics behaves as before. Record the results.
- [ ] **Step 2: Write the release steps:**
  1. Save the running images and back up Postgres.
  2. Start `zhugrambot` first and wait for the migration to finish, then start `zhugram1` and `zhugram2`. Every container runs migrations at startup, and this one must run only once.
  3. Turn topics on for the owner's bot first.
  4. To roll back, load the saved images. The added table and column do not affect the stage 1 code.
- [ ] **Step 3: Commit** — `docs: stage 2 release notes`

Releasing to production is the owner's decision. Stop here and report.
