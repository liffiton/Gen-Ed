-- SPDX-FileCopyrightText: 2023 Mark Liffiton <liffiton@gmail.com>
--
-- SPDX-License-Identifier: AGPL-3.0-only

INSERT INTO consumers (id, lti_consumer, lti_secret, llm_api_key, model_id)
VALUES
    (1, 'consumer.domain', 'seecrits1', 'keeeez1', 1),
    (2, 'consumer.otherdomain', 'seecrits2', 'keeeez2', 2);

INSERT INTO classes (id, name, enabled)
VALUES
    (1, 'LERN101', 1),
    (2, 'USER001', 1),
    (3, 'USER002', 1),
    (4, 'USER003', 1),
    (5, 'ADMIN001', 1),
    (6, 'USER101', 1),
    (7, 'USER102', 1),
    (8, 'USER103', 1),
    (9, 'USER104', 1);

INSERT INTO config_items (id, class_id, item_type, name, class_order, available, config)
VALUES
    (1, 1, 'context', 'default', 0, '0001-01-01', '{"name": "default", "details": "**Environment and tools:** Python; C++; OCaml", "guidance": "", "avoid": "sum()\r\neval()\r\nzfill()\r\n+=\r\n"}'),
    (2, 2, 'context', 'default', 0, '0001-01-01', '{"name": "default", "details": "**Environment and tools:** Python", "guidance": "", "avoid": ""}'),
    (3, 3, 'context', 'default', 0, '0001-01-01', '{"name": "default", "details": "**Environment and tools:** Python\n\ndetails3", "guidance": "", "avoid": ""}'),
    (4, 4, 'context', 'default', 0, '0001-01-01', '{"name": "default", "details": "**Environment and tools:** Python", "guidance": "", "avoid": ""}'),
    -- contexts for testuser's class:
    (5, 2, 'context', 'default1', 0, '0001-02-03', '{"name": "default1", "details": "**Environment and tools:** Python1", "guidance": "", "avoid": "avoid1"}'),
    (6, 2, 'context', 'default2', 1, '0004-05-06', '{"name": "default2", "details": "**Environment and tools:** Python2\n\ndetails2", "guidance": "", "avoid": "avoid2"}'),
    (7, 2, 'context', 'default3', 2, '0007-08-09', '{"name": "default3", "details": "**Environment and tools:** Python3", "guidance": "", "avoid": "avoid3"}');

INSERT INTO classes_lti (class_id, lti_consumer_id, lti_context_id)
VALUES
    (1, 1, 'ctx_id');

INSERT INTO users (id, auth_provider, full_name, email, auth_name, is_admin, is_tester, query_tokens)
VALUES
    -- provider 1 = local
    (11, 1, null, null, 'testuser', false, true, 0),  -- testuser
    (12, 1, null, null, 'testadmin', true, true, 0),  -- testadmin
    (13, 1, null, 'instructor@example.com', 'testinstructor', false, true, 0),  -- testinstructor
    (14, 1, null, 'user2@example.com', 'testuser2', false, false, 0),  -- testuser2
    (15, 1, null, 'instructor2@example.com', 'testinstructor2', false, true, 0),  -- testinstructor2
    -- provider 2 = lti
    (21, 2, null, 'ltiuser1@domain.edu', null, false, false, 0),
    (22, 2, null, 'ltiuser2@domain.edu', null, false, false, 0),
    (23, 2, null, 'ltiuser3@domain.edu', null, false, false, 0);

INSERT INTO classes_user (class_id, llm_api_key, link_key, link_reg_expires, link_anon_login, creator_user_id, model_id)
VALUES
    (2, 'nope', 'v1.reg_disabled', '0001-01-01', 0, 11, 1),
    (3, 'nope', 'v1.reg_expired', '2023-01-01', 0, 11, 2),
    (4, 'nope', 'v1.reg_enabled', '9999-12-31', 0, 11, 2),
    (5, 'nope', 'v1.link_id_000', '9999-12-31', 0, 12, 2),  -- 5 is owned/created by testadmin user
    (6, 'nope', 'v2.reg_disabled', '0001-01-01', 0, 15, 1),
    (7, 'nope', 'v2.reg_expired', '2023-01-01', 0, 15, 2),
    (8, 'nope', 'v2.reg_enabled', '9999-12-31', 0, 15, 2),
    (9, 'nope', 'v2.reg_enabled_anon', '9999-12-31', 1, 15, 2);

