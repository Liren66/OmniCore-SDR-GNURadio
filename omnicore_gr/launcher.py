# SPDX-License-Identifier: GPL-3.0-or-later
import os
import shutil
import subprocess
import sys
from pathlib import Path


def main():
    blocks = str(Path(__file__).with_name("grc"))
    paths = [blocks, os.environ.get("GRC_BLOCKS_PATH", "")]
    os.environ["GRC_BLOCKS_PATH"] = os.pathsep.join(filter(None, paths))
    try:
        from gnuradio.grc.main import main as run_grc
    except ImportError:
        exe = shutil.which("gnuradio-companion")
        if not exe:
            raise
        return subprocess.call([exe, *sys.argv[1:]], env=os.environ)
    return run_grc()


if __name__ == "__main__":
    main()
