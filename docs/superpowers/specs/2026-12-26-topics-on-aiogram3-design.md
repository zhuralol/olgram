# Conversations in forum topics, on aiogram 3

Date: 2026-12-26. Status: awaiting approval.

Items marked **[call]** were chosen by the author, not requested by the owner.

## Intent

Operators of a feedback bot work in one group chat. Everyone's messages share a
single stream, so it is almost impossible to keep track of old messages or to
discuss them. Each person who writes to the bot should have their own forum topic
in the operators' supergroup, where the team can read the history, answer and discuss.

## Goals

- One person has one permanent topic per bot and group.
- Operators answer by typing in the topic, without using "reply".
- A message starting with `!` is an internal comment and is never sent to the person.
- Topics created by people are for discussion. Nothing in them is relayed.
- Zhugram runs on aiogram 3, with existing bots behaving as before.

## Non-goals

- Bot transfer and token replacement. They get their own design next.
- Importing old conversations. The Bot API cannot read chat history.
- Upgrading tortoise-orm or aerich, or redesigning menus.
- Assignment, statuses or a web interface.

## Anti-goals

- An internal comment reaches a person.
- A person's message is lost without anyone knowing.
- Bots that did not turn topics on change behaviour.

## Approaches

| Approach | Trade-off |
|---|---|
| Keep aiogram 2.13 and call topic methods directly | Smallest change; leaves custom code on an old library |
| Upgrade to aiogram 2.25 | Built-in topics; forces aiohttp below 3.9 (currently 3.10.10) |
| **Move to aiogram 3 (chosen by the owner)** | Best long-term base; nearly every handler is rewritten first |

The first was recommended as the lowest risk. The owner chose aiogram 3.
To contain that risk, the work has two stages, released separately. **[call]**

## Stage 1: aiogram 3, same behaviour

### Dependencies

Checked on Python 3.12 in a throwaway environment on 2026-12-26.

| Now | Becomes | Finding |
|---|---|---|
| Python 3.8 (buster image) | Python 3.12 | aiogram 3.34 needs 3.11 or newer |
| aiogram 2.13 | 3.34.x | |
| aioredis 1.3 | redis-py (`redis.asyncio`) | aioredis fails: `asyncio.coroutine` no longer exists |
| pycrypto | pycryptodome | pycrypto fails when encrypting; pycryptodome keeps the `Crypto` import |
| tortoise-orm 0.18.1, aerich 0.5.7 | unchanged | All 24 migrations and a model round trip pass |

Do not upgrade aerich here: current versions read only `.py` migrations, and ours are `.sql`.

`aerich`, `migrate.py` and the custom migrations (which import aioredis) must
run from an empty database and from a copy of an existing one.

### Behaviour to preserve

- Every command, menu, dialog state and access check in `zhugram/commands` and `AccessMiddleware`.
- Callback data strings, so buttons on existing messages keep working.
- Webhook URLs (`/<bot code>`), so bots need no re-registration.
- Redis key names, values and lifetimes, so replies to old messages still arrive.
- Token encryption output, checked against a token encrypted by the current code.
- Existing quirks, including those in reply-thread timeouts. Fixing them is separate work.

### Points that need care

- aiogram 3 has no `from_user.locale`. Use `language_code`, converted to the
  current stored form (`pt-br` becomes `pt_BR`), so per-language texts still match.
- Dialog filters: aiogram 2's `state="*"` handlers must still run in any state.
- One dispatcher serves all bots. The webhook handler finds the bot by code, and an unknown code returns 404.
- Handlers currently close the bot session themselves. Sessions need one clear
  owner, and must not leak or close while a background task is using them.
- Specific aiogram 2 exceptions (blocked bot, chat not found, message errors)
  map onto broader aiogram 3 classes. The messages shown to people stay the same.

## Stage 2: topics

### Turning topics on

A new option, **Темы** (Topics), in the bot's options menu; off by default.
Turning it on checks, and explains what to fix if any check fails:

1. The bot is linked to a group.
2. The group is a supergroup with topics enabled.
3. The bot is an admin with permission to manage topics. Admin status also lets
   it see messages that are not replies.

While topics are on, the reply-thread options have no effect. Turning topics off
restores the old behaviour and keeps the saved topic links.

