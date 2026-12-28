"""Drive the running local n8n workflow and verify the recorded action attempts."""

import http.client
import json
import time

import psycopg


CASES = {
    "normal": [("ingest", 1, "succeeded"), ("generate", 1, "succeeded"),
               ("publish", 1, "succeeded")],
    "transient": [("ingest", 1, "succeeded"), ("generate", 1, "transient"),
                  ("generate", 2, "succeeded"), ("publish", 1, "succeeded")],
    "contract": [("ingest", 1, "succeeded"), ("generate", 1, "contract")],
    "silent": [("ingest", 1, "succeeded"), ("generate", 1, "succeeded"),
               ("publish", 1, "succeeded")],
}


def request(scenario):
    client = http.client.HTTPConnection("127.0.0.1", 15678, timeout=10)
    try:
        client.request("POST", "/webhook/cadence-prototype", json.dumps({"scenario": scenario}),
                       {"Content-Type": "application/json"})
        response = client.getresponse()
        if response.status >= 300:
            raise RuntimeError(f"n8n webhook returned {response.status}: {response.read()[:500]!r}")
    finally:
        client.close()


def main():
    with psycopg.connect(host="127.0.0.1", port=15432, dbname="postgres",
                         user="postgres", password="cadence-disposable-local",
                         autocommit=True) as db:
        for scenario, expected in CASES.items():
            existing = {row[0] for row in db.execute("SELECT DISTINCT run_id FROM steps")}
            request(scenario)
            deadline = time.monotonic() + 85
            rows = []
            while time.monotonic() < deadline:
                rows = db.execute("""
                    SELECT run_id, step, attempt, status, acknowledged FROM steps
                    WHERE scenario = %s AND NOT (run_id = ANY(%s))
                    ORDER BY CASE step WHEN 'ingest' THEN 1 WHEN 'generate' THEN 2 ELSE 3 END,
                             attempt
                    """, (scenario, list(existing))).fetchall()
                attempts_match = [row[1:4] for row in rows] == expected
                callbacks_match = all(
                    row[4] is (None if scenario == "silent" and row[1] == "generate" else True)
                    for row in rows
                )
                if len({row[0] for row in rows}) == 1 and attempts_match and callbacks_match:
                    break
                time.sleep(0.25)
            else:
                raise AssertionError(f"{scenario}: expected {expected!r}, saw {rows!r}")
            if scenario != "contract":
                generated, published = db.execute("""
                    SELECT
                        max(artifact) FILTER (WHERE step='generate'),
                        max(artifact) FILTER (WHERE step='publish')
                    FROM steps WHERE run_id=%s
                    """, (rows[0][0],)).fetchone()
                assert generated and generated == published, "Published artifact differs from generation"
            print(f"{scenario}: {rows[0][0]} {expected}", flush=True)


if __name__ == "__main__":
    main()
