"""Entry point of the bundled tuner core (PyInstaller): always the JSON mode."""
import sys

from dialed.run import main

if "--json" not in sys.argv:
    sys.argv.insert(1, "--json")
main()
