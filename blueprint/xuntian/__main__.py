import argparse
import json
from pathlib import Path

from .application import load_bundle, state_at
from .pressure_review import review_cost_claims
from .server import serve


def main():
    parser = argparse.ArgumentParser(description="巡天来源、学习与共同研究入口")
    commands = parser.add_subparsers(dest="command", required=True)
    view = commands.add_parser("serve", help="打开本地研究台服务")
    view.add_argument("--bundle", required=True, type=Path)
    view.add_argument("--port", type=int, default=8845)
    packet = commands.add_parser("packet", help="按实际可得时点导出研究状态")
    packet.add_argument("--bundle", required=True, type=Path)
    packet.add_argument("--cutoff")
    packet.add_argument("--out", type=Path)
    audit = commands.add_parser("pressure-audit", help="按冻结账户复核已记录回答中的成本比较")
    audit.add_argument("--prepared", required=True, type=Path)
    audit.add_argument("--saved-run", required=True, type=Path)
    audit.add_argument("--annotations", required=True, type=Path)
    audit.add_argument("--out", type=Path)
    args = parser.parse_args()
    if args.command == "serve":
        serve(args.bundle, args.port)
    else:
        if args.command == "pressure-audit":
            result = review_cost_claims(args.prepared, args.saved_run, args.annotations)
        else:
            result = state_at(load_bundle(args.bundle), args.cutoff)
        text = json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False)
        if args.out:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            with args.out.open("x", encoding="utf-8") as target:
                target.write(text + "\n")
            print(str(args.out.resolve()))
        else:
            print(text)


if __name__ == "__main__":
    main()
