"""The P1 decision recorded at the existing P0 acceptance node."""
from pathlib import Path
import re

CONTROL=Path(__file__).resolve().parent.parent/'notes/测试设计/20261105_全局指挥接续.md'
START='2026-11-10'


def released(day):
    return day>=START and re.search(r'^P0 已验收(?:$|[：:。 （])',CONTROL.read_text('utf-8-sig'),re.M) is not None
