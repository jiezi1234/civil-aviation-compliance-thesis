"""取归档原件中的差异区域。序号、物理页序和条内偏移与 page-notes.json 对应。"""

from pathlib import Path
import runpy
import subprocess

HERE = Path(__file__).resolve()
HOME = HERE.parents[1]
BASE = runpy.run_path(str(HERE.with_name("16-原文差异核对.py")))


def main():
    notes = BASE["load"](HOME / "附件/18-比较型问题/page-notes.json")
    rows = BASE["read_rows"](set(notes))
    (bad,) = (key for key, note in notes.items() if note["figure"] == "N05")
    row = rows.pop(bad)
    assert notes[bad]["body"] == row["body_sha256"] and row["page_start"] == row["page_end"] == 3
    # Physical page 3 is legible even though its text encoding is broken.
    subprocess.run(
        [
            "pdftoppm",
            "-f",
            "3",
            "-l",
            "3",
            "-singlefile",
            "-scale-to",
            "2180",
            "-x",
            "200",
            "-y",
            "1100",
            "-W",
            "1150",
            "-H",
            "340",
            "-png",
            str(BASE["original"](row)),
            str(HOME / "图片/18-技能考核职责原文"),
        ],
        check=True,
    )
    for i, (key, r) in enumerate(sorted(rows.items()), 1):
        assert notes[key]["figure"] == i and notes[key]["body"] == r["body_sha256"]
    docs = []
    try:
        parts = BASE["snippets"](rows, docs)
        BASE["render"](parts, HOME / "图片/18-逐项引文页图复核.png")
    finally:
        for doc in docs:
            doc.close()


if __name__ == "__main__":
    main()
