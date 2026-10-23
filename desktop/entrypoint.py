import runpy
import sys

if len(sys.argv) > 1 and sys.argv[1] == "--knowly-child":
    sys.argv = sys.argv[2:]
    runpy.run_path(sys.argv[0], run_name="__main__")
else:
    from app.desktop import main

    main()
