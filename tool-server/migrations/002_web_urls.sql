-- Addresses web_search returned in each run. web_fetch opens nothing else.
CREATE TABLE web_urls (
    run_id  UUID NOT NULL,
    url     TEXT NOT NULL,
    PRIMARY KEY (run_id, url)
);
