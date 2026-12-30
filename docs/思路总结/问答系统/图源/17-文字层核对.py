"""复用上一期的原件定位和渲染器。图块左上角依次列出组号、PDF 页序和条内字符偏移。"""

from pathlib import Path
import runpy
import subprocess

SOURCE = Path(__file__).resolve()
HOME = SOURCE.parents[1]
RENDER = runpy.run_path(str(SOURCE.with_name("16-原文差异核对.py")))


def main():
    notes = RENDER["load"](HOME / "附件/17-文件与版本定位/page-notes.json")
    rows = RENDER["read_rows"](set(notes))
    matches = {}
    pages = []
    for key, row in sorted(rows.items()):
        index = notes[key]["figure"]
        assert notes[key]["body"] == row["body_sha256"]
        if index == 4:
            prefix = HOME / "图片/17-第七条文字层核对"
            assert row["page_start"] == row["page_end"] == 4
            subprocess.run(
                ["pdftoppm", "-r", "170", "-singlefile", "-f", "4", "-l", "4", "-png",
                 "-x", "184", "-y", "678", "-W", "1040", "-H", "228",
                 str(RENDER["original"](row)), str(prefix)], check=True)
        elif index != 11:  # 第九十九条的两份原件由同目录另一脚本渲染。
            matches[key] = row
    try:
        clips = RENDER["snippets"](matches,pages)
        sequence = [notes[key]["figure"] for key in sorted(matches)]
        items = [(sequence[index-1],*rest) for index,*rest in clips]
        RENDER["render"](items, HOME / "图片/17-文字层差异核对.png")
    finally:
        for page in pages:
            page.close()


if __name__ == "__main__":
    main()
