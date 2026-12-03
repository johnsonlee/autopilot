"""autopilot: turn user intent into deliverable outcomes without a human in the loop.

It is general purpose, designed specifically for repetitive, long-horizon tasks
that iterate over many versions, and it keeps evolving itself across its
executions through its own compounding system (``playbook``).

It runs a task with two agents: the outer agent (supervisor) drives an inner
agent that runs in its own tmux session.  Every module here models one concept
of that arrangement and owns its invariants; ``cli`` only wires them together.
"""
