-- upgrade --
ALTER TABLE "bot" ADD "enable_topics" BOOL NOT NULL  DEFAULT False;
CREATE TABLE IF NOT EXISTS "person_topic" (
    "id" BIGSERIAL NOT NULL PRIMARY KEY,
    "telegram_id" BIGINT NOT NULL,
    "thread_id" BIGINT NOT NULL,
    "is_closed" BOOL NOT NULL  DEFAULT False,
    "bot_id" INT NOT NULL REFERENCES "bot" ("id") ON DELETE CASCADE,
    "group_chat_id" INT NOT NULL REFERENCES "group_chat" ("id") ON DELETE CASCADE,
    CONSTRAINT "uid_person_topic_telegram_id" UNIQUE ("bot_id", "group_chat_id", "telegram_id"),
    CONSTRAINT "uid_person_topic_thread_id" UNIQUE ("bot_id", "group_chat_id", "thread_id")
);;
-- downgrade --
ALTER TABLE "bot" DROP COLUMN "enable_topics";
DROP TABLE IF EXISTS "person_topic";
