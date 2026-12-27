"""python -B -m ops.activity_migration --help. Run only with isolated restored databases."""
import argparse
from pathlib import Path
import sys

from .mapping import prepare, template
from .restore import restore
from .storage import collect, crosswalk, digest, encode, parse, publish, row_id, write, require


def load(path):
    return parse(path.read_bytes())


def run(args):
    if args.command in ("capture","restore-json"):
        require(not args.out.exists(), "destination already exists")
        data = (collect(args.schema) if args.command == "capture" else
                restore(args.input,args.sha256,args.rows,args.schema))
        args.out.mkdir(mode=0o700, exist_ok=False)
        write(args.out/"source.json", data)
        draft = template(data)
        write(args.out/"mapping.template.json", draft)
        _, inventory = prepare(data,draft)
        write(args.out/"inventory.json",inventory)
        return dict(sourceHash=digest(data),counts=inventory["sourceCounts"])
    if args.command == "crosswalk":
        write(args.out,crosswalk(args.schema,args.row,args.project,args.successor))
        return dict(linked=1)
    source = load(args.snapshot/"source.json")
    require(digest(source) == load(args.snapshot/"inventory.json")["sourceHash"], "damaged snapshot")
    if args.command == "extract":
        selected = [(k,r) for k,rows in source["tables"].items() for r in rows if row_id(k,r) == args.row]
        require(len(selected) == 1, "unknown archive key")
        table, row = selected[0]
        write(args.out,dict(sourceHash=digest(source),sha256=args.row,table=table,row=row))
        return dict(extracted=1)
    mapping = load(args.mapping)
    tables, report = prepare(source,mapping)
    result = dict(ready=report["ready"],receipt=report["receipt"],issues=len(report["issues"]),
                  sourceCounts=report["sourceCounts"],targetCounts=report["targetCounts"])
    if args.command == "preflight":
        write(args.report,report)
    else:
        result["result"] = publish(args.schema,source,mapping,tables,report,args.expect,
                                   verify=args.command == "verify")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    restore_parser = commands.add_parser("restore-json")
    restore_parser.add_argument("--schema",required=True)
    restore_parser.add_argument("--input",type=Path,required=True)
    restore_parser.add_argument("--out",type=Path,required=True)
    restore_parser.add_argument("--sha256",required=True)
    restore_parser.add_argument("--rows",type=int,required=True)
    link = commands.add_parser("crosswalk")
    for field in ("schema","project","row","successor"):
        link.add_argument("--"+field,required=True)
    link.add_argument("--out",type=Path,required=True)
    for name in ("capture","extract","preflight","apply","verify"):
        cmd = commands.add_parser(name)
        if name in ("capture","apply","verify"):
            cmd.add_argument("--schema",required=True)
        if name != "capture":
            cmd.add_argument("--snapshot",type=Path,required=True)
        if name in ("capture","extract"):
            cmd.add_argument("--out",type=Path,required=True)
        else:
            cmd.add_argument("--mapping",type=Path,required=True)
        if name == "extract":
            cmd.add_argument("--row",required=True)
        if name == "preflight":
            cmd.add_argument("--report",type=Path,required=True)
        if name in ("apply","verify"):
            cmd.add_argument("--expect",required=True)
    args = parser.parse_args()
    try:
        result = run(args)
    except Exception:
        # No driver details, JSON fields, local paths or credentials on stdout/stderr.
        sys.exit("Offline migration stopped at " + args.command +
                 ". Check schema, snapshot, decisions, receipt and target integrity. Verify before retrying.")
    print(encode(result))
    return 0 if result.get("ready",True) else 2


if __name__ == "__main__":
    sys.exit(main())
