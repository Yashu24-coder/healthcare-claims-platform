import argparse, json
from . import generate, pipeline

def main():
    ap = argparse.ArgumentParser(description="Healthcare claims platform (local mode)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("generate")
    g.add_argument("--claims", type=int, default=5000)
    g.add_argument("--members", type=int, default=400)
    r = sub.add_parser("run")
    r.add_argument("--claims", type=int, default=5000)
    r.add_argument("--members", type=int, default=400)
    args = ap.parse_args()

    if args.cmd == "generate":
        print(json.dumps(generate.generate("data/raw", args.claims, args.members), indent=2))
    else:
        generate.generate("data/raw", args.claims, args.members)
        print(json.dumps(pipeline.run("data/raw", "data/output"), indent=2))

if __name__ == "__main__":
    main()
