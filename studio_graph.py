import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from chunk_agent.graph import build_graph

# LangGraph Studio/Server 自己管持久化，不给自定义 checkpointer
graph = build_graph(checkpointer=None)
