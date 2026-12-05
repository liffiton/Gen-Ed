-- SPDX-FileCopyrightText: 2025 Mark Liffiton <liffiton@gmail.com>
--
-- SPDX-License-Identifier: AGPL-3.0-only

-- Code queries reference context strings, so drop the queries table before the
-- context strings table to avoid a dangling foreign key.
DROP TABLE IF EXISTS code_queries;
DROP TABLE IF EXISTS context_strings;

-- Context strings are recorded for deduplication of rendered prompt strings.
CREATE TABLE context_strings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ctx_str TEXT NOT NULL UNIQUE
);

CREATE TABLE code_queries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    query_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
    context_name TEXT,
    context_string_id INTEGER,
    code TEXT,
    error TEXT,
    issue TEXT NOT NULL,
    response_json TEXT,
    response_text TEXT,
    helpful BOOLEAN CHECK (helpful in (0, 1)),
    helpful_emoji TEXT GENERATED ALWAYS AS (CASE helpful WHEN 1 THEN '✅' WHEN 0 THEN '❌' ELSE '' END) VIRTUAL,
    user_id INTEGER NOT NULL,
    role_id INTEGER,
    FOREIGN KEY(user_id) REFERENCES users(id),
    FOREIGN KEY(role_id) REFERENCES roles(id),
    FOREIGN KEY(context_string_id) REFERENCES context_strings(id)
);
CREATE INDEX code_queries_by_user_time ON code_queries(user_id, query_time);
CREATE INDEX code_queries_by_role ON code_queries(role_id);
CREATE INDEX code_queries_by_context_string ON code_queries(context_string_id) WHERE context_string_id IS NOT NULL;
