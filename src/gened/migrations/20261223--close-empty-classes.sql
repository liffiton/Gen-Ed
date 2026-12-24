-- SPDX-FileCopyrightText: 2026 Mark Liffiton <liffiton@gmail.com>
--
-- SPDX-License-Identifier: AGPL-3.0-only

-- Close classes whose users have all been deleted.  Deleting a class's last
-- user now closes the class (see close_class() in data_deletion.py), but
-- classes emptied before that change kept their names, materials, and links.
-- This cannot be undone.
-- Classes with no roles at all never had any users, so they are left alone.

BEGIN;

CREATE TEMP TABLE _empty_classes AS
    SELECT DISTINCT class_id
    FROM roles
    WHERE class_id NOT IN (SELECT class_id FROM roles WHERE user_id != -1);

UPDATE config_items
SET name = '[deleted]' || id,
    config = '{}'
WHERE class_id IN (SELECT class_id FROM _empty_classes);

UPDATE classes
SET name = '[deleted]',
    enabled = 0
WHERE id IN (SELECT class_id FROM _empty_classes);

DELETE FROM classes_lti WHERE class_id IN (SELECT class_id FROM _empty_classes);
DELETE FROM classes_user WHERE class_id IN (SELECT class_id FROM _empty_classes);

DROP TABLE _empty_classes;

COMMIT;

-- Purge the removed text from the database file's free pages.
VACUUM;
