"""autopilot: a two-tier agent toolkit.

The outer agent (supervisor) drives an inner agent that runs in its own tmux
session.  Every module here models one concept of that arrangement and owns
its invariants; ``cli`` only wires them together.
"""
