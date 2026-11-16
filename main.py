"""main.py - Root runner delegating to infographic_project."""

import os
import sys

# Add infographic_project to sys.path
proj_dir = os.path.join(os.path.dirname(__file__), "infographic_project")
if proj_dir not in sys.path:
    sys.path.insert(0, proj_dir)

from main import main  # noqa: E402

if __name__ == "__main__":
    main()
