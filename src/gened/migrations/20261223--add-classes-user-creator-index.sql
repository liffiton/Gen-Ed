-- SPDX-FileCopyrightText: 2026 Mark Liffiton <liffiton@gmail.com>
--
-- SPDX-License-Identifier: AGPL-3.0-only

BEGIN;

CREATE INDEX IF NOT EXISTS classes_user_by_creator_created ON classes_user(creator_user_id, created);

COMMIT;
