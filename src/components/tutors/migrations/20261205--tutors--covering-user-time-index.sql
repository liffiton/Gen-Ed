-- SPDX-FileCopyrightText: 2026 Mark Liffiton <liffiton@gmail.com>
--
-- SPDX-License-Identifier: AGPL-3.0-only

BEGIN;

DROP INDEX IF EXISTS chats_by_user;
CREATE INDEX IF NOT EXISTS chats_by_user_time ON chats(user_id, chat_started);

COMMIT;
