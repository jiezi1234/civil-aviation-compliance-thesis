"""Plan, embed and publish the expanded QA index without changing the running service."""
from argparse import ArgumentParser
import os

from dotenv import dotenv_values

import caac_source_graph as sg
from qa_dev.development import DevelopmentCorpus, RETRIEVAL_ROOT
from qa_dev.provider import Models
from qa_dev.vector_cache import prepare


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("plan", "embed", "publish", "verify"))
    parser.add_argument("--live", action="store_true", help="Allow paid embedding requests for public source pieces")
    parser.add_argument("--max-calls", type=int, default=2300, help="Hard cap per embedding run including retries")
    args = parser.parse_args()
    if args.live != (args.stage == "embed") or args.max_calls < 1:
        parser.error("Only 'embed --live' enables network access. Use a positive request cap.")
    if os.name != "nt":
        os.umask(0o077)
    corpus = DevelopmentCorpus()
    if args.stage in ("plan", "embed"):
        models = Models(dotenv_values(sg.ROOT/".env"), live=True, limit=args.max_calls) if args.live else None
        try:
            prepare(corpus, RETRIEVAL_ROOT, models, report=lambda msg: print(msg, flush=True))
        finally:
            if models:
                models.close()
    else:
        from qa_dev.development_index import DevelopmentIndex
        index = DevelopmentIndex(corpus)
        print(sg.pack(index.build() if args.stage == "publish" else index.open()))


if __name__ == "__main__":
    main()
