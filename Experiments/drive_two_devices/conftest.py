"""Lets the experiment import the Hub's fake of Google Drive."""

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "packages" / "small-sea-hub" / "tests"))
