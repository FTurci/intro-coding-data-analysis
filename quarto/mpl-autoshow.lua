-- quarto-live (pyodide) only draws a matplotlib figure when plt.show() is called, unlike Jupyter,
-- so pandas' df.plot() shows nothing. Prepend a hidden cell that shows any open figures after
-- every cell runs. Must run before quarto-live's own filter, which turns {pyodide} blocks into widgets.
local setup = [[
#| include: false
import sys as _sys, pyodide.code as _pc

if not getattr(_pc.eval_code_async, "_autoshow", False):
    _eval_original = _pc.eval_code_async
    async def _eval_and_show(*args, **kwargs):
        value = await _eval_original(*args, **kwargs)
        # quarto-live runs its own evaluator snippet through eval_code_async, and that snippet runs the
        # cell's code through it again inside its output capture: only act on that inner call.
        code = args[0] if args else kwargs.get("source", "")
        if "capture.capture_output()" in code:
            return value
        plt = _sys.modules.get("matplotlib.pyplot")
        if plt is not None and plt.get_fignums():
            for num in plt.get_fignums():
                fig = plt.figure(num)
                if getattr(fig.canvas, "_imagebitmap", None) is None:  # skip figures the cell already showed
                    plt.show()
            plt.close("all")
            from matplotlib.artist import Artist
            import numpy as np
            items = value.ravel().tolist() if isinstance(value, np.ndarray) else value
            items = items if isinstance(items, (list, tuple)) else [items]
            if items and all(isinstance(v, Artist) for v in items):
                value = None  # like Jupyter's trailing ';': no "<Axes: >" text under the figure
        return value

    _eval_and_show._autoshow = True
    _pc.eval_code_async = _eval_and_show
]]

local function is_pyodide(el)
  return el.classes:includes("{pyodide}") or el.classes:includes("pyodide") or el.classes:includes("{pyodide-python}")
end

function Pandoc(doc)
  local found = false
  doc.blocks:walk({ CodeBlock = function(el) if is_pyodide(el) then found = true end end })
  if found then
    doc.blocks:insert(1, pandoc.CodeBlock(setup, pandoc.Attr("", { "{pyodide}" })))
  end
  return doc
end
