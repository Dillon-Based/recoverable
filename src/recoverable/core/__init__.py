"""Pure domain rules (AD-1). Imports only the stdlib, networkx, pydantic and jinja2.

Never reads the clock, the environment or randomness: ids and `as_of` are passed in.
"""
