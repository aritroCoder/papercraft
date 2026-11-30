"""Offline MathJax → SVG. The isolated engine exposes no host/network/file APIs."""

import json
import threading
from dataclasses import dataclass
from functools import lru_cache
from importlib.resources import files
from xml.etree import ElementTree

from py_mini_racer import MiniRacer


class MathRenderError(ValueError):
    pass


@dataclass(frozen=True)
class Formula:
    svg: str
    width_em: float
    height_em: float
    depth_em: float


class MathEngine:
    def __init__(self):
        self.lock = threading.Lock()
        self.engine = None

    def close(self):
        if self.engine:
            self.engine.close()
            self.engine = None

    def render(self, source: str, display: bool) -> Formula:
        if len(source) > 16_000:
            raise MathRenderError("Equation exceeds the rendering limit")
        with self.lock:
            try:
                if self.engine is None:
                    self.engine = MiniRacer()
                    self.engine.set_hard_memory_limit(128 * 1024 * 1024)
                    script = files("papercraft").joinpath("assets/mathjax.js").read_text("utf-8")
                    self.engine.eval(script, timeout_sec=5)
                svg = self.engine.eval(
                    f"PaperMath.render({json.dumps(source)}, {json.dumps(display)})",
                    timeout_sec=1,
                )
                if not isinstance(svg, str) or len(svg) > 4_000_000:
                    raise MathRenderError("Equation exceeds the rendering limit")
                root = ElementTree.fromstring(svg)
                _, y, width, height = map(float, root.attrib["viewBox"].split())
                if not 0 < width <= 1_000_000 or not 0 < height <= 1_000_000:
                    raise MathRenderError("Equation has unsupported dimensions")
                # Only standalone paths/shapes/text. External references cannot reach Qt.
                for element in root.iter():
                    if element.tag.split("}")[-1] in {"image", "foreignObject", "script", "a"}:
                        raise MathRenderError("External content is not supported in equations")
                    for key, value in element.attrib.items():
                        if key.split("}")[-1] == "href" and not value.startswith("#"):
                            raise MathRenderError("External content is not supported in equations")
                return Formula(svg, width / 1000, height / 1000, max(0, y + height) / 1000)
            except MathRenderError:
                raise
            except Exception:
                # Drop a timed-out/failed context so one bad expression cannot poison later ones.
                self.close()
                raise MathRenderError("Unsupported or incomplete LaTeX") from None


engine = MathEngine()


@lru_cache(maxsize=4096)
def _cached_render(source: str, display: bool):
    try:
        return engine.render(source, display)
    except MathRenderError:
        return None


def render_math(source: str, display: bool) -> Formula:
    formula = _cached_render(source, display)
    if formula is None:
        raise MathRenderError("Unsupported or incomplete LaTeX")
    return formula
