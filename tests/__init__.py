"""Tests run with the estimate provider unless a test asks for the road network: results must not depend on whether a
road graph file happens to exist on the machine."""

import os

os.environ.setdefault("WARMLINK_ROUTING", "estimate")
