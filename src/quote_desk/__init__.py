import argparse


def main() -> None:
    """Command-line entry point: `uv run quote-desk <command>`."""
    parser = argparse.ArgumentParser(prog="quote-desk")
    commands = parser.add_subparsers(dest="command", required=True)

    # Generate
    commands.add_parser("fetch-commodities", help="download real metal prices (one-time)")
    commands.add_parser("fetch-series", help="download the real FRED series (one-time, key)")
    gen = commands.add_parser("generate", help="build data/generated/erp.sqlite")
    chk = commands.add_parser("check-generator", help="eval: how learnable is the cost data")
    for sub in (gen, chk):
        sub.add_argument(
            "--seed", type=int, default=None, help="random seed (default: config.SEED)"
        )
        sub.add_argument("--jobs", type=int, default=3600, help="number of historical quotes")
    world = commands.add_parser(
        "check-world", help="eval: suppliers, POs and shop vs the pre-registered bands"
    )
    world.add_argument(
        "--seed", type=int, action="append", help="seed (repeatable; default 42 7 2026)"
    )

    # Foundation
    source_help = "folder of CSVs, a .csv file, or a SQLite file"
    prof = commands.add_parser("profile", help="profile any data source (no contract needed)")
    prof.add_argument("--source", required=True, help=source_help)
    prof.add_argument("--out", help="output folder (default: data/generated/<source name>)")
    draft = commands.add_parser("draft-contract", help="guess a contract from the data")
    draft.add_argument("--source", required=True, help=source_help)
    draft.add_argument("--out", help="output .py file")
    cln = commands.add_parser(
        "clean", help="Foundation: clean and report (default: the Lakeshore ERP)"
    )
    cln.add_argument("--source", help=source_help + " (default: the Lakeshore ERP)")
    cln.add_argument("--contract", help="reviewed contract .py file (it is run as Python)")
    cln.add_argument("--out", help="output folder")
    cln.add_argument("--demo", action="store_true", help="clean the field-service sample")

    # Forge
    commands.add_parser("forge-train", help="backtest, train and save the champion cost model")
    commands.add_parser("forge-backtest", help="print the pre-registered backtest")
    commands.add_parser("forge-oracle", help="eval: model vs the generator's oracles")
    commands.add_parser("onboard-quebec", help="eval: onboard the acquired plant's workbook")
    commands.add_parser("eval-intake", help="eval: rules vs Claude on generated RFQ emails")
    commands.add_parser("eval-foundation", help="eval: Foundation per error kind vs the ledger")

    # Workforce
    rep = commands.add_parser("reprice", help="re-check open quotes after a copper move")
    rep.add_argument("--copper", type=float, required=True, help="percent change, e.g. 12")

    # App
    commands.add_parser("serve", help="run the web app and API (http://127.0.0.1:8000)")
    args = parser.parse_args()

    # Imports live inside each branch so a command only loads what it needs.
    if args.command == "fetch-commodities":
        from quote_desk.generate.fetch_commodities import fetch

        fetch()
    elif args.command == "fetch-series":
        from quote_desk.generate.fetch_series import fetch as fetch_series

        fetch_series()
    elif args.command in ("generate", "check-generator"):
        from quote_desk import config

        seed = config.SEED if args.seed is None else args.seed
        if args.command == "generate":
            from quote_desk.generate.synth_erp import generate

            generate(seed=seed, n_jobs=args.jobs)
        else:
            from quote_desk.generate.learnability import check

            check(seed=seed, n_jobs=args.jobs)
    elif args.command == "check-world":
        from quote_desk.generate import world_check

        world_check.check(tuple(args.seed) if args.seed else world_check.SEEDS)
    elif args.command == "eval-foundation":
        from quote_desk.evals.foundation_ledger import evaluate

        evaluate()
    elif args.command == "profile":
        from quote_desk.foundation.cli import profile_command

        profile_command(args.source, args.out)
    elif args.command == "draft-contract":
        from quote_desk.foundation.cli import draft_command

        draft_command(args.source, args.out)
    elif args.command == "clean":
        from quote_desk.foundation.cli import clean_command

        clean_command(args.source, args.contract, args.out, args.demo)
    elif args.command == "forge-train":
        from quote_desk.forge.registry import train_and_save

        folder = train_and_save()
        print((folder / "model_card.md").read_text(encoding="utf-8"))
        print(f"Saved {folder} (now the champion)")
    elif args.command == "forge-backtest":
        import json

        from quote_desk.forge.backtest import backtest
        from quote_desk.forge.registry import load_planning
        from quote_desk.foundation.read import cost_history

        _, summary = backtest(cost_history(), load_planning())
        print(json.dumps(summary, indent=2, default=float))
    elif args.command == "eval-intake":
        from quote_desk.evals.intake_eval import main as eval_intake

        eval_intake()
    elif args.command == "onboard-quebec":
        from quote_desk.evals.onboarding import onboard

        onboard()
    elif args.command == "forge-oracle":
        from quote_desk.evals.forge_oracle import report

        report()
    elif args.command == "reprice":
        import json

        from quote_desk import config
        from quote_desk.services.reprice import reprice
        from quote_desk.services.worker import default_deps, load_pricer
        from quote_desk.storage.db import connect

        pricer = load_pricer()
        if pricer is None:
            raise SystemExit("no cost model: run quote-desk forge-train first")
        result = reprice(connect(config.APP_DB), default_deps(), pricer, args.copper / 100)
        print(json.dumps({k: v for k, v in result.items() if k != "quotes"}, indent=2))
    elif args.command == "serve":
        from quote_desk.api.main import main as serve

        serve()
