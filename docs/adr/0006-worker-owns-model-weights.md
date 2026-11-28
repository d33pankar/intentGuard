# ADR-0006: Worker owns model weights

Status: accepted · Date: 2026-10-29

## Decision
Scoring models load only in the Procrastinate worker. The API enqueues jobs and never imports torch or onnxruntime. Single-transcript scoring uses a long-poll (`?wait=`) over the same job path the batch pipeline uses.

## Consequences
The API scales independently of model memory; one scoring path for interactive and batch use.
