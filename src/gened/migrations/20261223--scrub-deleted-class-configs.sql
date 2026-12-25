-- SPDX-FileCopyrightText: 2026 Mark Liffiton <liffiton@gmail.com>
--
-- SPDX-License-Identifier: AGPL-3.0-only

-- Clear config items of previously-deleted classes, as names and configs may
-- contain personal information.  Class deletion used to clear only contexts,
-- leaving others (e.g., tutors) in place.  This cannot be undone.
-- Deleted classes are renamed and have no row in classes_lti or classes_user;
-- checking all three avoids matching an active class named '[deleted]'.

BEGIN;

UPDATE config_items
SET name = '[deleted]' || id,
    config = '{}'
WHERE class_id IN (
    SELECT id FROM classes
    WHERE name = '[deleted]'
      AND id NOT IN (SELECT class_id FROM classes_lti)
      AND id NOT IN (SELECT class_id FROM classes_user)
);

COMMIT;

-- Purge the removed text from the database file's free pages.
VACUUM;
