"""v3: every node of the compiled LangGraph appears in the workspace diagram (graph-to-DOM parity)."""

import re
import unittest
from pathlib import Path

from spandan.pipeline import describe


class PipelineLayoutTest(unittest.TestCase):
    def test_every_compiled_node_has_a_position(self):
        source = (Path(__file__).parents[1] / 'spandan' / 'web' / 'pipeline.js').read_text(encoding='utf-8')
        layout = source[source.index('function pipeLayout'):source.index('function pipeDiagram')]
        placed = set(re.findall(r'^\s+(\w+): \{x:', layout, re.M))
        graph = describe()
        gates = set(graph['gates'])  # placed by the gate row in pipeLayout
        missing = [n['id'] for n in graph['nodes'] if n['id'] not in placed | gates | {'__end__'}]
        self.assertEqual(missing, [], 'compiled nodes without a diagram position')
        self.assertIn('brief', placed)


if __name__ == '__main__':
    unittest.main()
