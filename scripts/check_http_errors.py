"""Read EvoLab JSON access lines from stdin. Report a breach of the rolling ten-minute 5xx limit."""
import argparse
from datetime import datetime, timedelta, timezone
import json
import sys


def count_errors(lines, now):
    start = now - timedelta(minutes=10)
    count = 0
    for line in lines:
        try:
            record = json.loads(line)
            if not isinstance(record, dict) or record.get("event") != "http_request":
                continue
            status = record["status"]
            if type(status) is int and 500 <= status <= 599:
                when = datetime.fromisoformat(record["timestamp"])
                if start < when <= now:
                    count += 1
        except (KeyError, TypeError, ValueError):
            # The service journal also contains startup and dependency messages.
            continue
    return count


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--threshold", type=int, default=5, help="Alert when the number of errors exceeds N (default 5)")
    args = parser.parse_args()
    if args.threshold < 0:
        parser.error("The threshold must be zero or greater.")
    count = count_errors(sys.stdin, datetime.now(timezone.utc))
    if count > args.threshold:
        print(f"ALERT: EvoLab returned {count} HTTP 5xx responses in ten minutes (limit {args.threshold}).")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
