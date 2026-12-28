"""Build or verify the unpublished clause relationship layer on the project server."""
import argparse
from contextlib import closing
import os

from dotenv import dotenv_values
from neo4j import READ_ACCESS

import caac_source_graph as sg
import caac_neo4j_import as neo
from qa_dev.cross_index import Catalog, TAG
from qa_dev.cross_store import install


def check_files(catalog):
    checked = set()
    with closing(sg.readonly()) as db:
        for uid in sorted(catalog.members):
            row = sg.get_clause(db,uid,verify=False)
            sg.ensure(row==catalog.rows[uid],"Source row changed")
            path = row["path"]
            if path not in checked:
                sg.verify_file(row)
                checked.add(path)
    return len(checked)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    modes = p.add_mutually_exclusive_group()
    modes.add_argument("--apply",action="store_true")
    modes.add_argument("--verify",action="store_true")
    modes.add_argument("--audit",action="store_true",help="Verify and enumerate explicit paths from Neo4j")
    args = p.parse_args()
    if os.name!="nt":
        os.umask(0o077)
    cat = Catalog.build()
    outcome = dict(tag=TAG,**cat.describe(),files_checked=check_files(cat))
    if args.apply or args.verify or args.audit:
        config = dotenv_values(sg.ROOT/".env")
        if args.apply:
            import fcntl
            lock = sg.ROOT/".dev"/"caac-neo4j-import.lock"
            with lock.open("a") as stream:
                fcntl.flock(stream.fileno(),fcntl.LOCK_EX | fcntl.LOCK_NB)
                with neo.connect(config) as driver, driver.session(database="neo4j") as s:
                    with s.begin_transaction(timeout=100) as tx:
                        outcome["inserted"] = install(tx,cat,write=True)
                        tx.commit()
        with neo.connect(config) as driver, driver.session(database="neo4j",default_access_mode=READ_ACCESS) as s:
            with s.begin_transaction(timeout=60) as tx:
                install(tx,cat)
                outcome["verified"] = True
        if args.audit:
            from qa_dev.cross_audit import inventory
            outcome["inventory"] = inventory(cat,config)
    print(sg.pack(outcome))


if __name__=="__main__":
    main()
