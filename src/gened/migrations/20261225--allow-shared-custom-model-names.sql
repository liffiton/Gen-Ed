-- SPDX-FileCopyrightText: 2026 Mark Liffiton <liffiton@gmail.com>
--
-- SPDX-License-Identifier: AGPL-3.0-only

-- Allow different users to have custom models with the same name by replacing
-- the UNIQUE constraint on models.shortname with one index for each user's
-- models and one for system models.

PRAGMA foreign_keys = OFF;

BEGIN;

CREATE TABLE __new_models (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    provider_id     INTEGER NOT NULL,
    shortname       TEXT NOT NULL,  -- unique per owner and among system models (see indexes below)
    model           TEXT NOT NULL,
    custom_endpoint TEXT,  -- can be null to use default from providers table
    default_params  TEXT NOT NULL DEFAULT '{}',
    active          BOOLEAN NOT NULL CHECK (active IN (0,1)),
    owner_id        INTEGER,  -- leave NULL for system-owned/scoped models
    scope           TEXT GENERATED ALWAYS AS (IIF(owner_id IS NULL, 'system', 'user')) VIRTUAL,
    FOREIGN KEY(provider_id) REFERENCES llm_providers(id),
    FOREIGN KEY(owner_id) REFERENCES users(id) ON DELETE CASCADE
);

INSERT INTO __new_models (id, provider_id, shortname, model, custom_endpoint, default_params, active, owner_id)
    SELECT id, provider_id, shortname, model, custom_endpoint, default_params, active, owner_id
    FROM models;

DROP INDEX IF EXISTS models_by_shortname_owner;

DROP TABLE models;

ALTER TABLE __new_models RENAME TO models;

CREATE UNIQUE INDEX models_by_shortname_owner ON models(shortname, owner_id);
-- NULL owner_ids are all distinct in the index above, so system model names need their own.
CREATE UNIQUE INDEX models_by_shortname_system ON models(shortname) WHERE owner_id IS NULL;

COMMIT;

PRAGMA foreign_keys = ON;
