-- SPDX-FileCopyrightText: 2026 Mark Liffiton <liffiton@gmail.com>
--
-- SPDX-License-Identifier: AGPL-3.0-only

BEGIN;

CREATE INDEX IF NOT EXISTS roles_by_user_created ON roles(user_id, created);

COMMIT;
