-- SPDX-FileCopyrightText: 2026 Mark Liffiton <liffiton@gmail.com>
--
-- SPDX-License-Identifier: AGPL-3.0-only

BEGIN;

CREATE INDEX IF NOT EXISTS code_queries_by_context_string ON code_queries(context_string_id) WHERE context_string_id IS NOT NULL;

COMMIT;
