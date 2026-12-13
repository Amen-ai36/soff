"""命令行入口。用法见 etl_b/README.md。"""
import argparse
import json
import sys

from .pipeline import approve_title, public_works
from .sources import SourceError
from .store import connect
from .tasks import Scheduler, TaskError


def main(argv=None):
    parser = argparse.ArgumentParser(prog="etl_b")
    parser.add_argument("--db", required=True)
    sub = parser.add_subparsers(dest="cmd", required=True)
    create = sub.add_parser("create")
    create.add_argument("manifest")
    create.add_argument("--key", required=True)
    create.add_argument("--account", default="admin")
    create.add_argument("--batch-size", type=int, default=100)
    create.add_argument("--previous")
    for name in ("run", "stop", "retry", "status"):
        sub.add_parser(name).add_argument("task_id")
    run = sub.choices["run"]
    run.add_argument("--stop-after-batches", type=int)
    sub.add_parser("report")
    approve = sub.add_parser("approve-title")
    approve.add_argument("work_id"); approve.add_argument("title")
    approve.add_argument("operator"); approve.add_argument("reason")
    args = parser.parse_args(argv)
    scheduler = Scheduler(args.db)
    try:
        if args.cmd == "create":
            out = {"task_id": scheduler.create(args.account, args.manifest, request_key=args.key,
                                               batch_size=args.batch_size, previous_task_id=args.previous)}
        elif args.cmd == "run":
            claimed = scheduler.claim()
            out = {"claimed": claimed is not None}
            if claimed:
                out["result"] = scheduler.run_task(*claimed, stop_after_batches=args.stop_after_batches)
            out["task"] = scheduler.get(claimed[0])["status"] if claimed else None
        elif args.cmd == "stop":
            out = {"status": scheduler.stop(args.task_id)}
        elif args.cmd == "retry":
            out = {"attempt": scheduler.retry(args.task_id)}
        elif args.cmd == "status":
            out = scheduler.get(args.task_id)
        elif args.cmd == "approve-title":
            approve_title(scheduler.conn, args.work_id, args.title, args.operator, args.reason)
            out = {"ok": True}
        else:
            conn = connect(args.db)
            rows = conn.execute("SELECT simulated, COUNT(*) c FROM work WHERE active=1 GROUP BY simulated").fetchall()
            out = {"canonical": {("simulated" if r["simulated"] else "real"): r["c"] for r in rows},
                   "open_reviews": conn.execute("SELECT COUNT(*) FROM review WHERE status='open'").fetchone()[0],
                   "quarantine": conn.execute("SELECT COUNT(*) FROM quarantine").fetchone()[0],
                   "sample": public_works(conn)[:3]}
    except (TaskError, SourceError) as exc:
        print(json.dumps({"error": getattr(exc, "code", "ERROR"), "message": str(exc)}, ensure_ascii=False))
        return 1
    print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
