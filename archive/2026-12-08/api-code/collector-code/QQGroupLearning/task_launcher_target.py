"""Silent native-task launcher for the existing, sole target collector."""

import contextlib
from datetime import datetime
import os
from pathlib import Path
import runpy
import sys

ROOT = Path("E:/XUNTIAN/workspace/private/data_feeds/qq/validation-20261022T153728Z")
COLLECTOR = Path(__file__).with_name("collector_target.py")


def main():
    os.environ["XUNTIAN_QQ_RUN_ROOT"] = str(ROOT)
    os.environ["XUNTIAN_QQ_RUN_CONFIG"] = str(ROOT / "runtime-config.json")
    logs = ROOT / "launcher_logs"
    logs.mkdir(exist_ok=True)
    stamp = datetime.now().astimezone().strftime("%Y%m%dT%H%M%S_%f%z")
    with (logs / f"{stamp}_{os.getpid()}.log").open("x", encoding="utf-8") as log:
        with contextlib.redirect_stdout(log), contextlib.redirect_stderr(log):
            try:
                runpy.run_path(str(COLLECTOR), run_name="__main__")
            except SystemExit:
                raise
            except BaseException as error:
                print(f"LAUNCHER_ERROR type={type(error).__name__} errno={getattr(error, 'errno', None)}")
                sys.exit(1)


if __name__ == "__main__":
    main()
