-- Derived, disposable index. All paper numbers refer to the pinned source rowid.
CREATE TABLE identity(sid TEXT NOT NULL UNIQUE, name TEXT NOT NULL);
CREATE TABLE spelling(person INTEGER NOT NULL, name TEXT NOT NULL, folded TEXT NOT NULL,
                      PRIMARY KEY(person,name)) WITHOUT ROWID;
CREATE TABLE signature(person INTEGER NOT NULL, paper_id INTEGER NOT NULL);
CREATE TABLE pair(a INTEGER NOT NULL,b INTEGER NOT NULL, year INTEGER NOT NULL, paper_id INTEGER NOT NULL);
CREATE TABLE release_info(report TEXT NOT NULL, people INTEGER NOT NULL);
