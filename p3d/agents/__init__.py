"""Agent interfaces. Each agent reads/writes the shared DB and may only advance
status through db.advance(), so the gates in workflow.py always apply.

Implemented: economics (see p3d/economics.py, run via `p3d cost`).
Stubs with contracts: scout, stl_finder, designer, lister, images.
"""
