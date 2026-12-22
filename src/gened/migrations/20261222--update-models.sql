-- SPDX-FileCopyrightText: 2026 Mark Liffiton <liffiton@gmail.com>
--
-- SPDX-License-Identifier: AGPL-3.0-only

PRAGMA foreign_keys = OFF;

BEGIN;

INSERT OR IGNORE INTO models(provider_id, shortname, model, default_params, active, owner_id) VALUES
    ((SELECT id FROM llm_providers WHERE name='Google'), 'Gemini 3.5 Flash-Lite', 'gemini-3.5-flash-lite', '{"reasoning_effort": "medium"}', true, NULL),
    ((SELECT id FROM llm_providers WHERE name='Google'), 'Gemini Helium', 'gemini-helium', '{"reasoning_effort": "low"}', true, NULL)
;

UPDATE models SET active=false WHERE model IN ('gemini-3.6-flash', 'gemini-4-hydrogen');

COMMIT;

PRAGMA foreign_keys = ON;
