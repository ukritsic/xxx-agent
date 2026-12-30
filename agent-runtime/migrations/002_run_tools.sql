-- The tools the user was allowed to use when they asked, taken from their OpenID token.
-- The worker has no user token, so the run carries the grant.
ALTER TABLE runs ADD COLUMN tools TEXT[] NOT NULL DEFAULT '{}';