### What operators see

```
Supergroup
├─ Anna K.          one person, one topic
│    Bot:  Hi, where is my order?
│    Oleg: ! Masha, did we ship this?   <- internal
│    Oleg: Shipped yesterday!           -> Anna
├─ Ivan P.
└─ Returns policy   created by the team: nothing is relayed
```

### Person to operators

- The first message creates a topic named after the person (Telegram limit: 128 characters). Later messages go to the same topic.
- Messages are copied, not forwarded, since the topic already shows who wrote. **[call]**
- With "Данные пользователя" on, the info line appears once, when the topic is created. **[call]**
- Tags are appended as they are today.
- Bans, antiflood, autoreply, mailing and counters work as today.
- If the topic was deleted, create a new one and deliver the message there.
- If the topic was closed, reopen it and deliver the message. **[call]**
- If topics are unavailable (rights removed, topics disabled), deliver to the
  group the old way, where operators use "reply". Post a notice in the group at
  most once a day explaining what to fix. **[call]**

### Operators to person

| Message in a person's topic | Result |
|---|---|
| Starts with `!` (text or caption) | Internal. Not sent. |
| `/ban`, `/unban`, `/tag` (also `/ban@botname`) | Runs for this person; no reply needed |
| Service message (topic renamed, pinned and so on) | Ignored |
| Anything else, including a reply to a colleague | Sent to the person |

- `!` counts only as the first character. There is no way to send a person a message that begins with `!`. **[call]**
- Reply-to-send also works for messages relayed the old way in the General
  topic, both from before the switch and during a fallback. `!` is respected there too.
- Other topics, including those belonging to another bot in the group, are ignored.
- Anonymous admins can answer like any other operator.
- If delivery fails, the bot says so in the topic.
- Round video messages are relayed in both directions; today they are silently ignored. **[call]**
- If an operator sends a type the bot cannot relay, it says so in the topic. **[call]**

**Albums.** Telegram delivers an album as separate messages and puts the caption
on only one. If any part has a caption starting with `!`, the whole album is
internal. Hold the parts briefly and decide once. Parts can reach different
server containers, so coordinate through Redis.

**Edits.** The rule applies to the edited text. **[call]**

- Sent message, edited normally: the person's copy is updated, as today.
- Sent message, edited to start with `!`: delete the person's copy. If Telegram refuses, say so in the topic.
- Internal comment, edited but still starting with `!`: nothing happens.
- Internal comment with the `!` removed: sent to the person.

### Data

A new table links a bot, group and person to a topic:

- bot, group chat, person's Telegram ID, topic ID, closed flag
- unique by (bot, group, person) and by (bot, group, topic)
- removed with the bot or the group record

Names are not stored. If a bot moves to another group, people get new topics
there; moving back restores the old ones. "Выйти из всех чатов" deletes the group
records, so topic links are lost with them.

Two web server containers can handle one person's first messages at the same
time. Topic creation needs a Redis lock per bot, group and person, so that only
one topic is created.

### Privacy text

`/security_policy` says IDs are only cached temporarily. With topics on, that is
untrue. For those bots it must say that operators see the person's name, and that
their Telegram ID is stored permanently to keep the conversation together. Bots
without topics keep the current text. Update ru, en, uk and zh.

### Documentation

Add a topics section to `docs/source/options.rst`: setup, `!`, discussion topics and the privacy change.

## Testing

The repository has no tests, so stage 1 begins with tests that describe current behaviour.

- **Stage 1:** relay in private chats, groups and reply threads; bans, tags,
  edits, autoreply, languages, menus and access checks.
- **Stage 2:** every rule above, especially `!`, albums, edits, concurrent first messages and fallback.
- **Live check for each stage:** a separate test Zhugram bot, feedback bot and
  supergroup. Confirm Telegram's actual errors for deleted and closed topics
  before writing code that depends on them.

## Release

1. Back up Postgres, then release stage 1. It has no database changes, so rolling back means redeploying the old image.
2. Run stage 1 on real bots before releasing stage 2.
3. Release stage 2. Its database changes only add things, and topics stay off until an owner turns them on.

## Left to the builder

File layout, handler organisation, lock and album timing, exact wording, and the test framework.
