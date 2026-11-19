"""Point d'entrée de la version installée (PyInstaller) : lance MeetRec comme `python -m meetrec`."""
import sys

from meetrec.__main__ import main

if __name__ == "__main__":
    sys.exit(main())
