"""Exact full-page rendering from the archived carrier, with no annotations or text substitution."""
from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile

DOC=Path(__file__).resolve().parents[1]
PDF=DOC.parents[2]/"data/caac/2026-12-15/raw/caac-mhgz-20240103_222566/001.pdf"
SHA="474019ff1ee89729c9d738fba807676ed5da3c626ed6570a3da35a5613166da0"
PAGES=(4,5,6,88,89)


def main():
    p=ArgumentParser(description=__doc__)
    p.add_argument("--check",action="store_true",help="Compare to existing renders with the installed Poppler")
    args=p.parse_args()
    if sha256(PDF.read_bytes()).hexdigest()!=SHA:
        raise ValueError("Different source document")
    exe=shutil.which("pdftoppm")
    if not exe:
        raise RuntimeError("Poppler pdftoppm is required for rendering")
    scratch=DOC.parents[2]/"tmp"/"pdfs"
    scratch.mkdir(exist_ok=True,parents=True)
    with tempfile.TemporaryDirectory(dir=scratch) as tmp:
        base=Path(tmp)/"origin"
        for a,b in ((4,6),(88,89)):
            result=subprocess.run([exe,"-png","-r","94","-f",str(a),"-l",str(b),str(PDF),str(base)],
                                  capture_output=True)
            if result.returncode:
                raise RuntimeError(result.stderr.decode("utf-8",errors="replace")[:500])
        for i in PAGES:
            b=(Path(tmp)/f"origin-{i:03}.png").read_bytes()
            if struct.unpack(">II",b[16:24])!=(778,1100):
                raise ValueError("Unexpected page size")
            dest=DOC/"图片"/f"38-02-引条原页-{i:03}.png"
            if not args.check:
                dest.write_bytes(b)
            if dest.read_bytes()!=b:
                raise ValueError("Page rendering changed")
            print(i,sha256(b).hexdigest())


if __name__=="__main__":
    main()
