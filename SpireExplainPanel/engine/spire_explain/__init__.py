"""SpireExplain: 根据 SpireAdvisor 推理结果整理中文思路讲解（非模型原文）。"""

from .explain import Explanation, build_explanation

__all__ = ["build_explanation", "Explanation"]
__version__ = "0.4.0"
