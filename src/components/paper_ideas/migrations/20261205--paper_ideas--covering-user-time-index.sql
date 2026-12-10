-- SPDX-FileCopyrightText: 2026 Mark Liffiton <liffiton@gmail.com>
--
-- SPDX-License-Identifier: AGPL-3.0-only

BEGIN;

DROP INDEX IF EXISTS paper_ideas_queries_by_user;
CREATE INDEX IF NOT EXISTS paper_ideas_queries_by_user_time ON paper_ideas_queries(user_id, query_time);

COMMIT;
