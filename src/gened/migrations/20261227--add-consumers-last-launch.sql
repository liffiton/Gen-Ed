-- SPDX-FileCopyrightText: 2026 Mark Liffiton <liffiton@gmail.com>
--
-- SPDX-License-Identifier: AGPL-3.0-only

-- Record when each LTI consumer was last used.

BEGIN;

ALTER TABLE consumers ADD COLUMN last_launch DATETIME;  -- time of the last successful LTI launch; NULL if none recorded

COMMIT;
