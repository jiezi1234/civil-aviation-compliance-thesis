"""用 Poppler 直接渲染两份归档 PDF 的第九十九条所在区域。坐标按每英寸 85 点给出。"""
import hashlib
from pathlib import Path
import subprocess


HOME = Path(__file__).resolve().parents[1]
RAW = HOME.parents[2] / "data/caac/2026-12-15/raw"
DOCS = {
    "一": ("20151102_8510", "7bc140c2f9bfa28a5a688d82a4f24f166de4cb43c1c69ca12dacf70e59ae296c"),
    "二": ("20171116_47595", "e4e65614bd19ca714b3dad82f3654017b7f876a919462612b9497954db7cdc72"),
}
PAGES = (
    ("一", 30, 92, 730, 520, 173),
    ("一", 31, 92, 88, 520, 332),
    ("二", 14, 109, 280, 486, 236),
)


def main():
    for name, page, x, y, width, height in PAGES:
        key, expected = DOCS[name]
        source = RAW / f"caac-mhgz-{key}/001.pdf"
        if hashlib.sha256(source.read_bytes()).hexdigest() != expected:
            raise ValueError("归档原件有变动，须重新确认页码与位置")
        dest = HOME / "图片" / f"17-第九十九条-原件{name}-{page}"
        subprocess.run(
            ["pdftoppm", "-png", "-r", "170", "-f", str(page), "-l", str(page), "-singlefile",
             "-x", str(2*x), "-y", str(2*y), "-W", str(2*width), "-H", str(2*height),
             str(source), str(dest)],
            check=True,
        )


if __name__ == "__main__":
    main()
