-- SPDX-FileCopyrightText: 2026 Mark Liffiton <liffiton@gmail.com>
--
-- SPDX-License-Identifier: AGPL-3.0-only

PRAGMA foreign_keys = OFF;

BEGIN;

INSERT OR IGNORE INTO models(provider_id, shortname, model, default_params, active, owner_id) VALUES
    ((SELECT id FROM llm_providers WHERE name='OpenAI'), 'GPT-6.2 Sol', 'gpt-6.2-sol', '{"reasoning_effort": "low"}', true, NULL)
;

INSERT OR IGNORE INTO models(provider_id, shortname, model, default_params, active, owner_id) VALUES
    ((SELECT id FROM llm_providers WHERE name='Google'), 'Gemini 4 Hydrogen', 'gemini-4-hydrogen', '{"reasoning_effort": "low"}', true, NULL)
;

UPDATE models SET active=false WHERE model='gemini-3-flash-preview';

COMMIT;

PRAGMA foreign_keys = ON;
