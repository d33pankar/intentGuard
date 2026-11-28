# ADR-0002: Python 3.14 until ML wheels for 3.15 are complete

Status: accepted · Date: 2026-10-29

## Context
Python 3.15.0 shipped on 2026-10-09. PyTorch and Transformers wheels for 3.15 were incomplete on 2026-10-29; 3.14 has full coverage and includes `uuid.uuid7`.

## Decision
Pin `requires-python = ">=3.14,<3.15"` and `.python-version = 3.14`. Revisit in Q1 2027.

## Consequences
The worker can install the ML extras today; the upgrade is a one-line change once the wheels exist.