INSERT INTO auth_local (user_id, username, password)
VALUES
    -- Generate with werkzeug.security.generate_password_hash("password", method)
    -- using a minimal work factor to keep tests fast: method = "pbkdf2:sha256:1" or "scrypt:128:8:1"
    -- testuser:testpassword
    (11, 'testuser', 'pbkdf2:sha256:1$qVyl4w9LOBDX4fCq$683b5cb527919246072d8129dd4d746c512cccb3966d9908a891cb4f8d489ee7'),
    -- testadmin:testadminpassword
    (12, 'testadmin', 'pbkdf2:sha256:1$jsoWasonxA1GWJy9$54a09b6f0dbd1691134f18e971a82391c1fdc244ec9613bb2246b708c522c073'),
    -- testinstructor:testinstructorpassword
    (13, 'testinstructor', 'scrypt:128:8:1$iGdbWJRW2NJIhsTy$9c9180c9e5d424bf4b01c558654f404393ee487c44ce1074ec4f12319945b5e12052e7ae88ce4e48612f793cb4f641edbdf63d05520fc5428815738081007320'),
    -- testuser2:testuser2password
    (14, 'testuser2', 'scrypt:128:8:1$bSwGluXK1dfLNHMm$a0dd01025aec194c59a0f01b4ba7e6dcdf510871b012b73ed42f3b7f3a49fb0b909ea449bc8accd46151a8486b21d2bc23c0bbe83318492f49d8d976fa1d6a0b');

INSERT INTO auth_external (user_id, auth_provider, ext_id)
VALUES
    -- provider 2 = lti
    (21, 2, 'domain.edu_1234_ltiuser1@domain.edu'),
    (22, 2, 'domain.edu_5678_ltiuser2@domain.edu'),
    (23, 2, 'domain.edu_ABCD_ltiuser3@domain.edu');

INSERT INTO roles (id, user_id, class_id, role)
VALUES
    (1, 21, 1, 'student'), -- ltiuser1
    (2, 22, 1, 'student'), -- ltiuser2
    (3, 23, 1, 'instructor'), -- ltiuser3 is an instructor
    -- testuser, testadmin, and testinstructor are in class 2 -- but not testuser2
    (4, 11, 2, 'instructor'), -- testuser created the class
    (5, 12, 2, 'student'), -- testadmin is a student
    (6, 13, 2, 'student'), -- testinstructor is a student
    (7, 11, 3, 'instructor'), -- testuser created the class
    (8, 11, 4, 'instructor'); -- testuser created the class

INSERT INTO context_strings (id, ctx_str)
VALUES (1, 'context 1'), (2, 'context 2');

INSERT INTO code_queries (id, context_name, context_string_id, code, error, issue, response_json, response_text, helpful, user_id, role_id)
VALUES
    (1, 'ctx1', 1, 'code01', 'error01', 'issue01', '{}', '{"main": "response01"}', 0, 21, 1),
    (2, 'ctx2', 2, 'code02', 'error02', 'issue02', '{}', '{"main": "response02"}', 0, 22, 2),
    (3, 'ctx1', 1, 'code03', 'error03', 'issue03', '{}', '{"main": "response03"}', 0, 21, 1),
    (4, 'ctx2', 2, 'code04', 'error04', 'issue04', '{}', '{"main": "response04"}', 0, 23, 3),
    (5, 'ctx1', 1, 'code11', 'error11', 'issue11', '{}', '{"main": "response11"}', 0, 13, 6),
    (6, 'ctx1', 1, 'code12', 'error12', 'issue12', '{}', '{"main": "response12"}', 0, 13, 6),
    (7, 'ctx1', 1, 'code13', 'error13', 'issue13', '{}', '{"main": "response13"}', 0, 13, 6),
    (8, 'ctx1', 1, 'code21', 'error21', 'issue21', '{}', '{"main": "response21"}', 0, 11, 4),  -- testuser
    (9, 'ctx1', 1, 'code22', 'error22', 'issue22', '{}', '{"main": "response22"}', 0, 11, 4),  -- testuser
    -- high ID so new query IDs are known (regardless of number of rows made for testing above
    (100, 'ctx1', 1, 'code101', 'error101', 'issue101', '{}', '{"main": "response101"}', 0, 21, 1);

INSERT INTO demo_links (id, name, is_instructor, enabled, expiration, tokens, uses)
VALUES
    (1, 'test_valid', 0, 1, '2199-12-31', 3, 0),
    (2, 'test_disabled', 0, 0, '2199-12-31', 10, 0),
    (3, 'test_expired', 0, 1, '2000-01-01', 10, 0),
    (4, 'test_instructor', 1, 1, '2199-12-31', 5, 0);

INSERT INTO chats (id, chat_json, user_id, role_id)
VALUES
    (1, '{"topic": "topic1", "context_name": "ctx1", "mode": "inquiry", "messages": [{"role": "user", "content": "user_msg_1"}, {"role": "assistant", "content": "assistant_msg_1"}]}', 11, 4), -- testuser(instructor)
    (2, '{"topic": "topic2", "context_name": "ctx2", "mode": "guided", "messages": [{"role": "user", "content": "user_msg_2"}, {"role": "assistant", "content": "assistant_msg_2"}]}', 12, 5), -- testadmin(student)
    (3, '{"topic": "topic3", "context_name": "ctx3", "mode": "inquiry", "messages": [{"role": "user", "content": "user_msg_3"}, {"role": "assistant", "content": "assistant_msg_3"}]}', 14, NULL); -- testuser2

INSERT INTO experiments(id, name, description)
VALUES
    (1, 'chats_experiment', 'Experimental tutor chats feature.');

INSERT INTO experiment_class(experiment_id, class_id)
VALUES
    (1, 2);  -- experiment active in class 2 (where the test chats are registered (via roles 4, 5))
