-- SPDX-FileCopyrightText: 2026 Mark Liffiton <liffiton@gmail.com>
--
-- SPDX-License-Identifier: AGPL-3.0-only

BEGIN;

DROP INDEX IF EXISTS code_queries_by_user;
CREATE INDEX IF NOT EXISTS code_queries_by_user_time ON code_queries(user_id, query_time);

COMMIT;
