-- SPDX-FileCopyrightText: 2026 Mark Liffiton <liffiton@gmail.com>
--
-- SPDX-License-Identifier: AGPL-3.0-only

-- Remove LLM response text from previously-deleted queries, as it may quote or
-- describe the deleted user's input.  This cannot be undone.
-- The keys in response_text are kept to record each query's outcome.

BEGIN;

UPDATE code_queries
SET response_json = NULL,
    response_text = CASE
        WHEN json_valid(response_text)
        THEN (SELECT json_group_object(key, '[deleted]') FROM json_each(response_text))
    END
WHERE user_id = -1;

COMMIT;

-- Purge the removed text from the database file's free pages.
VACUUM;
