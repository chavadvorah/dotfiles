-- Each check inserts a truth value into a table that only accepts true (1):
-- a false check fails the insert, and sqlite3 -bail stops with an error.
CREATE TEMP TABLE checks (ok INTEGER NOT NULL CHECK (ok = 1));

INSERT INTO checks SELECT count(*) = 2 FROM users;
INSERT INTO checks SELECT count(*) = 1 FROM users WHERE name = 'Ada';
INSERT INTO checks SELECT created_at LIKE '____-__-__T__:__:__Z' FROM users WHERE name = 'Ada';
