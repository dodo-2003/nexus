"""Machine-learning layer: backend Protocols, the three backends, the model catalogue, prompts.

Proposal: M4 training and M5 runtime run through this layer; M1 selects the backend.
Connects: ``nexus.ml.backends.select.pick_backend`` is called at startup.
"""
