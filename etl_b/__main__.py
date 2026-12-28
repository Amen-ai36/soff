"""命令行入口。用法见 etl_b/README.md。"""
import argparse
import hashlib
import json
import logging
import sys
from pathlib import Path

from .config import Config, ConfigError
from .governance import GovernanceError, merge_works, redirect_target, split_work, undo_merge
from .obs import ObsError, client_from_config, upload_task_artifacts
from .pipeline import approve_title, public_works
from .sources import SourceError
from .store import connect
from .tasks import Scheduler, TaskError


def main(argv=None):
    parser = argparse.ArgumentParser(prog="etl_b")
    parser.add_argument("--db")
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
    merge = sub.add_parser("merge")
    merge.add_argument("survivor_id"); merge.add_argument("merged_id")
    merge.add_argument("operator"); merge.add_argument("reason")
    undo = sub.add_parser("undo-merge")
    undo.add_argument("merge_id", type=int); undo.add_argument("operator"); undo.add_argument("reason")
    split = sub.add_parser("split")
    split.add_argument("work_id"); split.add_argument("operator"); split.add_argument("reason")
    split.add_argument("--record", action="append", nargs=2, metavar=("SOURCE", "SOURCE_RECORD_ID"),
                       required=True)
    sub.add_parser("redirect").add_argument("work_id")
    obs_upload = sub.add_parser("obs-upload")
    obs_upload.add_argument("task_id")
    obs_upload.add_argument("--raw", action="store_true")
    obs_upload.add_argument("--batches", action="store_true")
    obs_upload.add_argument("--backup", action="store_true")
    obs_get = sub.add_parser("obs-get")
    obs_get.add_argument("key"); obs_get.add_argument("out_file")
    args = parser.parse_args(argv)
    try:
        config = Config.from_env()
    except ConfigError as exc:
        print(json.dumps({"error": "CONFIG_INVALID", "message": str(exc)}, ensure_ascii=False))
        return 2
    logging.basicConfig(level=getattr(logging, config.log_level),
                        format="%(asctime)s %(levelname)s %(message)s")
    db_path = args.db or config.etl_db_path
    scheduler = Scheduler(db_path, group=config.app_group)
    try:
        if args.cmd == "create":
            out = {"task_id": scheduler.create(args.account, args.manifest, request_key=args.key,
                                               batch_size=args.batch_size, previous_task_id=args.previous,
                                               config=config)}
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
        elif args.cmd == "merge":
            out = {"merge_id": merge_works(scheduler.conn, args.survivor_id, args.merged_id,
                                           args.operator, args.reason)}
        elif args.cmd == "undo-merge":
            undo_merge(scheduler.conn, args.merge_id, args.operator, args.reason)
            out = {"ok": True}
        elif args.cmd == "split":
            out = {"new_work_id": split_work(scheduler.conn, args.work_id, args.record,
                                             args.operator, args.reason)}
        elif args.cmd == "redirect":
            out = {"work_id": args.work_id, "target": redirect_target(scheduler.conn, args.work_id)}
        elif args.cmd == "obs-upload":
            client = client_from_config(config)
            raw = args.raw or not (args.raw or args.batches or args.backup)
            batches = args.batches or not (args.raw or args.batches or args.backup)
            out = upload_task_artifacts(scheduler, args.task_id, client, raw=raw, batches=batches,
                                        backup=args.backup, group=config.app_group)
        elif args.cmd == "obs-get":
            client = client_from_config(config)
            data = client.get_object(args.key)
            Path(args.out_file).write_bytes(data)
            out = {"key": args.key, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
        else:
            conn = connect(db_path)
            rows = conn.execute("SELECT simulated, COUNT(*) c FROM work WHERE active=1 GROUP BY simulated").fetchall()
            out = {"canonical": {("simulated" if r["simulated"] else "real"): r["c"] for r in rows},
                   "open_reviews": conn.execute("SELECT COUNT(*) FROM review WHERE status='open'").fetchone()[0],
                   "quarantine": conn.execute("SELECT COUNT(*) FROM quarantine").fetchone()[0],
                   "watermarks": scheduler.watermarks(),
                   "sample": public_works(conn, limit=3)}
    except (TaskError, SourceError, GovernanceError, ObsError) as exc:
        print(json.dumps({"error": getattr(exc, "code", "ERROR"), "message": str(exc)}, ensure_ascii=False))
        return 1
    print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
