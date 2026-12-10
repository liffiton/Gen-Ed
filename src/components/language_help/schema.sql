-- SPDX-FileCopyrightText: 2024 Mark Liffiton <liffiton@gmail.com>
--
-- SPDX-License-Identifier: AGPL-3.0-only

DROP TABLE IF EXISTS language_help_queries;

CREATE TABLE language_help_queries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    query_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
    writing TEXT,
    response_json TEXT,
    response_text TEXT,
    user_id INTEGER NOT NULL,
    role_id INTEGER,
    FOREIGN KEY(user_id) REFERENCES users(id),
    FOREIGN KEY(role_id) REFERENCES roles(id)
);

CREATE INDEX language_help_queries_by_user_time ON language_help_queries(user_id, query_time);
CREATE INDEX language_help_queries_by_role ON language_help_queries(role_id);
