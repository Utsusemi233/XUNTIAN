"""Compatibility entry: the superseded A planner now exports environment references only."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from reference import main

if __name__ == '__main__':
    main()
