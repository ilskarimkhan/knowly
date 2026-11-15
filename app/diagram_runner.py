"""app/diagram_runner.py - Isolated sandbox runner for dynamic matplotlib diagrams."""

import io
import math
import os
import sys

# Ensure headless Agg backend
os.environ["MPLBACKEND"] = "Agg"
import matplotlib

matplotlib.use("Agg")
import matplotlib.patches as patches
import matplotlib.pyplot as plt
import numpy as np

# Configure elegant academic defaults: clean typography, no neon, flawless LaTeX/subscripts
plt.rcParams["font.family"] = "sans-serif"
plt.rcParams["font.sans-serif"] = [
    "DejaVu Sans",
    "Segoe UI",
    "Arial",
    "Calibri",
    "Helvetica",
]
plt.rcParams["mathtext.fontset"] = "dejavusans"
plt.rcParams["figure.facecolor"] = "#F8FAFC"
plt.rcParams["axes.facecolor"] = "#FFFFFF"
plt.rcParams["axes.edgecolor"] = "#CBD5E1"
plt.rcParams["text.color"] = "#0F172A"
plt.rcParams["axes.labelcolor"] = "#334155"
plt.rcParams["xtick.color"] = "#64748B"
plt.rcParams["ytick.color"] = "#64748B"
plt.rcParams["grid.color"] = "#E2E8F0"


def safe_import(name, globals=None, locals=None, fromlist=(), level=0):
    allowed_roots = ("matplotlib", "numpy", "math", "io", "scipy")
    root = name.split(".")[0]
    if root not in allowed_roots:
        raise ImportError(f"Importing module '{name}' is not permitted in the diagram sandbox.")
    return __import__(name, globals, locals, fromlist, level)


# Safe restricted environment for execution
sandbox_globals = {
    "__builtins__": {
        "__import__": safe_import,
        "abs": abs,
        "all": all,
        "any": any,
        "bool": bool,
        "dict": dict,
        "enumerate": enumerate,
        "float": float,
        "int": int,
        "isinstance": isinstance,
        "len": len,
        "list": list,
        "map": map,
        "max": max,
        "min": min,
        "print": lambda *args, **kwargs: None,  # suppress prints so stdout isn't corrupted
        "range": range,
        "round": round,
        "set": set,
        "str": str,
        "sum": sum,
        "tuple": tuple,
        "zip": zip,
    },
    "plt": plt,
    "np": np,
    "numpy": np,
    "patches": patches,
    "matplotlib": matplotlib,
    "math": math,
    "io": io,
}


def run():
    code = sys.stdin.read()
    if not code.strip():
        sys.stderr.write("Empty code provided\n")
        sys.exit(1)

    try:
        # Execute user code in sandbox
        exec(code, sandbox_globals)

        # Get current figure
        fig = plt.gcf()
        if not fig.get_axes():
            sys.stderr.write("No axes plotted in figure\n")
            sys.exit(1)

        buf = io.BytesIO()
        plt.savefig(
            buf,
            format="png",
            dpi=150,
            bbox_inches="tight",
            facecolor=fig.get_facecolor(),
            edgecolor="none",
        )
        sys.stdout.buffer.write(buf.getvalue())
        plt.close("all")
        sys.exit(0)
    except Exception as exc:
        sys.stderr.write(f"Diagram execution error: {exc}\n")
        sys.exit(1)


if __name__ == "__main__":
    run()
