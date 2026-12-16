"""Sanitize captured VK wall.get responses into test fixtures.

Usage: python make_fixtures.py CAPTURE.json OUT.json
Accepts {"url","status","json":{"response":...}} or a bare {"response":...}.
"""
import json
import sys

DROP = {"profiles", "groups", "access_key", "hash", "track_code",
        "web_view_token", "reaction_sets", "header"}


def scrub(obj):
    if isinstance(obj, dict):
        return {k: scrub(v) for k, v in obj.items() if k not in DROP}
    if isinstance(obj, list):
        return [scrub(v) for v in obj]
    return obj


def convert(capture: dict) -> dict:
    body = capture.get("json", capture)
    resp = body["response"]
    return {"response": scrub({"items": resp["items"], "next_from": resp.get("next_from")})}


if __name__ == "__main__":
    with open(sys.argv[1], encoding="utf-8") as f:
        out = convert(json.load(f))
    with open(sys.argv[2], "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
