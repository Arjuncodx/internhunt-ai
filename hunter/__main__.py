"""Usage:
  python -m hunter run                 # one cycle: find -> filter -> rank -> apply* -> replies -> report email
  python -m hunter loop                # the same cycle every hour, forever (no web app needed)
  python -m hunter run --report-now    # also force today's WhatsApp report
  python -m hunter discover            # only fetch + filter (no LLM)
  python -m hunter check-companies     # which board slugs in companies.yaml exist
  python -m hunter find-boards         # find Greenhouse/Lever/Ashby/Workable boards for startups.txt
  python -m hunter find-companies      # refresh the watched-company list now (YC, Wikidata, GitHub lists, Common Crawl)
  python -m hunter startups [min]      # collect Indian startups and read their sites for the Startups page (default 10 min)
  python -m hunter crawl-careers       # check due careers pages now and print what was found (no AI)
  python -m hunter report             # rebuild DIGEST.md + send WhatsApp report now
  python -m hunter web                # local web app at http://127.0.0.1:8000
* sending only happens when config mode is preview/live (default dry_run never sends)."""
import sys
from pathlib import Path

from . import llm, pipeline
from .common import ROOT, log
from .db import connect
from .mailer import sending_mode
from .sources import boards


def main(argv):
    cmd = argv[1] if len(argv) > 1 else "run"
    if cmd.startswith("cloud-") or cmd == "site":  # GitHub Actions mode, see hunter/cloud.py
        from . import cloud
        arg = argv[2] if len(argv) > 2 else ""
        {"cloud-load": lambda: cloud.load_state(arg or "state.enc"),
         "cloud-save": lambda: cloud.save_state(arg or "state.enc"),
         "cloud-split": lambda: cloud.split_state(arg or "state.enc", argv[3]),
         "cloud-join": lambda: Path(arg or "state.enc").write_bytes(cloud.join_parts()),
         "cloud-push": cloud.push_state,
         "cloud-view": cloud.view,
         "cloud-open": cloud.open_online,
         "site": lambda: cloud.build_site(arg or "web/dist")}[cmd]()
        return
    if cmd == "web":
        from . import web
        print("InternSearch running at http://127.0.0.1:8000  (Ctrl+C to stop)")
        web.serve()
        return
    con = connect()
    llm.use_db(con)  # paid-key daily call counter lives in the meta table
    log.info("Hunter %s | mode=%s", cmd, sending_mode())
    if cmd == "run":
        text = pipeline.run_cycle(con, force_report="--report-now" in argv)
        if text:
            print(text)
    elif cmd == "loop":  # hourly, no web app needed
        import time
        from .common import CONFIG
        every = (CONFIG.get("schedule") or {}).get("every_minutes", 60)
        while True:
            llm.reset_run()
            try:
                pipeline.run_cycle(con)
            except Exception:
                log.exception("run failed; next run in %d min", every)
            time.sleep(every * 60)
    elif cmd == "discover":
        pipeline.discover(con)
    elif cmd == "check-companies":
        _, missing = boards.fetch_all(report_missing=True)
        print("Not found (remove or fix slug):", ", ".join(missing) or "none")
    elif cmd == "find-boards":
        boards.find_boards(ROOT / "startups.txt", ROOT / "companies.yaml")
    elif cmd == "find-companies":
        from .sources import careers_crawl, discover_companies
        print(discover_companies.refresh(con, force=True, minutes=float(argv[2]) if len(argv) > 2 else 30))
        print(careers_crawl.summary(con))
    elif cmd == "startups":
        print(pipeline.refresh_startups(con, minutes=float(argv[2]) if len(argv) > 2 else 10))
    elif cmd == "crawl-careers":
        from .sources import careers_crawl
        for j in careers_crawl.crawl(con):
            print(f"{j['company']} | {j['title']} | {j['location']} | {j['url']}")
        print(careers_crawl.summary(con))
    elif cmd == "report":
        print(pipeline.daily_report(con, force=True))
    else:
        print(__doc__)


if __name__ == "__main__":
    main(sys.argv)
