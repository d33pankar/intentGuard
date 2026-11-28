"""The error of the file dataset readers and writers (`scoring.dataset_files`, which
re-exports it, and `scoring.case_files`): a folder or an item they do not accept. Its
own module so that both can raise it without importing each other."""

from __future__ import annotations


class DatasetFileError(ValueError):
    """A folder this reader does not accept. The message never quotes a text."""
