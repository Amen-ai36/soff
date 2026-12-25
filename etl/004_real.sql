-- Standalone DBLP catalog only. Build the search indexes after ingest.
CREATE TABLE paper(work_id TEXT UNIQUE, external_id TEXT UNIQUE, doi TEXT UNIQUE,
                   title TEXT, folded TEXT, year INTEGER, authors TEXT);
CREATE TABLE real_release(report TEXT NOT NULL);
