"""app/diagram_runner.py - Isolated sandbox runner for dynamic matplotlib diagrams."""

import io
import math
import os
import re
import sys

# Ensure headless Agg backend
os.environ["MPLBACKEND"] = "Agg"
import matplotlib

matplotlib.use("Agg")
import matplotlib.lines as mlines
import matplotlib.patches as patches
import matplotlib.patheffects as patheffects
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.axes import Axes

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

# LLM self-healing: redirect ax.add_line(patch) to ax.add_patch
_orig_add_line = Axes.add_line


def _safe_add_line(self, line):
    if isinstance(line, patches.Patch):
        return self.add_patch(line)
    return _orig_add_line(self, line)


Axes.add_line = _safe_add_line

# LLM self-healing: mlines.FancyArrow does not exist in matplotlib, it's patches.FancyArrow
if not hasattr(mlines, "FancyArrow"):
    mlines.FancyArrow = patches.FancyArrow

# LLM self-healing: plt.show should never block or error in headless Agg
plt.show = lambda *args, **kwargs: None


def safe_import(name, globals=None, locals=None, fromlist=(), level=0):
    allowed_roots = ("matplotlib", "numpy", "math", "io", "scipy", "random", "collections", "re")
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
        "Exception": Exception,
        "ValueError": ValueError,
        "TypeError": TypeError,
        "RuntimeError": RuntimeError,
        "KeyError": KeyError,
        "IndexError": IndexError,
        "AttributeError": AttributeError,
    },
    "plt": plt,
    "np": np,
    "numpy": np,
    "patches": patches,
    "mlines": mlines,
    "patheffects": patheffects,
    "matplotlib": matplotlib,
    "math": math,
    "io": io,
}


def extract_clean_code(raw: str) -> str:
    m = re.search(r"```(?:python)?\s*([\s\S]*?)```", raw)
    if m:
        clean = m.group(1).strip()
    else:
        clean = re.sub(r"^```(?:python)?\s*", "", raw.strip(), flags=re.IGNORECASE)
        clean = re.sub(r"\s*```$", "", clean).strip()

    # Matplotlib mathtext sanitization: replace unsupported LaTeX macros with mathtext-compatible equivalents
    clean = re.sub(r"\\(?:tfrac|dfrac)", r"\\frac", clean)
    clean = re.sub(r"\\(?:displaystyle|textstyle|scriptstyle|scriptscriptstyle|limits)", "", clean)
    clean = re.sub(r"\\(?:qquad|quad)([a-zA-Z])", r"\\quad \1", clean)
    clean = re.sub(r"\\frac(\d)(\d)", r"\\frac{\1}{\2}", clean)
    clean = re.sub(r"\\frac\{([^{}]+)\}(\d)", r"\\frac{\1}{\2}", clean)
    clean = re.sub(r"\\frac(\d)\{([^{}]+)\}", r"\\frac{\1}{\2}", clean)
    clean = re.sub(r"\\text\{", r"\\mathrm{", clean)
    clean = re.sub(r"\\boldsymbol\{", r"\\mathbf{", clean)
    clean = re.sub(r"\\bm\{", r"\\mathbf{", clean)
    return clean


def run():
    raw_input = sys.stdin.read()
    code = extract_clean_code(raw_input)
    if not code.strip():
        sys.stderr.write("Empty code provided\n")
        sys.exit(1)

    orig_close = plt.close
    plt.close = lambda *args, **kwargs: None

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
        orig_close("all")
        sys.exit(0)
    except Exception as exc:
        sys.stderr.write(f"Diagram execution error: {exc}\n")
        sys.exit(1)
    finally:
        plt.close = orig_close


if __name__ == "__main__":
    run()
