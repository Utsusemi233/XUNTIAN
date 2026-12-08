"""The tournament's daily paper trader and its comparison books."""
from pathlib import Path
import sys

_tournament=str(Path(__file__).resolve().parent.parent/'tournament')
if _tournament not in sys.path:sys.path.insert(0,_tournament)
