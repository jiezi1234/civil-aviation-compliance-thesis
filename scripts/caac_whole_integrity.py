"""Pin the completed two-stage journal and derive both public reply archives from it."""
from contextlib import closing

import caac_whole_run as run
import caac_whole_tasks as task
from caac_whole_tasks import sg, ctx, ensure, ROOT, PLAN, LEDGER, INSPECT, RAW, REVIEWS

FIRST = {
    PLAN: "23e8ed150da3aa151fed43cc92fd5ff7dadfe59aa7f0686fdc41d126aa328a8a",
    INSPECT: "6709808ed1b3116c518f295f923d8c46c150a1dd88687a2c5366f024bcd79069",
    RAW: "7b74489922b5c2cdb2761e2cf871a27d66e4492d79e036f6c890961ace76fbcc",
    REVIEWS: "da0af0f25a24c6f9b22e5d601fc31bbd4d6fb2e69625a82c6ae18cfe46c52eb0",
    LEDGER: "5e2a3f584953f706483b0eefb864377365a0e6baad682877799afc1fcf7342b3",
}


def first():
    for path, digest in FIRST.items():
        ensure(sg.file_sha(path) == digest, "First-stage archive changed: " + path.name)
    earlier, later, _, _ = run.prepare(True)
    with closing(sg.readonly(LEDGER)) as db:
        sg.check_db(db)
        run.verified(db, earlier + later)
        ensure(ctx.read(REVIEWS) == run.snapshot(db, later, INSPECT), "Review archive mismatch")
    return earlier + later
