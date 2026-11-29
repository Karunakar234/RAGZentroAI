-- V7: query routing (v0.6). Each assistant message records the retrieval plan that produced it
-- (intent, sub-questions, rewrites, chosen strategy, knowledge bases searched), so answers stay
-- explainable and routing can be evaluated after the fact.
ALTER TABLE messages
    ADD COLUMN plan jsonb CHECK (plan IS NULL OR jsonb_typeof(plan) = 'object');
