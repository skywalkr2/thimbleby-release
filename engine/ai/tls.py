"""How AI calls check a service's certificate: the app's one rule for every outbound secure connection, in
`engine/tls.py`, named here too so the AI adapters keep their import."""

from __future__ import annotations

from engine.tls import certificate_problem, trusted

__all__ = ["certificate_problem", "trusted"]
